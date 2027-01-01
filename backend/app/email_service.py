"""Phase 7 email engine: encryption, rendering, sanitization, SMTP transport,
suppression, queue processing (campaigns + cold sequences), tracking tokens.

Provider-agnostic: SMTP now (Mailpit locally); SES/Resend adapters can
implement the same send_smtp-shaped callable later. No real credentials are
required to run/tests: tests inject a fake sender.
"""
import base64, hashlib, hmac, html, json, random, re, smtplib, ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (ContactBusiness, CustomField, CustomFieldValue, EmailCampaign,
                     EmailJob, EmailSend, EmailSequence, EmailTemplate, SendingAccount,
                     SequenceEnrollment, SequenceStep, Suppression, TimelineEvent)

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

# ---------- HTML sanitization (allowlist) ----------
ALLOWED_TAGS = {"p","br","div","span","a","strong","b","em","i","u","ul","ol","li",
                "h1","h2","h3","h4","blockquote","table","thead","tbody","tr","td","th","img","hr"}
ALLOWED_ATTRS = {"a": {"href","title"}, "img": {"src","alt","width","height"},
                 "td": {"align"}, "th": {"align"}, "p": {"align"}, "div": {"align"}, "span": {"style"}}
SAFE_STYLE = re.compile(r"^(color|font-size|font-weight|text-align|line-height|margin|padding)\s*:\s*[a-zA-Z0-9#\s\.,%\-]+$")

class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True); self.out = []; self.skip = 0
    def handle_starttag(self, tag, attrs):
        if tag in {"script","style","iframe","object","form","button"}: self.skip += 1; return
        if self.skip or tag not in ALLOWED_TAGS: return
        keep = []
        for k, v in attrs:
            if k.startswith("on") or k not in ALLOWED_ATTRS.get(tag, set()): continue
            v = v or ""
            if k in {"href","src"} and not re.match(r"^(https?://|mailto:|tel:|#|/)", v.strip(), re.I): continue
            if k == "style":
                v = "; ".join(p.strip() for p in v.split(";") if SAFE_STYLE.match(p.strip()))
                if not v: continue
            keep.append(f' {k}="{html.escape(v, quote=True)}"')
        self.out.append(f"<{tag}{''.join(keep)}>")
    def handle_endtag(self, tag):
        if tag in {"script","style","iframe","object","form","button"}:
            self.skip = max(0, self.skip - 1); return
        if self.skip or tag not in ALLOWED_TAGS or tag in {"br","hr","img"}: return
        self.out.append(f"</{tag}>")
    def handle_data(self, data):
        if not self.skip: self.out.append(html.escape(data))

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
    unsub = f"{base_url()}/api/v1/public/email/unsubscribe/{unsubscribe_token(business_id, cb_id, email)}"
    footer = (f'<p style="color:#777777;font-size:12px">You received this email from our team. '
              f'<a href="{unsub}">Unsubscribe</a></p>')
    if track_opens:
        footer += f'<img src="{base_url()}/api/v1/public/email/open/{tracking_token(send.id)}.gif" width="1" height="1" alt="">'
    return out + footer

# ---------- suppression ----------
def is_suppressed(db: Session, business_id: str, email: str) -> Suppression | None:
    return db.query(Suppression).filter_by(business_id=business_id, email=email.lower()).first()

def suppress(db: Session, business_id: str, email: str, reason: str,
             cb: ContactBusiness | None = None, details: str | None = None) -> Suppression:
    email = email.lower()
    row = is_suppressed(db, business_id, email)
    if not row:
        row = Suppression(business_id=business_id, email=email, reason=reason,
                          details=details, contact_business_id=cb.id if cb else None)
        db.add(row)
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
    """Real SMTP send. Tests monkeypatch this. Returns Message-ID."""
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
        if acc and sent_today(db, acc.id, at) < effective_daily_cap(acc, at):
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
             sender) -> bool:
    cb = db.get(ContactBusiness, send.contact_business_id) if send.contact_business_id else None
    variables = contact_variables(db, cb)
    seed = send.dedupe_key
    subj = render_spintax(render_template_text(subject, variables), seed)
    html_body = sanitize_html(render_spintax(
        render_template_text(body_html, variables, escape_html=True), seed))
    text_body = render_spintax(render_template_text(body_text, variables), seed)
    cb_id = cb.id if cb else "-"
    unsub_url = f"{base_url()}/api/v1/public/email/unsubscribe/{unsubscribe_token(send.business_id, cb_id, send.to_email)}"
    html_body = apply_tracking(html_body, send, track_opens, track_clicks,
                               send.business_id, cb_id, send.to_email)
    if not text_body:
        text_body = re.sub(r"<[^>]+>", " ", html_body)
    text_body += f"\n\nUnsubscribe: {unsub_url}"
    msg = build_message(account, send.to_email, subj, html_body, text_body, unsub_url)
    send.subject = subj; send.sending_account_id = account.id
    try:
        send.message_id = sender(account, msg)
        send.status = "sent"; send.sent_at = now(); send.error = None
        if cb: _timeline(db, cb, f"Email sent: {subj}", {"send_id": send.id, "variant": send.variant})
        return True
    except Exception as exc:  # provider failure must not corrupt state
        send.status = "failed"; send.error = str(exc)[:500]
        return False

def _guard_recipient(db, business_id, cb) -> str | None:
    """Return skip status or None if sendable. Checked before EVERY send."""
    if cb is None or not cb.contact.email: return "skipped_status"
    if is_suppressed(db, business_id, cb.contact.email): return "skipped_suppressed"
    if cb.email_status in BAD_EMAIL_STATUSES: return "skipped_status"
    return None

def process_campaign_job(db: Session, job: EmailJob, sender=send_smtp) -> dict:
    payload = json.loads(job.payload or "{}")
    campaign = db.get(EmailCampaign, payload.get("campaign_id", ""))
    if not campaign or campaign.deleted_at: return {"skipped": "campaign_missing"}
    if campaign.status in {"cancelled", "paused"}: return {"skipped": campaign.status}
    account = db.get(SendingAccount, campaign.sending_account_id) if campaign.sending_account_id else None
    sends = db.query(EmailSend).filter_by(campaign_id=campaign.id, status="queued").all()
    sent = skipped = failed = deferred = 0
    for send in sends:
        cb = db.get(ContactBusiness, send.contact_business_id) if send.contact_business_id else None
        skip = _guard_recipient(db, campaign.business_id, cb)
        if skip: send.status = skip; skipped += 1; continue
        if not account or not account.is_active:
            send.status = "failed"; send.error = "No active sending account"; failed += 1; continue
        if sent_today(db, account.id) >= effective_daily_cap(account):
            deferred += 1; continue  # stays queued; job rescheduled below
        subject = campaign.subject_b if (send.variant == "B" and campaign.subject_b) else campaign.subject
        ok = _deliver(db, send, account, subject, campaign.body_html, campaign.body_text,
                      campaign.track_opens, campaign.track_clicks, sender)
        sent += 1 if ok else 0; failed += 0 if ok else 1
    remaining = db.query(EmailSend).filter_by(campaign_id=campaign.id, status="queued").count()
    if remaining and deferred:
        job.status = "pending"; job.run_at = now() + timedelta(hours=1)
        campaign.status = "sending"
    else:
        campaign.status = "sent"; campaign.sent_at = now()
    db.flush()
    return {"sent": sent, "skipped": skipped, "failed": failed, "deferred": deferred}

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
    account = pick_account(db, seq.business_id, json.loads(seq.sending_account_ids or "[]"), at)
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
                      seq.track_opens, seq.track_clicks, sender)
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
    if not account or not account.is_active:
        send.status = "failed"; send.error = "No active sending account"
        return {"failed": send.error}
    if sent_today(db, account.id) >= effective_daily_cap(account):
        job.status = "pending"; job.run_at = now() + timedelta(hours=1)
        return {"deferred": "account_daily_cap"}
    template = db.get(EmailTemplate, payload["template_id"]) if payload.get("template_id") else None
    if template and template.business_id != job.business_id:
        template = None
    subject = payload.get("subject") or (template.subject if template else send.subject)
    body_html = payload.get("body_html") or (template.body_html if template else "")
    body_text = payload.get("body_text") or (template.body_text if template else "")
    ok = _deliver(db, send, account, subject, body_html, body_text, True, True, sender)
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
            job.run_at = now() + timedelta(minutes=5 * job.attempts)
            results.append({"job_id": job.id, "type": job.job_type, "error": str(exc)[:200]})
        db.commit()
    return results

def queue_stats(db: Session, business_id: str) -> dict:
    rows = db.query(EmailJob).filter_by(business_id=business_id).all()
    out = {"pending": 0, "running": 0, "done": 0, "failed": 0}
    for r in rows: out[r.status] = out.get(r.status, 0) + 1
    return out
