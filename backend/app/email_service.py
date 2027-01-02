"""Phase 7 email engine: encryption, rendering, sanitization, SMTP transport,
suppression, queue processing (campaigns + cold sequences), tracking tokens.

Provider-agnostic: SMTP now (Mailpit locally); SES/Resend adapters can
implement the same send_smtp-shaped callable later. No real credentials are
required to run/tests: tests inject a fake sender.
"""
import base64, hashlib, hmac, html, ipaddress, json, random, re, smtplib, socket, ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from .config import get_settings
from .system_log_service import log_system_event
from .models import (Business, BusinessEmailFooter, CampaignRecipient,
                     ContactBusiness, CustomField,
                     CustomFieldValue, EmailCampaign, EmailIdentity,
                     EmailIdentityAssignment, EmailJob, EmailSend, EmailSequence,
                     EmailTemplate, SendingAccount, SequenceEnrollment,
                     SequenceStep, Suppression, TimelineEvent,
                     User, UserBusinessSignature)

BAD_EMAIL_STATUSES = {"unsubscribed", "bounced", "complained", "suppressed"}

def now(): return datetime.now(timezone.utc)

# ---------- credential encryption ----------
def _fernet() -> Fernet:
    s = get_settings()
    if s.email_credential_encryption_key:
        return Fernet(s.email_credential_encryption_key.encode())
    # Dev fallback: derive from SECRET_KEY. Production must set a dedicated
    # EMAIL_CREDENTIAL_ENCRYPTION_KEY (documented in BACKEND.md/.env.example).
    key = base64.urlsafe_b64encode(hashlib.sha256(s.secret_key.encode()).digest())
    return Fernet(key)

def encrypt_secret(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()

def decrypt_secret(value: str | None) -> str | None:
    if not value: return None
    try: return _fernet().decrypt(value.encode()).decode()
    except InvalidToken: return None

# ---------- host validation (SSRF guard for SMTP/IMAP/SES hosts) ----------
_LOCAL_HOSTS = {"localhost", "mailpit", "127.0.0.1", "::1"}
_HOST_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

def _private_allowed(host: str) -> bool:
    st = get_settings()
    if st.email_allow_private_hosts:
        return True
    return st.environment != "production" and host.lower() in _LOCAL_HOSTS

def validate_email_host(host: str | None, *, required: bool = True) -> str | None:
    """Reject URL schemes, whitespace, credentials/paths and private /
    link-local / metadata IPs. localhost/Mailpit allowed outside production
    (or EMAIL_ALLOW_PRIVATE_HOSTS dev flag). Returns normalized host."""
    if host is None or str(host).strip() == "":
        if required: raise ValueError("Host is required")
        return None
    h = str(host).strip().lower().rstrip(".")
    if h != str(host).strip().lower().rstrip(".") or any(c.isspace() for c in h):
        raise ValueError("Host must not contain whitespace")
    if "://" in h or "/" in h or "@" in h or "_" in h or ":" in h and h not in _LOCAL_HOSTS:
        # bare IPv6 literals other than ::1 are rejected (use a hostname)
        if h != "::1":
            raise ValueError("Host must be a plain hostname or IP, without scheme/port/path")
    if h in {"metadata.google.internal", "metadata", "instance-data"}:
        raise ValueError("Host is blocked")
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        ip = None
    if ip is not None:
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified) and not _private_allowed(h):
            raise ValueError("Private/internal IP hosts are blocked")
        return h
    if len(h) > 253 or any(not _HOST_LABEL.match(label) for label in h.split(".")):
        raise ValueError("Invalid hostname")
    return h

def _assert_host_resolves_public(host: str) -> None:
    """Connect-time DNS check: a public name resolving to a private/metadata
    address is blocked (rebinding). Unresolvable names fall through to the
    SMTP/IMAP error. Local dev hosts are exempt outside production."""
    if _private_allowed(host):
        return
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except Exception:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError(f"Host {host} resolves to a blocked internal address")

# ---------- Amazon SES API (SigV4 signed HTTPS, no boto3 dependency) ----------
SES_TRANSPORT = None  # tests inject callable(method,url,headers,body)->(status,dict)

def _ses_sign(access_key: str, secret_key: str, region: str, method: str,
              path: str, body: bytes) -> dict:
    host = f"email.{region}.amazonaws.com"
    amz_date = now().strftime("%Y%m%dT%H%M%SZ")
    date_stamp = amz_date[:8]
    payload_hash = hashlib.sha256(body).hexdigest()
    canonical_headers = f"content-type:application/json\nhost:{host}\nx-amz-date:{amz_date}\n"
    signed_headers = "content-type;host;x-amz-date"
    canonical_request = "\n".join([method, path, "", canonical_headers,
                                   signed_headers, payload_hash])
    scope = f"{date_stamp}/{region}/ses/aws4_request"
    string_to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                                hashlib.sha256(canonical_request.encode()).hexdigest()])
    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()
    k_signing = _hmac(_hmac(_hmac(_hmac(("AWS4" + secret_key).encode(), date_stamp),
                                   region), "ses"), "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()
    return {"Content-Type": "application/json", "Host": host, "X-Amz-Date": amz_date,
            "Authorization": (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
                              f"SignedHeaders={signed_headers}, Signature={signature}")}

def _ses_request(account: SendingAccount, method: str, path: str,
                 payload: dict | None = None) -> dict:
    region = (account.region or "").strip()
    if not region:
        raise ValueError("SES region is not configured")
    access_key = decrypt_secret(account.ses_access_key_encrypted)
    secret_key = decrypt_secret(account.ses_secret_key_encrypted)
    if not access_key or not secret_key:
        raise ValueError("SES API credentials are not configured")
    body = json.dumps(payload).encode() if payload is not None else b""
    headers = _ses_sign(access_key, secret_key, region, method, path, body)
    url = f"https://email.{region}.amazonaws.com{path}"
    if SES_TRANSPORT is not None:
        status, data = SES_TRANSPORT(method, url, headers, body)
    else:
        import urllib.request, urllib.error
        req = urllib.request.Request(url, data=body or None, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        try:
            data = json.loads(raw.decode() or "{}")
        except Exception:
            data = {"message": raw.decode(errors="replace")[:300]}
    if status >= 300:
        msg = (data.get("message") or data.get("Message") or str(data))[:300] \
            if isinstance(data, dict) else str(data)[:300]
        raise ValueError(f"SES API error ({status}): {msg}")
    return data if isinstance(data, dict) else {}

def ses_send(account: SendingAccount, msg: EmailMessage) -> str:
    """SES v2 SendEmail with raw MIME. Returns Message-ID header value."""
    tags = []
    for header, tag in (("X-CRM-Business-Id", "business_id"),
                        ("X-CRM-Identity-Id", "identity_id")):
        if msg[header]:
            tags.append({"Name": tag, "Value": str(msg[header])[:256]})
    payload = {
        "FromEmailAddress": account.from_email,
        "Destination": {"ToAddresses": [str(msg["To"])]},
        "Content": {"Raw": {"Data": base64.b64encode(msg.as_bytes()).decode()}},
    }
    if account.configuration_set:
        payload["ConfigurationSetName"] = account.configuration_set
    if tags:
        payload["EmailTags"] = tags
    result = _ses_request(account, "POST", "/v2/email/outbound-emails", payload)
    return msg["Message-ID"] or result.get("MessageId", "")

def ses_test_connection(account: SendingAccount) -> None:
    _ses_request(account, "GET", "/v2/email/account")

# ---------- HTML sanitization (allowlist) ----------
# Extended for the block editor: full email documents (html/head/meta/body),
# table layout, inline styles (property allowlist, no url()/expression),
# a <style> block only when its CSS is inert (responsive/dark-mode rules),
# Outlook VML conditional comments and crm-cond markers (generated shapes
# only). Scripts/forms/iframes/event handlers/javascript: URLs never survive.
ALLOWED_TAGS = {"p","br","div","span","a","strong","b","em","i","u","s","strike",
                "sub","sup","ul","ol","li","h1","h2","h3","h4","h5","h6",
                "blockquote","table","thead","tbody","tfoot","tr","td","th",
                "img","hr","html","head","meta","title","body","center","style"}
_STYLE_ATTRS = {"style", "class", "align"}
ALLOWED_ATTRS = {
    "a": {"href","title","style","class","target"},
    "img": {"src","alt","width","height","style","class"},
    "table": {"role","cellpadding","cellspacing","border","width","align","bgcolor","style","class"},
    "td": {"align","valign","width","height","bgcolor","colspan","rowspan","style","class"},
    "th": {"align","valign","width","height","bgcolor","colspan","rowspan","style","class"},
    "tr": {"align","valign","bgcolor","style","class"},
    "p": {"align","style","class","data-crm-unsubscribe"},
    "div": {"align","style","class","data-crm-footer","data-crm-signature",
            "data-crm-design-footer"},
    "span": {"style","class"}, "h1": _STYLE_ATTRS, "h2": _STYLE_ATTRS,
    "h3": _STYLE_ATTRS, "h4": _STYLE_ATTRS, "h5": _STYLE_ATTRS, "h6": _STYLE_ATTRS,
    "ul": {"style","class"}, "ol": {"style","class"}, "li": {"style","class"},
    "blockquote": {"style","class"}, "hr": {"style","class"},
    "html": {"lang","xmlns","xmlns:v","xmlns:o"},
    "meta": {"charset","name","content"},
    "body": {"style","class","bgcolor"},
    "center": {"style","class"},
}
_STYLE_PROPS = {
    "color","background","background-color","font-family","font-size",
    "font-weight","font-style","text-align","text-decoration","line-height",
    "letter-spacing","margin","margin-top","margin-bottom","margin-left",
    "margin-right","padding","padding-top","padding-bottom","padding-left",
    "padding-right","border","border-top","border-bottom","border-left",
    "border-right","border-color","border-width","border-style",
    "border-radius","border-collapse","width","max-width","min-width",
    "height","max-height","display","vertical-align","visibility","opacity",
    "overflow","word-break","mso-hide","mso-line-height-rule",
    "-webkit-text-size-adjust","-ms-text-size-adjust","outline",
}
_STYLE_VALUE = re.compile(r"^[a-zA-Z0-9#\s\.,%\-\'\"\(\)!]+$")
def _safe_style(value: str) -> str:
    keep = []
    for decl in (value or "").split(";"):
        if ":" not in decl:
            continue
        prop, val = decl.split(":", 1)
        prop, val = prop.strip().lower(), val.strip()
        if prop in _STYLE_PROPS and val and _STYLE_VALUE.match(val) \
                and not re.search(r"url|expression|javascript", val, re.I):
            keep.append(f"{prop}:{val}")
    return ";".join(keep)

def _safe_css(value: str) -> bool:
    return bool(value) and len(value) < 20000 and not re.search(
        r"url\s*\(|@import|expression|javascript:|<|behavior|-moz-binding", value, re.I)

# Generated-only comments: conditional-block markers and Outlook VML buttons.
_COND_COMMENT = re.compile(r"^(/?crm-cond(?::(?:tag|lifecycle):[A-Za-z0-9 _.\-]+(?::not)?)?)$")
_VML_COMMENT = re.compile(
    r"^\[if (?:mso|!mso)\]>(?:<v:[a-z]+[^>]*>|</v:[a-z]+>|<center[^>]*>|</center>|"
    r"<!--|[^<>]){0,2000}<!\[endif\]$", re.S)

class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.out = []; self.skip = 0
        self._css = None  # collecting <style> content
    def handle_starttag(self, tag, attrs):
        if tag == "style":
            self._css = []; return
        if tag in {"script","iframe","object","form","button","link","base"}:
            self.skip += 1; return
        if self.skip or tag not in ALLOWED_TAGS: return
        keep = []
        for k, v in attrs:
            if k.startswith("on") or k not in ALLOWED_ATTRS.get(tag, set()): continue
            v = v or ""
            if k in {"href","src"} and not re.match(r"^(https?://|mailto:|tel:|#|/|\{\{)", v.strip(), re.I): continue
            if k == "style":
                v = _safe_style(v)
                if not v: continue
            if k == "class" and not re.match(r"^[A-Za-z0-9 _\-]+$", v): continue
            if k == "target" and v not in {"_blank", "_self"}: continue
            keep.append(f' {k}="{html.escape(v, quote=True)}"')
        self.out.append(f"<{tag}{''.join(keep)}>")
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
    def handle_endtag(self, tag):
        if tag == "style":
            css = "".join(self._css or []); self._css = None
            if _safe_css(css):
                self.out.append(f"<style>{css}</style>")
            return
        if tag in {"script","iframe","object","form","button","link","base"}:
            self.skip = max(0, self.skip - 1); return
        if self.skip or tag not in ALLOWED_TAGS or tag in {"br","hr","img","meta"}: return
        self.out.append(f"</{tag}>")
    def handle_data(self, data):
        if self._css is not None:
            self._css.append(data); return
        if not self.skip: self.out.append(html.escape(data))
    def handle_comment(self, data):
        data = data.strip()
        if _COND_COMMENT.match(data) or (_VML_COMMENT.match(data)
                and not re.search(r"on\w+\s*=|javascript:|<script", data, re.I)):
            self.out.append(f"<!--{data}-->")
    def handle_decl(self, decl):
        if decl.strip().lower().startswith("doctype"):
            self.out.append("<!DOCTYPE html>")

def sanitize_html(value: str) -> str:
    p = _Sanitizer(); p.feed(value or ""); p.close()
    return "".join(p.out)

# ---------- rendering: variables + spintax ----------
VAR_RE = re.compile(r"\{\{\s*([a-zA-Z][a-zA-Z0-9_]*)(?:\|([^}]*))?\}\}")

def contact_variables(db: Session, cb: ContactBusiness | None) -> dict:
    if cb is None:
        return {"first_name": "there", "last_name": "", "full_name": "there", "email": "",
                "company": "", "city": "", "country": "", "job_title": ""}
    c, comp = cb.contact, cb.company
    vals = {"first_name": c.first_name or "", "last_name": c.last_name or "",
            "full_name": f"{c.first_name} {c.last_name}".strip(),
            "email": c.email or "", "company": comp.name if comp else "",
            "city": c.city or "", "country": c.country or "", "job_title": c.job_title or "",
            "company_role": cb.company_role or "", "lifecycle_stage": cb.lifecycle_stage}
    fields = db.query(CustomField).filter_by(business_id=cb.business_id).all()
    stored = {v.custom_field_id: v.value for v in
              db.query(CustomFieldValue).filter_by(contact_business_id=cb.id).all()}
    for f in fields:
        raw = stored.get(f.id)
        try: v = json.loads(raw) if raw is not None else ""
        except Exception: v = raw or ""
        vals[f.key] = ", ".join(map(str, v)) if isinstance(v, list) else ("" if v is None else str(v))
    return vals

def render_template_text(text: str, variables: dict, escape_html: bool = False) -> str:
    def sub(m):
        v = variables.get(m.group(1), "")
        if not v and m.group(2) is not None: v = m.group(2).strip()
        return html.escape(str(v)) if escape_html else str(v)
    return VAR_RE.sub(sub, text or "")

def render_spintax(text: str, seed: str = "") -> str:
    """{option a|option b} -> deterministic choice per seed (idempotent retries)."""
    rng = random.Random(hashlib.sha256(seed.encode()).hexdigest())
    pattern = re.compile(r"\{([^{}]*\|[^{}]*)\}")
    for _ in range(20):
        m = pattern.search(text or "")
        if not m: break
        choice = rng.choice(m.group(1).split("|"))
        text = text[:m.start()] + choice + text[m.end():]
    return text


# ---------- shared render: variables + signature + business footer ----------
# One helper renders preview AND sent mail so the recipient gets exactly
# what was previewed. Order: body -> signature -> business footer ->
# unsubscribe/tracking footer (campaign/sequence/automation only, added by
# apply_tracking at send time; preview shows a placeholder note instead).
# Signature precedence: a UserBusinessSignature row governs when present
# (enabled+non-empty used; disabled/empty = no signature); with no row the
# sending identity/account signature is the fallback. Never both.
FOOTER_MARKER = 'data-crm-footer="1"'
SIGNATURE_MARKER = 'data-crm-signature="1"'
TEMPLATE_PURPOSES = {"reply", "campaign", "general"}
TEMPLATE_VISIBILITIES = {"private", "shared"}
_PURPOSE_BY_CATEGORY = {
    "reply": "reply", "inbox": "reply", "inbox_reply": "reply",
    "campaign": "campaign", "cold_outreach": "campaign", "cold": "campaign",
    "sequence": "campaign", "marketing": "campaign", "newsletter": "campaign",
    "general": "general",
}

def purpose_for_category(category: str | None) -> str:
    return _PURPOSE_BY_CATEGORY.get((category or "").strip().lower(), "general")

def extract_variables(*texts: str) -> list[str]:
    """Ordered unique {{variable}} names used across subject/bodies."""
    seen: list[str] = []
    for text in texts:
        for m in VAR_RE.finditer(text or ""):
            if m.group(1) not in seen:
                seen.append(m.group(1))
    return seen

def contact_tag_names(db: Session, cb: ContactBusiness | None) -> set:
    if cb is None:
        return set()
    from .models import ContactTag, Tag
    rows = (db.query(Tag.name).join(ContactTag, ContactTag.tag_id == Tag.id)
            .filter(ContactTag.contact_business_id == cb.id).all())
    return {r[0].strip().lower() for r in rows if r[0]}

def _condition_matches(kind: str, value: str, negate: bool,
                       cb: ContactBusiness | None, tags: set) -> bool:
    if kind == "tag":
        matched = value.strip().lower() in tags
    elif kind == "lifecycle":
        matched = bool(cb) and (cb.lifecycle_stage or "").lower() == value.strip().lower()
    else:
        matched = False
    return (not matched) if negate else matched

_COND_HTML_RE = re.compile(
    r"<!--crm-cond:(tag|lifecycle):([^>]*?)(:not)?-->(.*?)<!--/crm-cond-->", re.S)
_COND_TEXT_RE = re.compile(
    r"\[\[crm-cond:(tag|lifecycle):([^\]]*?)(:not)?\]\]\n?(.*?)\n?\[\[/crm-cond\]\]", re.S)

def evaluate_conditionals(db: Session, body_html: str, body_text: str,
                          cb: ContactBusiness | None) -> tuple[str, str]:
    """Send-time evaluation of conditional blocks (tag/lifecycle) compiled
    as crm-cond markers. Non-matching blocks are removed for this
    recipient; markers never reach the inbox. Preview with no contact
    shows tag/lifecycle blocks only when they match sample data (none),
    i.e. negated blocks show, positive blocks hide."""
    if "crm-cond" not in (body_html or "") and "crm-cond" not in (body_text or ""):
        return body_html, body_text
    tags = contact_tag_names(db, cb)
    def sub_html(m):
        return m.group(4) if _condition_matches(m.group(1), m.group(2),
                                                bool(m.group(3)), cb, tags) else ""
    def sub_text(m):
        return m.group(4) if _condition_matches(m.group(1), m.group(2),
                                                bool(m.group(3)), cb, tags) else ""
    # Repeat for (rare) nested markers, innermost content first is not
    # guaranteed; block editor only emits top-level conditions.
    for _ in range(5):
        new_html = _COND_HTML_RE.sub(sub_html, body_html or "")
        new_text = _COND_TEXT_RE.sub(sub_text, body_text or "")
        if new_html == body_html and new_text == body_text:
            break
        body_html, body_text = new_html, new_text
    body_html = re.sub(r"<!--/?crm-cond(?::[^>]*)?-->", "", body_html or "")
    body_text = re.sub(r"\[\[/?crm-cond(?::[^\]]*)?\]\]\n?", "", body_text or "")
    return body_html, body_text

def _insert_before_body_end(body_html: str, fragment: str) -> str:
    """Append signature/footer/unsubscribe inside a compiled full email
    document (before </body>) instead of after </html>."""
    if not fragment:
        return body_html
    idx = (body_html or "").lower().rfind("</body>")
    if idx >= 0:
        return body_html[:idx] + fragment + body_html[idx:]
    return (body_html or "") + fragment

def html_to_text(value: str) -> str:
    """Plain-text fallback derived from (sanitized) HTML."""
    out = re.sub(r"<!--.*?-->", "", value or "", flags=re.S)
    out = re.sub(r"(?is)<(style|head|title)[^>]*>.*?</\1>", "", out)
    out = re.sub(r"(?i)<br\s*/?>", "\n", out)
    out = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|blockquote|table)>", "\n", out)
    out = re.sub(r"(?i)<li[^>]*>", "- ", out)
    out = re.sub(r"<[^>]+>", "", out)
    out = html.unescape(out)
    out = re.sub(r"[ \t]+", " ", out)
    out = re.sub(r"\n[ \t]+", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()

def text_to_html(value: str) -> str:
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", (value or "").strip()) if p.strip()]
    return "".join("<p>" + html.escape(p).replace("\n", "<br>") + "</p>"
                   for p in paragraphs)

def normalize_body(body_html: str, body_text: str) -> tuple[str, str]:
    """Sanitize HTML; generate whichever side is blank from the other."""
    clean_html = sanitize_html(body_html or "")
    text = (body_text or "").strip()
    if not text and clean_html:
        text = html_to_text(clean_html)
    if not clean_html.strip() and text:
        clean_html = text_to_html(text)
    return clean_html, text

def parse_footer_links(value) -> list[dict]:
    """Accept [{label,url}], {label:url}, a JSON string of either, or text
    lines 'Label | https://…' / 'Label: https://…' / bare URLs. Returns a
    validated [{label,url}] list; raises ValueError on bad input."""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith(("[", "{")):
            try:
                value = json.loads(stripped)
            except Exception:
                raise ValueError("links must be valid JSON or 'Label | URL' lines")
        else:
            items = []
            for line in stripped.splitlines():
                line = line.strip()
                if not line:
                    continue
                if "|" in line:
                    label, url = line.split("|", 1)
                elif re.match(r"^https?://", line):
                    label, url = line, line
                elif ": http" in line:
                    label, url = line.split(": ", 1)
                else:
                    raise ValueError(f"Invalid footer link line: {line[:80]}")
                items.append({"label": label.strip(), "url": url.strip()})
            value = items
    if isinstance(value, dict):
        value = [{"label": k, "url": v} for k, v in value.items()]
    if not isinstance(value, list) or len(value) > 20:
        raise ValueError("links must be a list of at most 20 {label, url} items")
    links = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("Each footer link must be {label, url}")
        label = str(item.get("label") or "").strip()[:120]
        url = str(item.get("url") or "").strip()[:1000]
        if not url or not re.match(r"^(https?://|mailto:|tel:)", url, re.I):
            raise ValueError("Footer link URLs must start with http://, https://, mailto: or tel:")
        links.append({"label": label or url, "url": url})
    return links

def _render_fragment(body_html: str, body_text: str, variables: dict) -> tuple[str, str]:
    """Render variables/spintax in a signature/footer fragment."""
    html_out = sanitize_html(render_spintax(
        render_template_text(body_html or "", variables, escape_html=True), "preview"))
    text_out = render_spintax(render_template_text(body_text or "", variables), "preview")
    return normalize_body(html_out, text_out)

def _signature_block(db: Session, business_id: str, user_id: str | None,
                     account: SendingAccount | None, variables: dict) -> tuple[str, str]:
    """(html, text) signature per the precedence rule above; ('','') = none."""
    if user_id:
        row = db.query(UserBusinessSignature).filter_by(
            business_id=business_id, user_id=user_id).first()
        if row is not None:
            if not row.enabled:
                return "", ""
            html_out, text_out = _render_fragment(row.body_html, row.body_text, variables)
            if not html_out.strip() and not text_out.strip():
                return "", ""
            return (f'<div {SIGNATURE_MARKER}>{html_out}</div>', text_out)
    identity_sig = ""
    if account is not None:
        identity_sig = (getattr(account, "signature", None) or "").strip()
        if not identity_sig and account.email_identity_id:
            ident = db.get(EmailIdentity, account.email_identity_id)
            identity_sig = ((ident.signature or "").strip() if ident else "")
    if not identity_sig:
        return "", ""
    # Identity signatures are historically plain text; tolerate HTML too.
    if "<" in identity_sig and ">" in identity_sig:
        html_out, text_out = _render_fragment(identity_sig, "", variables)
    else:
        text_out = render_spintax(render_template_text(identity_sig, variables), "preview")
        html_out = text_to_html(text_out)
    if not text_out.strip():
        return "", ""
    return (f'<div {SIGNATURE_MARKER}>{html_out}</div>', text_out)

def _footer_block(db: Session, business_id: str,
                  variables: dict) -> tuple[str, str]:
    """(html, text) assembled business footer; ('','') when unset/disabled."""
    footer = db.query(BusinessEmailFooter).filter_by(business_id=business_id).first()
    if footer is None or not footer.enabled:
        return "", ""
    body_html, body_text = _render_fragment(footer.body_html, footer.body_text, variables)
    try:
        links = parse_footer_links(footer.links)
    except ValueError:
        links = []
    html_parts, text_parts = [], []
    if footer.logo_url and re.match(r"^(https?://|/)", footer.logo_url.strip()):
        html_parts.append(
            f'<p><img src="{html.escape(footer.logo_url.strip(), quote=True)}" '
            f'alt="{html.escape(variables.get("business_name") or "", quote=True)}"></p>')
    if body_html.strip():
        html_parts.append(body_html)
    if body_text.strip():
        text_parts.append(body_text.strip())
    if (footer.address or "").strip():
        address = render_template_text(footer.address.strip(), variables)
        html_parts.append("<p>" + html.escape(address).replace("\n", "<br>") + "</p>")
        text_parts.append(address)
    if links:
        html_parts.append("<p>" + " | ".join(
            f'<a href="{html.escape(l["url"], quote=True)}">{html.escape(l["label"])}</a>'
            for l in links) + "</p>")
        text_parts.append("\n".join(f'{l["label"]}: {l["url"]}' for l in links))
    if (footer.legal_text or "").strip():
        legal = render_template_text(footer.legal_text.strip(), variables)
        html_parts.append("<p>" + html.escape(legal).replace("\n", "<br>") + "</p>")
        text_parts.append(legal)
    if not html_parts and not text_parts:
        return "", ""
    html_out = f'<div {FOOTER_MARKER}>' + "".join(html_parts) + "</div>"
    return html_out, "\n".join(text_parts)

def _append_block(body_html: str, body_text: str, block_html: str, block_text: str,
                  marker: str) -> tuple[str, str]:
    """Append a footer block exactly once, per format. A block already
    present (marker in HTML / exact text in plain text, e.g. from pasted
    preview output) is never duplicated."""
    if block_html and marker not in body_html:
        body_html = body_html + block_html
    if block_text and block_text.strip() not in body_text:
        body_text = (body_text.rstrip() + "\n\n" + block_text.strip()) if body_text.strip() \
            else block_text.strip()
    return body_html, body_text

def email_variables(db: Session, business_id: str, cb: ContactBusiness | None = None,
                    user: User | None = None, account: SendingAccount | None = None,
                    participant_name: str | None = None,
                    participant_email: str | None = None) -> dict:
    """All render variables: contact (+custom fields), business, sender."""
    variables = contact_variables(db, cb)
    if cb is None and (participant_name or participant_email):
        name = (participant_name or "").strip()
        parts = name.split()
        variables.update({
            "first_name": parts[0] if parts else variables["first_name"],
            "last_name": " ".join(parts[1:]),
            "full_name": name or variables["full_name"],
            "email": participant_email or "",
        })
    business = db.get(Business, business_id)
    sender_name = ((account.from_name if account else "") or
                   (user.name if user else "") or
                   (business.name if business else ""))
    sender_email = ((account.from_email if account else "") or
                    (user.email if user else ""))
    variables.update({
        "business_name": business.name if business else "",
        "sender_name": sender_name,
        "sender_email": sender_email,
        "contact_first_name": variables.get("first_name", ""),
        "contact_last_name": variables.get("last_name", ""),
        "contact_full_name": variables.get("full_name", ""),
        "contact_email": variables.get("email", ""),
        "contact_company": variables.get("company", ""),
    })
    return variables

def render_email(db: Session, *, business_id: str, subject: str = "",
                 body_html: str = "", body_text: str = "",
                 cb: ContactBusiness | None = None, user: User | None = None,
                 user_id: str | None = None,
                 account: SendingAccount | None = None,
                 participant_name: str | None = None,
                 participant_email: str | None = None,
                 purpose: str = "general", include_signature: bool = True,
                 include_footer: bool = True, seed: str = "preview",
                 unsubscribe_placeholder: bool = False) -> dict:
    """Render subject/html/text exactly as the recipient will get them.

    Sanitizes HTML, fills the missing html/text side, substitutes variables
    (contact/custom/business/sender) and spintax, then appends signature
    then business footer exactly once. With unsubscribe_placeholder (campaign
    preview) a placeholder unsubscribe note goes after the footer; real
    sends add the signed unsubscribe link via apply_tracking instead, so it
    is never duplicated."""
    if user is None and user_id:
        user = db.get(User, user_id)
    variables = email_variables(db, business_id, cb, user, account,
                                participant_name, participant_email)
    subj = render_spintax(render_template_text(subject or "", variables), seed)
    from .smart_link_service import protect_smart_link_hrefs
    html_body = sanitize_html(render_spintax(
        render_template_text(protect_smart_link_hrefs(body_html or ""),
                             variables, escape_html=True), seed))
    text_body = render_spintax(render_template_text(body_text or "", variables), seed)
    html_body, text_body = evaluate_conditionals(db, html_body, text_body, cb)
    footer_html, footer_text = _footer_block(db, business_id, variables) \
        if include_footer else ("", "")
    sig_html, sig_text = ("", "")
    if include_signature:
        sig_html, sig_text = _signature_block(
            db, business_id, user.id if user else user_id, account, variables)
    # Presence in either raw format (pasted preview) counts for both, so
    # deriving the missing html/text side cannot re-append the block.
    footer_present = bool((footer_html and FOOTER_MARKER in html_body) or
                          (footer_text and footer_text.strip() in text_body))
    sig_present = bool((sig_html and SIGNATURE_MARKER in html_body) or
                       (sig_text and sig_text.strip() in text_body))
    html_body, text_body = normalize_body(html_body, text_body)
    if (sig_html or sig_text) and not sig_present:
        if FOOTER_MARKER in html_body and sig_html:
            idx = html_body.rfind("<div", 0, html_body.index(FOOTER_MARKER))
            html_body = html_body[:idx] + sig_html + html_body[idx:] if idx >= 0 \
                else html_body + sig_html
        elif sig_html and "data-crm-design-footer" in html_body:
            # Signature goes above the design's locked footer block.
            idx = html_body.rfind("<table", 0, html_body.index("data-crm-design-footer"))
            html_body = html_body[:idx] + sig_html + html_body[idx:] if idx >= 0 \
                else _insert_before_body_end(html_body, sig_html)
        elif sig_html:
            html_body = _insert_before_body_end(html_body, sig_html)
        if sig_text:
            if footer_text and footer_text.strip() in text_body:
                idx = text_body.index(footer_text.strip())
                text_body = (text_body[:idx].rstrip() + "\n\n" + sig_text.strip()
                             + "\n\n" + text_body[idx:])
            else:
                text_body = (text_body.rstrip() + "\n\n" + sig_text.strip()) \
                    if text_body.strip() else sig_text.strip()
    if (footer_html or footer_text) and not footer_present:
        if footer_html and FOOTER_MARKER not in html_body and "</body>" in html_body.lower():
            html_body = _insert_before_body_end(html_body, footer_html)
            if footer_text and footer_text.strip() not in text_body:
                text_body = (text_body.rstrip() + "\n\n" + footer_text.strip()) \
                    if text_body.strip() else footer_text.strip()
        else:
            html_body, text_body = _append_block(html_body, text_body,
                                                 footer_html, footer_text, FOOTER_MARKER)
    if unsubscribe_placeholder and purpose == "campaign":
        if "data-crm-unsubscribe" not in html_body and "/unsubscribe/" not in html_body:
            html_body = _insert_before_body_end(html_body,
                '<p data-crm-unsubscribe="preview">You received this email '
                'from our team. <a href="#">Unsubscribe</a> '
                '(link added when sending)</p>')
        text_body = text_body.replace("\n\nUnsubscribe: (link added when sending)", "")
    if "Unsubscribe:" not in text_body and "/unsubscribe/" not in text_body:
            text_body = (text_body.rstrip() +
                         "\n\nUnsubscribe: (link added when sending)")
    return {"subject": subj, "html": html_body, "text": text_body,
            "body_html": html_body, "body_text": text_body,
            "variables": variables,
            "from_name": (account.from_name if account else "") or variables["sender_name"],
            "from_email": account.from_email if account else ""}

# ---------- signed tokens (tracking / unsubscribe) ----------
def _sign(payload: str) -> str:
    key = get_settings().secret_key.encode()
    sig = hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=") + "." + sig

def _unsign(token: str) -> str | None:
    try:
        payload_b64, sig = token.rsplit(".", 1)
        payload = base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)).decode()
    except Exception:
        return None
    key = get_settings().secret_key.encode()
    expected = hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()[:32]
    return payload if hmac.compare_digest(sig, expected) else None

def tracking_token(send_id: str) -> str: return _sign(f"track:{send_id}")
def parse_tracking_token(token: str) -> str | None:
    p = _unsign(token)
    return p.split(":", 1)[1] if p and p.startswith("track:") else None
def click_token(send_id: str, url: str) -> str: return _sign(f"click:{send_id}:{url}")
def parse_click_token(token: str):
    p = _unsign(token)
    if p and p.startswith("click:"):
        _, send_id, url = p.split(":", 2); return send_id, url
    return None
def unsubscribe_token(business_id: str, cb_id: str, email: str) -> str:
    return _sign(f"unsub:{business_id}:{cb_id}:{email.lower()}")
def parse_unsubscribe_token(token: str):
    p = _unsign(token)
    if p and p.startswith("unsub:"):
        parts = p.split(":", 3)
        if len(parts) == 4: return parts[1], parts[2], parts[3]
    return None

def base_url() -> str: return get_settings().public_base_url.rstrip("/")

def apply_tracking(body_html: str, send: EmailSend, track_opens: bool, track_clicks: bool,
                   business_id: str, cb_id: str, email: str) -> str:
    out = body_html or ""
    if track_clicks:
        def repl(m):
            url = html.unescape(m.group(2))
            if url.startswith(("mailto:", "tel:", "#")): return m.group(0)
            return f'{m.group(1)}{base_url()}/api/v1/public/email/click/{click_token(send.id, url)}"'
        out = re.sub(r'(href=")(https?://[^"]+)"', repl, out)
    # A pasted preview placeholder is replaced by the real signed link.
    out = re.sub(r'<p data-crm-unsubscribe="preview">.*?</p>', "", out, flags=re.S)
    unsub = f"{base_url()}/api/v1/public/email/unsubscribe/{unsubscribe_token(business_id, cb_id, email)}"
    footer = ""
    if "/unsubscribe/" not in out and "data-crm-unsubscribe" not in out:
        footer = (f'<p data-crm-unsubscribe="1" style="color:#777777;font-size:12px">You received this email from our team. '
                  f'<a href="{unsub}">Unsubscribe</a></p>')
    if track_opens and "/open/" not in out:
        footer += f'<img src="{base_url()}/api/v1/public/email/open/{tracking_token(send.id)}.gif" width="1" height="1" alt="">'
    return _insert_before_body_end(out, footer)

# ---------- suppression ----------
def is_suppressed(db: Session, business_id: str, email: str) -> Suppression | None:
    return db.query(Suppression).filter_by(business_id=business_id, email=email.lower()).first()

def suppress(db: Session, business_id: str, email: str, reason: str,
             cb: ContactBusiness | None = None, details: str | None = None,
             campaign_id: str | None = None) -> Suppression:
    email = email.lower()
    row = is_suppressed(db, business_id, email)
    if not row:
        row = Suppression(business_id=business_id, email=email, reason=reason,
                          details=details, contact_business_id=cb.id if cb else None,
                          campaign_id=campaign_id)
        db.add(row)
    elif campaign_id and not row.campaign_id:
        row.campaign_id = campaign_id
    if cb is not None:
        cb.email_status = {"unsubscribe": "unsubscribed", "bounce": "bounced",
                           "complaint": "complained"}.get(reason, "suppressed")
        stop_enrollments(db, cb, reason)
    return row

def stop_enrollments(db: Session, cb: ContactBusiness, reason: str):
    status = {"unsubscribe": "unsubscribed", "bounce": "bounced",
              "complaint": "stopped", "reply": "replied"}.get(reason, "stopped")
    for enr in db.query(SequenceEnrollment).filter_by(
            contact_business_id=cb.id, status="active").all():
        seq = db.get(EmailSequence, enr.sequence_id)
        if reason == "reply" and seq and not seq.stop_on_reply: continue
        if reason == "bounce" and seq and not seq.stop_on_bounce: continue
        if reason == "unsubscribe" and seq and not seq.stop_on_unsubscribe: continue
        enr.status = status; enr.stopped_reason = reason; enr.next_send_at = None

# ---------- SMTP transport ----------
def build_message(account: SendingAccount, to_email: str, subject: str,
                  body_html: str, body_text: str, unsub_url: str | None = None,
                  in_reply_to: str | None = None, references: list[str] | None = None) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((account.from_name or "", account.from_email))
    msg["To"] = to_email
    msg["Subject"] = subject.replace("\r", " ").replace("\n", " ")[:500]
    if account.reply_to: msg["Reply-To"] = account.reply_to
    if getattr(account, "business_id", None): msg["X-CRM-Business-Id"] = str(account.business_id)
    if getattr(account, "email_identity_id", None):
        msg["X-CRM-Identity-Id"] = str(account.email_identity_id)
    msg["Message-ID"] = make_msgid(domain=account.from_email.split("@")[-1])
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to.replace("\r", " ").replace("\n", " ")[:300]
    if references:
        msg["References"] = " ".join(
            r.replace("\r", " ").replace("\n", " ")[:300] for r in references[-20:])
    if unsub_url:
        msg["List-Unsubscribe"] = f"<{unsub_url}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(body_text or re.sub(r"<[^>]+>", " ", body_html or ""))
    if body_html: msg.add_alternative(body_html, subtype="html")
    return msg

def send_smtp(account: SendingAccount, msg: EmailMessage) -> str:
    """Real send via the account transport (SMTP / SES SMTP / SES API).
    Tests monkeypatch this or inject SES_TRANSPORT. Returns Message-ID."""
    if account.provider == "ses_api":
        return ses_send(account, msg)
    validate_email_host(account.host)
    _assert_host_resolves_public(account.host.lower())
    password = decrypt_secret(account.password_encrypted)
    if account.use_ssl:
        server = smtplib.SMTP_SSL(account.host, account.port, timeout=20,
                                  context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(account.host, account.port, timeout=20)
    try:
        if account.use_tls and not account.use_ssl:
            server.starttls(context=ssl.create_default_context())
        if account.username:
            server.login(account.username, password or "")
        server.send_message(msg)
    finally:
        try: server.quit()
        except Exception: pass
    return msg["Message-ID"]

def test_smtp_connection(account: SendingAccount) -> None:
    if account.provider == "ses_api":
        ses_test_connection(account); return
    validate_email_host(account.host)
    _assert_host_resolves_public(account.host.lower())
    password = decrypt_secret(account.password_encrypted)
    if account.use_ssl:
        server = smtplib.SMTP_SSL(account.host, account.port, timeout=15,
                                  context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(account.host, account.port, timeout=15)
    try:
        if account.use_tls and not account.use_ssl:
            server.starttls(context=ssl.create_default_context())
        if account.username: server.login(account.username, password or "")
    finally:
        try: server.quit()
        except Exception: pass

# ---------- identity assignment helpers (email connections) ----------
def account_identity(db: Session, account: SendingAccount | None) -> EmailIdentity | None:
    if not account or not account.email_identity_id:
        return None
    return db.get(EmailIdentity, account.email_identity_id)

def is_system_account(db: Session, account: SendingAccount | None) -> bool:
    ident = account_identity(db, account)
    return bool(ident and ident.is_system)

def default_identity_account(db: Session, business_id: str, purpose: str,
                             user_id: str | None = None) -> SendingAccount | None:
    """Shadow account of the default campaign/transactional/inbox identity
    for a business (inbox defaults are per user)."""
    flag = {"campaign": EmailIdentityAssignment.is_default_campaign,
            "transactional": EmailIdentityAssignment.is_default_transactional,
            "inbox": EmailIdentityAssignment.is_default_inbox}[purpose]
    can = {"campaign": EmailIdentityAssignment.can_campaign,
           "transactional": EmailIdentityAssignment.can_transactional,
           "inbox": EmailIdentityAssignment.can_inbox}[purpose]
    q = db.query(EmailIdentityAssignment).filter(
        EmailIdentityAssignment.business_id == business_id, flag.is_(True), can.is_(True))
    rows = q.all()
    for row in rows:
        if purpose == "inbox" and row.user_id != user_id:
            continue
        if purpose != "inbox" and row.user_id not in (None, user_id):
            continue
        ident = db.get(EmailIdentity, row.identity_id)
        if not ident or not ident.is_active or ident.deleted_at or ident.is_system:
            continue
        acc = db.query(SendingAccount).filter_by(
            business_id=business_id, email_identity_id=ident.id, is_active=True).filter(
            SendingAccount.deleted_at.is_(None)).first()
        if acc:
            return acc
    return None

# ---------- caps / windows / rotation ----------
def effective_daily_cap(account: SendingAccount, at: datetime | None = None) -> int:
    cap = account.daily_limit
    if account.warmup_enabled and account.warmup_started_at:
        start = account.warmup_started_at
        if start.tzinfo is None: start = start.replace(tzinfo=timezone.utc)
        days = max(0, ((at or now()) - start).days)
        cap = min(cap, account.warmup_start_cap + account.warmup_daily_increment * days)
    return max(0, cap)

def sent_today(db: Session, account_id: str, at: datetime | None = None) -> int:
    at = at or now()
    start = at.replace(hour=0, minute=0, second=0, microsecond=0)
    return db.query(EmailSend).filter(
        EmailSend.sending_account_id == account_id,
        EmailSend.status.in_(["sent", "delivered"]),
        EmailSend.sent_at >= start).count()

def pick_account(db: Session, business_id: str, account_ids: list[str],
                 at: datetime | None = None) -> SendingAccount | None:
    """Rotation: active account under its cap with fewest sends today."""
    candidates = []
    for aid in account_ids:
        acc = db.query(SendingAccount).filter_by(id=aid, business_id=business_id,
                                                 is_active=True).filter(
            SendingAccount.deleted_at.is_(None)).first()
        if acc and not is_system_account(db, acc) and sent_today(db, acc.id, at) < effective_daily_cap(acc, at):
            candidates.append((sent_today(db, acc.id, at), acc))
    return min(candidates, key=lambda x: x[0])[1] if candidates else None

def in_window(seq: EmailSequence, at: datetime) -> bool:
    try: tz = ZoneInfo(seq.window_timezone)
    except Exception: tz = timezone.utc
    local = at.astimezone(tz)
    weekdays = json.loads(seq.window_weekdays or "[0,1,2,3,4]")
    return local.weekday() in weekdays and seq.window_start_hour <= local.hour < seq.window_end_hour

def next_window_start(seq: EmailSequence, at: datetime) -> datetime:
    probe = at + timedelta(hours=1)
    for _ in range(24 * 8):
        if in_window(seq, probe): return probe
        probe += timedelta(hours=1)
    return at + timedelta(days=1)

# ---------- queue processing ----------
def _timeline(db, cb, title, details=None):
    db.add(TimelineEvent(business_id=cb.business_id, contact_business_id=cb.id,
                         event_type="email", title=title,
                         details=json.dumps(details) if details else None))

def _deliver(db: Session, send: EmailSend, account: SendingAccount, subject: str,
             body_html: str, body_text: str, track_opens: bool, track_clicks: bool,
             sender, user_id: str | None = None,
             at: datetime | None = None) -> bool:
    """Campaign/sequence/automation send: shared render (variables +
    signature + business footer exactly once), then tracking/unsubscribe
    footer after the business footer, never duplicated."""
    cb = db.get(ContactBusiness, send.contact_business_id) if send.contact_business_id else None
    rendered = render_email(db, business_id=send.business_id, subject=subject,
                            body_html=body_html, body_text=body_text, cb=cb,
                            user_id=user_id, account=account, purpose="campaign",
                            seed=send.dedupe_key)
    subj, html_body, text_body = rendered["subject"], rendered["html"], rendered["text"]
    cb_id = cb.id if cb else "-"
    unsub_url = f"{base_url()}/api/v1/public/email/unsubscribe/{unsubscribe_token(send.business_id, cb_id, send.to_email)}"
    html_body = apply_tracking(html_body, send, track_opens, track_clicks,
                               send.business_id, cb_id, send.to_email)
    text_body = text_body.replace("\n\nUnsubscribe: (link added when sending)", "")
    if "Unsubscribe:" not in text_body and "/unsubscribe/" not in text_body:
        text_body = text_body.rstrip() + f"\n\nUnsubscribe: {unsub_url}"
    # Smart links: {{smart_link:<slug>}} / href="smartlink:<slug>" become
    # per-contact signed /s/<slug> URLs with source attribution. Done
    # after apply_tracking so smart links are not click-tracking wrapped.
    from .smart_link_service import substitute_smart_links
    if send.campaign_id:
        _sl_source = ("campaign", send.campaign_id)
    elif send.sequence_id:
        _sl_source = ("sequence", send.sequence_id)
    elif (send.dedupe_key or "").startswith("automation:"):
        _sl_source = ("automation", send.dedupe_key.split(":")[1])
    else:
        _sl_source = ("email", send.id)
    html_body, text_body = substitute_smart_links(
        db, html_body, text_body, business_id=send.business_id, cb=cb,
        source_type=_sl_source[0], source_id=_sl_source[1],
        email_send_id=send.id)
    msg = build_message(account, send.to_email, subj, html_body, text_body, unsub_url)
    send.subject = subj; send.sending_account_id = account.id
    send.email_identity_id = account.email_identity_id
    try:
        send.message_id = sender(account, msg)
        send.status = "sent"; send.sent_at = at or now(); send.error = None
        if cb: _timeline(db, cb, f"Email sent: {subj}", {"send_id": send.id, "variant": send.variant})
        return True
    except Exception as exc:  # provider failure must not corrupt state
        send.status = "failed"; send.error = str(exc)[:500]
        log_system_event(db, level="error", source="email",
                         message=f"Email send failed ({account.provider}): {exc}",
                         exc=exc, business_id=send.business_id, user_id=user_id,
                         context={"send_id": send.id,
                                  "sending_account_id": account.id,
                                  "provider": account.provider})
        return False

def _guard_recipient(db, business_id, cb) -> str | None:
    """Return skip status or None if sendable. Checked before EVERY send."""
    if cb is None or not cb.contact.email: return "skipped_status"
    if is_suppressed(db, business_id, cb.contact.email): return "skipped_suppressed"
    if cb.email_status in BAD_EMAIL_STATUSES: return "skipped_status"
    return None

CAMPAIGN_BATCH_LIMIT = 1000

def _campaign_account(db, campaign):
    account = db.get(SendingAccount, campaign.sending_account_id) \
        if campaign.sending_account_id else None
    if account is None:
        account = default_identity_account(db, campaign.business_id, "campaign",
                                           campaign.created_by_user_id)
        if account:
            campaign.sending_account_id = account.id
            campaign.email_identity_id = account.email_identity_id
    if account is not None and is_system_account(db, account):
        return None  # system identity is hard-blocked for campaigns
    return account

def account_cap_for_date(account):
    """Callable(date, day_index) -> forecast account daily/warmup cap."""
    def _cap(d, _idx):
        at = datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc)
        return effective_daily_cap(account, at) if account else None
    return _cap

def _backfill_recipients(db, campaign, at):
    """Legacy queued sends (pre-0020) get recipient queue rows."""
    if db.query(CampaignRecipient).filter_by(campaign_id=campaign.id).count():
        return
    sends = db.query(EmailSend).filter_by(campaign_id=campaign.id,
                                          status="queued") \
        .order_by(EmailSend.created_at, EmailSend.id).all()
    for i, send in enumerate(sends):
        when = send.scheduled_for or campaign.scheduled_at or at
        if when.tzinfo is None: when = when.replace(tzinfo=timezone.utc)
        send.scheduled_for = when
        cb = db.get(ContactBusiness, send.contact_business_id) \
            if send.contact_business_id else None
        name = ""
        if cb and cb.contact:
            name = f"{cb.contact.first_name or ''} {cb.contact.last_name or ''}".strip()
        db.add(CampaignRecipient(
            business_id=campaign.business_id, campaign_id=campaign.id,
            contact_business_id=send.contact_business_id,
            email=(send.to_email or "").lower(), name=name, status="pending",
            scheduled_for=when, position=i, variant=send.variant,
            email_send_id=send.id))
    if sends:
        campaign.audience_count = len(sends)
    db.flush()

def _recover_stale_claims(db, campaign, at):
    """Worker restart safety: a recipient claimed ('sending') by a dead
    worker returns to pending unless its send already went out."""
    stale = db.query(CampaignRecipient).filter(
        CampaignRecipient.campaign_id == campaign.id,
        CampaignRecipient.status == "sending",
        CampaignRecipient.claimed_at < at - timedelta(minutes=15)).all()
    for r in stale:
        send = db.get(EmailSend, r.email_send_id) if r.email_send_id else None
        if send and send.status in {"sent", "delivered"}:
            r.status = send.status; r.sent_at = send.sent_at
        elif send and send.status.startswith("skipped"):
            r.status = send.status
        else:
            r.status = "pending"; r.claimed_at = None
            if send and send.status == "failed":
                send.status = "queued"; send.error = None
    if stale: db.flush()

def _refresh_dynamic_audience(db, campaign, account, at):
    """Dynamic audience: while sending, new matches join the queue (pace
    caps still apply in the worker) and pending leavers are cancelled."""
    from .campaign_service import (add_recipients, audience_from_campaign,
                                   resolve_audience)
    resolved = resolve_audience(db, campaign.business_id,
                                audience_from_campaign(campaign))
    people = resolved["recipients"]
    current_ids = {p["contact_business_id"] for p in people}
    pending = db.query(CampaignRecipient).filter_by(
        campaign_id=campaign.id, status="pending").all()
    for r in pending:
        if r.contact_business_id not in current_ids:
            r.status = "cancelled"; r.last_error = "No longer in dynamic audience"
            send = db.get(EmailSend, r.email_send_id) if r.email_send_id else None
            if send and send.status == "queued":
                send.status = "skipped_status"; send.error = r.last_error
    max_pos = db.query(CampaignRecipient.position).filter_by(
        campaign_id=campaign.id).order_by(
            CampaignRecipient.position.desc()).first()
    created = add_recipients(db, campaign, account, people, [at] * len(people),
                             start_position=(max_pos[0] + 1) if max_pos else 0)
    if created:
        campaign.audience_count = db.query(CampaignRecipient) \
            .filter_by(campaign_id=campaign.id).count()
    db.flush()
    return created

def _complete_campaign(db, campaign, at):
    campaign.status = "sent"
    campaign.sent_at = at
    campaign.completed_at = at
    failed = db.query(CampaignRecipient).filter_by(
        campaign_id=campaign.id, status="failed").count()
    sent = db.query(CampaignRecipient).filter(
        CampaignRecipient.campaign_id == campaign.id,
        CampaignRecipient.status.in_(["sent", "delivered"])).count()
    if failed:
        log_system_event(db, level="warning", source="email",
                         message=f"Campaign '{campaign.name}' finished with "
                                 f"{failed} failed send(s)",
                         business_id=campaign.business_id,
                         user_id=campaign.created_by_user_id,
                         context={"campaign_id": campaign.id, "failed": failed,
                                  "sent": sent})
    if campaign.created_by_user_id:
        try:
            from .notification_service import create_notification
            create_notification(
                db, business_id=campaign.business_id,
                user_id=campaign.created_by_user_id,
                notification_type="campaign_completed",
                title=f"Campaign finished: {campaign.name}",
                body=f"{sent} sent, {failed} failed.",
                entity_type="email_campaign", entity_id=campaign.id,
                link_url="/email", dedupe_key=f"campaign_completed:{campaign.id}")
        except Exception:
            pass  # notification must never break sending

def process_campaign_job(db: Session, job: EmailJob, sender=send_smtp,
                         at: datetime | None = None) -> dict:
    """Paced campaign engine. Due recipients (scheduled_for <= now) are
    claimed atomically (pending -> sending) so parallel/restarted workers
    cannot double-send; campaign pace AND account daily/warmup caps both
    apply (lower wins) with overflow deferred to the next eligible day.
    Suppression/unsubscribed/bounced are rechecked at send time."""
    from sqlalchemy import func as _func, update as _update
    from .campaign_service import (local_day_bounds, next_eligible_start,
                                   pace_cap_today, plan_from_campaign)
    at = at or now()
    if at.tzinfo is None: at = at.replace(tzinfo=timezone.utc)
    payload = json.loads(job.payload or "{}")
    campaign = db.get(EmailCampaign, payload.get("campaign_id", ""))
    if not campaign or campaign.deleted_at: return {"skipped": "campaign_missing"}
    if campaign.status in {"cancelled", "paused"}: return {"skipped": campaign.status}
    if campaign.archived_at: return {"skipped": "archived"}
    account = _campaign_account(db, campaign)
    _backfill_recipients(db, campaign, at)
    _recover_stale_claims(db, campaign, at)
    if campaign.audience_mode == "dynamic" and campaign.launched_at:
        _refresh_dynamic_audience(db, campaign, account, at)
    plan = plan_from_campaign(campaign)
    tz_name = plan["pace_timezone"]
    day_start, day_end = local_day_bounds(tz_name, at)

    def _sent_between(model_col_status, extra):
        return db.query(_func.count(EmailSend.id)).filter(
            EmailSend.status.in_(["sent", "delivered"]),
            EmailSend.sent_at >= day_start, EmailSend.sent_at < day_end,
            extra).scalar() or 0

    pace_cap = pace_cap_today(plan, at)
    campaign_sent_today = _sent_between(
        None, EmailSend.campaign_id == campaign.id)
    account_sent_today = _sent_between(
        None, EmailSend.sending_account_id == account.id) if account else 0
    account_cap = effective_daily_cap(account, at) if account else 0
    allowed = None
    if pace_cap is not None:
        allowed = max(0, pace_cap - campaign_sent_today)
    if account:
        account_allowed = max(0, account_cap - account_sent_today)
        allowed = account_allowed if allowed is None else min(allowed, account_allowed)

    due = db.query(CampaignRecipient).filter(
        CampaignRecipient.campaign_id == campaign.id,
        CampaignRecipient.status == "pending",
        CampaignRecipient.scheduled_for <= at) \
        .order_by(CampaignRecipient.scheduled_for, CampaignRecipient.position) \
        .limit(CAMPAIGN_BATCH_LIMIT).all()
    sent = skipped = failed = deferred = 0
    for recipient in due:
        cb = db.get(ContactBusiness, recipient.contact_business_id) \
            if recipient.contact_business_id else None
        skip = _guard_recipient(db, campaign.business_id, cb)
        # Snapshot email may differ from current contact email; suppression
        # is checked against both.
        if not skip and is_suppressed(db, campaign.business_id, recipient.email):
            skip = "skipped_suppressed"
        send = db.get(EmailSend, recipient.email_send_id) \
            if recipient.email_send_id else None
        if skip:
            recipient.status = skip; skipped += 1
            if send and send.status == "queued": send.status = skip
            continue
        if not account or not account.is_active:
            recipient.status = "failed"
            recipient.last_error = "No active sending account"; failed += 1
            if send: send.status = "failed"; send.error = recipient.last_error
            log_system_event(db, level="error", source="email",
                             message=f"Campaign '{campaign.name}' has no active "
                                     "sending account",
                             business_id=campaign.business_id,
                             context={"campaign_id": campaign.id})
            continue
        if allowed is not None and allowed <= 0:
            # Lower cap wins: defer to the next eligible day, never exceed.
            recipient.scheduled_for = next_eligible_start(plan, at)
            if send: send.scheduled_for = recipient.scheduled_for
            deferred += 1
            continue
        # Atomic claim: only one worker wins pending -> sending.
        claimed = db.execute(_update(CampaignRecipient).where(
            CampaignRecipient.id == recipient.id,
            CampaignRecipient.status == "pending").values(
                status="sending", claimed_at=at,
                attempts=CampaignRecipient.attempts + 1)).rowcount
        db.flush()
        if not claimed:
            continue  # another worker owns it
        recipient.status = "sending"; recipient.claimed_at = at
        if send is None:
            send = EmailSend(business_id=campaign.business_id,
                             campaign_id=campaign.id,
                             contact_business_id=recipient.contact_business_id,
                             to_email=recipient.email, variant=recipient.variant,
                             dedupe_key=f"campaign:{campaign.id}:cb:{recipient.contact_business_id}",
                             scheduled_for=recipient.scheduled_for)
            db.add(send); db.flush(); recipient.email_send_id = send.id
        if send.status in {"sent", "delivered"}:
            recipient.status = send.status; recipient.sent_at = send.sent_at
            continue  # idempotent replay
        send.status = "queued"; send.error = None
        subject = campaign.subject_b if (recipient.variant == "B"
                                         and campaign.subject_b) else campaign.subject
        ok = _deliver(db, send, account, subject, campaign.body_html,
                      campaign.body_text, campaign.track_opens,
                      campaign.track_clicks, sender,
                      user_id=campaign.created_by_user_id, at=at)
        if ok:
            recipient.status = "sent"; recipient.sent_at = send.sent_at
            recipient.last_error = None; sent += 1
            if allowed is not None: allowed -= 1
        else:
            recipient.status = "failed"; recipient.last_error = send.error
            failed += 1
    db.flush()
    remaining = db.query(CampaignRecipient).filter(
        CampaignRecipient.campaign_id == campaign.id,
        CampaignRecipient.status.in_(["pending", "sending"])).count()
    if remaining:
        next_due = db.query(_func.min(CampaignRecipient.scheduled_for)).filter(
            CampaignRecipient.campaign_id == campaign.id,
            CampaignRecipient.status == "pending").scalar()
        job.status = "pending"
        if next_due is not None and next_due.tzinfo is None:
            next_due = next_due.replace(tzinfo=timezone.utc)
        # More already-due work (batch limit) -> run again immediately;
        # otherwise wake at the next batch (worker also polls).
        job.run_at = at if (next_due and next_due <= at) else (next_due or at + timedelta(hours=1))
        ever_sent = db.query(CampaignRecipient).filter(
            CampaignRecipient.campaign_id == campaign.id,
            CampaignRecipient.status.in_(
                ["sent", "delivered", "bounced", "complained", "failed",
                 "skipped_suppressed", "skipped_status"])).count()
        campaign.status = "scheduled" if (not ever_sent and next_due
                                          and next_due > at) else "sending"
    else:
        _complete_campaign(db, campaign, at)
    db.flush()
    return {"sent": sent, "skipped": skipped, "failed": failed,
            "deferred": deferred, "remaining": remaining}

def process_sequence_job(db: Session, job: EmailJob, sender=send_smtp) -> dict:
    payload = json.loads(job.payload or "{}")
    enr = db.get(SequenceEnrollment, payload.get("enrollment_id", ""))
    if not enr or enr.status != "active": return {"skipped": "enrollment_inactive"}
    seq = db.get(EmailSequence, enr.sequence_id)
    if not seq or seq.status != "active": return {"skipped": "sequence_inactive"}
    steps = sorted(seq.steps, key=lambda s: s.sort_order)
    if enr.current_step_order >= len(steps):
        enr.status = "completed"; enr.next_send_at = None; return {"completed": True}
    step = steps[enr.current_step_order]
    cb = db.get(ContactBusiness, enr.contact_business_id)
    skip = _guard_recipient(db, seq.business_id, cb)
    dedupe = f"seq:{seq.id}:step:{step.id}:cb:{enr.contact_business_id}"
    send = db.query(EmailSend).filter_by(dedupe_key=dedupe).first()
    if skip:
        if not send:
            send = EmailSend(business_id=seq.business_id, sequence_id=seq.id, step_id=step.id,
                             enrollment_id=enr.id, contact_business_id=enr.contact_business_id,
                             to_email=(cb.contact.email if cb and cb.contact.email else ""),
                             status=skip, dedupe_key=dedupe)
            db.add(send)
        enr.status = "unsubscribed" if skip == "skipped_suppressed" else "stopped"
        enr.stopped_reason = skip; enr.next_send_at = None
        return {"skipped": skip}
    at = now()
    if not in_window(seq, at):
        job.status = "pending"; job.run_at = next_window_start(seq, at)
        enr.next_send_at = job.run_at
        return {"deferred": "outside_window", "run_at": job.run_at.isoformat()}
    if seq.daily_cap:
        start = at.replace(hour=0, minute=0, second=0, microsecond=0)
        today = db.query(EmailSend).filter(EmailSend.sequence_id == seq.id,
            EmailSend.status.in_(["sent", "delivered"]), EmailSend.sent_at >= start).count()
        if today >= seq.daily_cap:
            job.status = "pending"; job.run_at = at + timedelta(hours=1)
            return {"deferred": "sequence_daily_cap"}
    account_ids = json.loads(seq.sending_account_ids or "[]")
    if not account_ids:
        default_acc = default_identity_account(db, seq.business_id, "campaign",
                                               seq.created_by_user_id)
        account_ids = [default_acc.id] if default_acc else []
    account = pick_account(db, seq.business_id, account_ids, at)
    if not account:
        job.status = "pending"; job.run_at = at + timedelta(hours=1)
        return {"deferred": "account_caps"}
    variant = "B" if (step.subject_b or step.body_html_b) and \
        int(hashlib.sha256(dedupe.encode()).hexdigest(), 16) % 100 < step.ab_split_percent else "A"
    if not send:
        send = EmailSend(business_id=seq.business_id, sequence_id=seq.id, step_id=step.id,
                         enrollment_id=enr.id, contact_business_id=enr.contact_business_id,
                         to_email=cb.contact.email, variant=variant, dedupe_key=dedupe)
        db.add(send); db.flush()
    if send.status in {"sent", "delivered"}:
        pass  # idempotent replay: advance without resending
    else:
        subject = step.subject_b if variant == "B" and step.subject_b else step.subject
        body_html = step.body_html_b if variant == "B" and step.body_html_b else step.body_html
        body_text = step.body_text_b if variant == "B" and step.body_text_b else step.body_text
        ok = _deliver(db, send, account, subject, body_html, body_text,
                      seq.track_opens, seq.track_clicks, sender,
                      user_id=seq.created_by_user_id)
        if not ok:
            job.status = "pending"; job.attempts += 1
            job.run_at = at + timedelta(minutes=15 * min(job.attempts, 8))
            job.last_error = send.error
            send.status = "queued"
            return {"failed": send.error}
    enr.current_step_order += 1
    if enr.current_step_order >= len(steps):
        enr.status = "completed"; enr.next_send_at = None
    else:
        nxt = steps[enr.current_step_order]
        enr.next_send_at = at + timedelta(days=nxt.delay_days, hours=nxt.delay_hours)
        db.add(EmailJob(business_id=seq.business_id, job_type="sequence_step",
                        payload=json.dumps({"enrollment_id": enr.id}),
                        dedupe_key=f"job:seq:{seq.id}:enr:{enr.id}:step:{enr.current_step_order}",
                        run_at=enr.next_send_at))
    db.flush()
    return {"sent": 1, "variant": send.variant, "enrollment_status": enr.status}

def process_automation_email_job(db: Session, job: EmailJob, sender=send_smtp) -> dict:
    """Phase 9: send one automation-queued email (suppression rechecked)."""
    payload = json.loads(job.payload or "{}")
    send = db.get(EmailSend, payload.get("send_id", ""))
    if not send or send.business_id != job.business_id:
        return {"skipped": "send_missing"}
    if send.status in {"sent", "delivered"}:
        return {"sent": 0, "idempotent": True}
    cb = db.get(ContactBusiness, send.contact_business_id) if send.contact_business_id else None
    skip = _guard_recipient(db, job.business_id, cb)
    if skip:
        send.status = skip
        return {"skipped": skip}
    account = db.get(SendingAccount, send.sending_account_id) if send.sending_account_id else None
    if account is not None and is_system_account(db, account):
        send.status = "failed"; send.error = "System identity cannot send campaigns/automations"
        return {"failed": send.error}
    if not account or not account.is_active:
        send.status = "failed"; send.error = "No active sending account"
        return {"failed": send.error}
    if sent_today(db, account.id) >= effective_daily_cap(account):
        job.status = "pending"; job.run_at = now() + timedelta(hours=1)
        return {"deferred": "account_daily_cap"}
    template = db.get(EmailTemplate, payload["template_id"]) if payload.get("template_id") else None
    if template and (template.business_id != job.business_id or template.deleted_at
                     or getattr(template, "visibility", "shared") != "shared"):
        template = None  # automations may only use shared templates
    subject = payload.get("subject") or (template.subject if template else send.subject)
    body_html = payload.get("body_html") or (template.body_html if template else "")
    body_text = payload.get("body_text") or (template.body_text if template else "")
    ok = _deliver(db, send, account, subject, body_html, body_text, True, True, sender,
                  user_id=payload.get("user_id"))
    return {"sent": 1} if ok else {"failed": send.error}


def process_due_jobs(db: Session, limit: int = 50, sender=send_smtp) -> list[dict]:
    jobs = db.query(EmailJob).filter(EmailJob.status == "pending",
                                     EmailJob.run_at <= now()).order_by(EmailJob.run_at).limit(limit).all()
    results = []
    for job in jobs:
        job.status = "running"; job.attempts += 1; db.flush()
        try:
            if job.job_type == "campaign_send":
                result = process_campaign_job(db, job, sender)
            elif job.job_type == "sequence_step":
                result = process_sequence_job(db, job, sender)
            elif job.job_type == "automation_email":
                result = process_automation_email_job(db, job, sender)
            else:
                result = {"skipped": "unknown_job_type"}
            if job.status == "running": job.status = "done"
            results.append({"job_id": job.id, "type": job.job_type, **result})
        except Exception as exc:
            job.status = "pending" if job.attempts < 5 else "failed"
            job.last_error = str(exc)[:500]
            log_system_event(db, level="error" if job.status == "failed" else "warning",
                             source="worker",
                             message=f"Email job {job.job_type} failed "
                                     f"(attempt {job.attempts}): {exc}",
                             exc=exc, business_id=job.business_id,
                             context={"job_id": job.id, "job_type": job.job_type,
                                      "attempts": job.attempts})
            job.run_at = now() + timedelta(minutes=5 * job.attempts)
            results.append({"job_id": job.id, "type": job.job_type, "error": str(exc)[:200]})
        db.commit()
    return results

def queue_stats(db: Session, business_id: str) -> dict:
    rows = db.query(EmailJob).filter_by(business_id=business_id).all()
    out = {"pending": 0, "running": 0, "done": 0, "failed": 0}
    for r in rows: out[r.status] = out.get(r.status, 0) + 1
    return out
