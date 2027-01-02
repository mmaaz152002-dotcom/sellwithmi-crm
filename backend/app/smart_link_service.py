"""Smart Links: FluentCRM-style reusable per-business links.

A SmartLink is served publicly at /s/<slug> and redirects to its stored
destination_url (never a query param, so no open redirect). Per-contact
signed URLs are minted at email send time from {{smart_link:<slug>}} /
href="smartlink:<slug>" placeholders; the HMAC token carries
contact/business/link/source so a human click can run the link's actions
for that contact. Invalid/tampered tokens and bot/scanner hits still
redirect (when the slug resolves unambiguously) but run no actions and
get no attribution.

Dedupe: create_deal/create_task/webhook/notify_owner run once per
contact per link (config-hash keyed, recorded in the click action log,
plus natural guards: deal/task source tag, notification dedupe key).
start/stop automation+sequence and move_deal_stage are deduped for the
same contact+link+source inside a short window. Tag/list/lifecycle/
custom-field are naturally idempotent and always apply.
"""
import base64, hashlib, hmac, json, re, uuid, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from .campaign_service import LIFECYCLES, parse_user_agent
from .config import get_settings
from .models import (Automation, AutomationEnrollment, AutomationRun,
                     Contact, ContactBusiness, ContactList, ContactListMember,
                     ContactTag, CustomField, CustomFieldValue, Deal,
                     DealStageHistory, EmailEvent, EmailSend, EmailSequence,
                     EmailJob, Membership, Pipeline, PipelineStage,
                     SequenceEnrollment, SmartLink, SmartLinkClick, Tag, Task,
                     TimelineEvent, now)

ACTION_TYPES = {
    "add_tag", "remove_tag", "add_list", "remove_list",
    "start_automation", "stop_automation", "start_sequence",
    "stop_sequence", "move_deal_stage", "create_deal",
    "set_custom_field", "set_lifecycle", "notify_owner", "create_task",
    "webhook",
}
ONCE_ACTIONS = {"create_deal", "create_task", "webhook", "notify_owner"}
WINDOW_ACTIONS = {"start_automation", "stop_automation", "start_sequence",
                  "stop_sequence", "move_deal_stage"}
DEDUPE_WINDOW = timedelta(minutes=10)
MAX_ACTIONS = 20
SOURCE_TYPES = {"campaign", "sequence", "automation", "template",
                "manual", "email", "other"}

RESERVED_SLUGS = {
    "api", "s", "admin", "login", "logout", "health", "docs", "redoc",
    "mcp", "public", "unsubscribe", "track", "click", "open", "assets",
    "static", "app", "www", "mail", "webhook", "webhooks", "auth",
    "businesses", "contacts", "email", "smart-links", "smart_links",
    "favicon.ico", "robots.txt",
}
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

# Allowed config keys per action type; anything else is a 422 at save time
# so frontend/MCP typos fail loudly instead of silently no-oping on click.
_CONFIG_KEYS = {
    "add_tag": {"tag_id", "tag_name"},
    "remove_tag": {"tag_id", "tag_name"},
    "add_list": {"list_id", "list_name"},
    "remove_list": {"list_id", "list_name"},
    "start_automation": {"automation_id", "automation_name"},
    "stop_automation": {"automation_id", "automation_name"},
    "start_sequence": {"sequence_id", "sequence_name"},
    "stop_sequence": {"sequence_id", "sequence_name"},
    "move_deal_stage": {"stage_id", "stage_name", "pipeline_id",
                        "pipeline_name", "title", "owner_user_id",
                        "create_if_missing"},
    "create_deal": {"pipeline_id", "pipeline_name", "stage_id", "stage_name",
                    "title", "owner_user_id"},
    "set_custom_field": {"custom_field_id", "key", "value"},
    "set_lifecycle": {"lifecycle_stage", "value"},
    "notify_owner": {"title", "body", "user_id"},
    "create_task": {"title", "description", "due_in_days", "priority",
                    "assignee_user_id", "user_id"},
    "webhook": {"url", "secret"},
}


class SmartLinkError(ValueError):
    """Validation error surfaced as 422 by the router."""


# ------------------------------------------------------------------ basics
def validate_slug(raw: str) -> str:
    slug = (raw or "").strip().lower()
    if not (3 <= len(slug) <= 80) or not _SLUG_RE.match(slug):
        raise SmartLinkError(
            "Slug must be 3-80 chars: lowercase letters, numbers and "
            "single hyphens (e.g. book-a-demo)")
    if slug in RESERVED_SLUGS:
        raise SmartLinkError(f"Slug '{slug}' is reserved")
    return slug


def validate_destination_url(raw: str) -> str:
    url = (raw or "").strip()
    if not url or len(url) > 2000 or re.search(r"[\s\x00-\x1f\x7f]", url):
        raise SmartLinkError("Destination URL is invalid")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SmartLinkError("Destination URL must be http(s) with a host")
    if parsed.username or parsed.password:
        raise SmartLinkError("Destination URL must not contain credentials")
    return url


def base_url() -> str:
    return get_settings().public_base_url.rstrip("/")


def public_url(link: SmartLink) -> str:
    return f"{base_url()}/s/{link.slug}"


def placeholder(link: SmartLink) -> str:
    return "{{smart_link:" + link.slug + "}}"


def parse_actions(link: SmartLink) -> list[dict]:
    try:
        actions = json.loads(link.actions or "[]")
    except Exception:
        return []
    return actions if isinstance(actions, list) else []


# ------------------------------------------------------- action validation
def _ref(db, model, business_id, row_id, label):
    row = db.query(model).filter_by(id=row_id, business_id=business_id).first() \
        if row_id else None
    if row_id and not row:
        raise SmartLinkError(f"{label} not found in this business")
    return row


def _ref_by_name(db, model, business_id, name, label):
    row = db.query(model).filter_by(business_id=business_id, name=name).first() \
        if name else None
    if name and not row:
        raise SmartLinkError(f"{label} '{name}' not found in this business")
    return row


def _member(db, business_id, user_id, label="User"):
    if user_id and not db.query(Membership).filter_by(
            business_id=business_id, user_id=user_id).first():
        raise SmartLinkError(f"{label} is not a member of this business")


def normalize_actions(db: Session, business_id: str, raw) -> list[dict]:
    """Validate + normalize to [{type, config}] with business-scoped refs.

    Accepts flat actions ({"type": "add_tag", "tag_id": ...}) as well as
    nested config. add_tag/add_list may name a not-yet-existing tag/list
    (created on first click, FluentCRM-style); every other named/id
    reference must already exist in this business."""
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_ACTIONS:
        raise SmartLinkError(f"Actions must be a list of at most {MAX_ACTIONS}")
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise SmartLinkError(f"Action {i + 1} must be an object")
        kind = item.get("type")
        if kind not in ACTION_TYPES:
            raise SmartLinkError(f"Unknown action type: {kind!r}")
        cfg = dict(item.get("config") or {})
        for key, value in item.items():
            if key not in ("type", "config"):
                cfg.setdefault(key, value)
        unknown = set(cfg) - _CONFIG_KEYS[kind]
        if unknown:
            raise SmartLinkError(
                f"Action {kind}: unknown config keys {sorted(unknown)}")
        _validate_action_config(db, business_id, kind, cfg)
        out.append({"type": kind, "config": cfg})
    return out


def _validate_action_config(db, business_id, kind, cfg):
    def need(*keys):
        if not any(cfg.get(k) not in (None, "") for k in keys):
            raise SmartLinkError(
                f"Action {kind} requires one of: {', '.join(keys)}")

    if kind in ("add_tag", "remove_tag"):
        need("tag_id", "tag_name")
        _ref(db, Tag, business_id, cfg.get("tag_id"), "Tag")
        if kind == "remove_tag":
            _ref_by_name(db, Tag, business_id, cfg.get("tag_name"), "Tag")
    elif kind in ("add_list", "remove_list"):
        need("list_id", "list_name")
        _ref(db, ContactList, business_id, cfg.get("list_id"), "List")
        if kind == "remove_list":
            _ref_by_name(db, ContactList, business_id,
                         cfg.get("list_name"), "List")
    elif kind in ("start_automation", "stop_automation"):
        need("automation_id", "automation_name")
        auto = _ref(db, Automation, business_id, cfg.get("automation_id"),
                    "Automation") or _ref_by_name(
            db, Automation, business_id, cfg.get("automation_name"),
            "Automation")
        if auto and auto.deleted_at:
            raise SmartLinkError("Automation not found in this business")
    elif kind in ("start_sequence", "stop_sequence"):
        if kind == "start_sequence":
            need("sequence_id", "sequence_name")
        seq = _ref(db, EmailSequence, business_id, cfg.get("sequence_id"),
                   "Sequence") or _ref_by_name(
            db, EmailSequence, business_id, cfg.get("sequence_name"),
            "Sequence")
        if seq and seq.deleted_at:
            raise SmartLinkError("Sequence not found in this business")
    elif kind in ("move_deal_stage", "create_deal"):
        if kind == "move_deal_stage":
            need("stage_id", "stage_name")
        pipeline = _ref(db, Pipeline, business_id, cfg.get("pipeline_id"),
                        "Pipeline") or _ref_by_name(
            db, Pipeline, business_id, cfg.get("pipeline_name"), "Pipeline")
        if pipeline and pipeline.deleted_at:
            raise SmartLinkError("Pipeline not found in this business")
        stage = _ref(db, PipelineStage, business_id, cfg.get("stage_id"),
                     "Stage")
        if stage and stage.is_lost:
            raise SmartLinkError(
                "Smart link actions cannot use a Lost stage "
                "(exit reason required)")
        if stage and pipeline and stage.pipeline_id != pipeline.id:
            raise SmartLinkError("Stage does not belong to the pipeline")
        if cfg.get("stage_name") and pipeline:
            found = db.query(PipelineStage).filter_by(
                business_id=business_id, pipeline_id=pipeline.id,
                name=cfg["stage_name"]).first()
            if not found:
                raise SmartLinkError(
                    f"Stage '{cfg['stage_name']}' not found in pipeline")
        elif cfg.get("stage_name") and kind == "create_deal" and not pipeline:
            raise SmartLinkError(
                "create_deal stage_name requires a pipeline")
        _member(db, business_id, cfg.get("owner_user_id"), "Deal owner")
    elif kind == "set_custom_field":
        need("custom_field_id", "key")
        if "value" not in cfg:
            raise SmartLinkError("Action set_custom_field requires value")
        _ref(db, CustomField, business_id, cfg.get("custom_field_id"),
             "Custom field")
        if cfg.get("key") and not db.query(CustomField).filter_by(
                business_id=business_id, key=cfg["key"]).first():
            raise SmartLinkError(
                f"Custom field '{cfg['key']}' not found in this business")
    elif kind == "set_lifecycle":
        value = cfg.get("lifecycle_stage") or cfg.get("value")
        if value not in LIFECYCLES:
            raise SmartLinkError(
                f"lifecycle_stage must be one of {sorted(LIFECYCLES)}")
        cfg["lifecycle_stage"] = value
        cfg.pop("value", None)
    elif kind == "notify_owner":
        _member(db, business_id, cfg.get("user_id"), "Notify target")
    elif kind == "create_task":
        if cfg.get("priority") and cfg["priority"] not in (
                "low", "normal", "high", "urgent"):
            raise SmartLinkError("Task priority is invalid")
        if cfg.get("due_in_days") is not None:
            try:
                days = float(cfg["due_in_days"])
            except (TypeError, ValueError):
                raise SmartLinkError("due_in_days must be a number")
            if not (0 <= days <= 365):
                raise SmartLinkError("due_in_days must be 0-365")
        _member(db, business_id,
                cfg.get("assignee_user_id") or cfg.get("user_id"),
                "Task assignee")
    elif kind == "webhook":
        need("url")
        validate_destination_url(str(cfg["url"]))
        if cfg.get("secret") is not None and len(str(cfg["secret"])) > 200:
            raise SmartLinkError("Webhook secret is too long")


# ------------------------------------------------------------------- token
def make_token(*, link: SmartLink, cb: ContactBusiness,
               source_type: str | None = None, source_id: str | None = None,
               email_send_id: str | None = None,
               expires_days: float | None = None) -> str:
    payload = {"v": 1, "cb": cb.id, "c": cb.contact_id, "b": link.business_id,
               "l": link.id, "st": source_type, "si": source_id,
               "send": email_send_id}
    if expires_days is not None:
        payload["exp"] = int((now() + timedelta(days=expires_days)).timestamp())
    raw = "smartlink:v1:" + json.dumps(payload, separators=(",", ":"),
                                       sort_keys=True)
    sig = hmac.new(get_settings().secret_key.encode(), raw.encode(),
                   hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=") + "." + sig


def parse_token(token: str | None) -> dict | None:
    if not token or len(token) > 2000:
        return None
    try:
        payload_b64, sig = token.rsplit(".", 1)
        raw = base64.urlsafe_b64decode(
            payload_b64 + "=" * (-len(payload_b64) % 4)).decode()
    except Exception:
        return None
    expected = hmac.new(get_settings().secret_key.encode(), raw.encode(),
                        hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return None
    if not raw.startswith("smartlink:v1:"):
        return None
    try:
        payload = json.loads(raw[len("smartlink:v1:"):])
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("v") != 1:
        return None
    if payload.get("exp") is not None:
        try:
            if int(payload["exp"]) < int(now().timestamp()):
                return None
        except (TypeError, ValueError):
            return None
    return payload


def signed_url(link: SmartLink, cb: ContactBusiness, **kw) -> str:
    return f"{public_url(link)}?t={make_token(link=link, cb=cb, **kw)}"


# ------------------------------------------------------------ bot detection
_BOT_UA_PATTERNS = (
    "proofpoint", "mimecast", "barracuda", "safelinks", "urlscan",
    "virustotal", "googleimageproxy", "google-safety", "headless",
    "phantomjs", "selenium", "puppeteer", "playwright", "curl/", "wget/",
    "python-requests", "python-urllib", "go-http-client", "okhttp",
    "facebookexternalhit", "twitterbot", "linkedinbot", "slackbot",
    "discordbot", "telegrambot", "whatsapp", "bingpreview", "applebot",
    "semrush", "ahrefs", "mj12bot", "dotbot", "petalbot", "baiduspider",
    "yandexbot", "scanner", "securityscan", "linkcheck",
    "bot/", "crawler", "spider",
)


def detect_bot(user_agent: str | None, headers: dict | None = None,
               method: str = "GET") -> str | None:
    """Return a bot reason or None for a likely-human click. Deliberately
    conservative: normal browsers/mail clients never match; scanner and
    link-preview agents, prefetch requests and HEAD probes do."""
    if method.upper() == "HEAD":
        return "head_request"
    headers = {str(k).lower(): str(v).lower()
               for k, v in (headers or {}).items()}
    for name in ("purpose", "x-purpose", "sec-purpose", "x-moz"):
        if "prefetch" in headers.get(name, ""):
            return "prefetch"
    for name in headers:
        if any(x in name for x in ("proofpoint", "mimecast", "barracuda")):
            return "scanner_header"
    ua = (user_agent or "").strip().lower()
    if not ua:
        return "empty_user_agent"
    for pattern in _BOT_UA_PATTERNS:
        if pattern in ua:
            return f"user_agent:{pattern}"
    return None


def ip_hash(ip: str | None) -> str | None:
    if not ip:
        return None
    return hmac.new(get_settings().secret_key.encode(),
                    f"smartlink-ip:{ip}".encode(),
                    hashlib.sha256).hexdigest()


# ------------------------------------------------------------ send-time use
_PLACEHOLDER_RE = re.compile(r"\{\{\s*smart_link:([a-z0-9][a-z0-9\-]*)\s*\}\}")
_HREF_SCHEME_RE = re.compile(
    r"""(href\s*=\s*["'])smartlink:([a-z0-9][a-z0-9\-]*)(["'])""", re.I)


def protect_smart_link_hrefs(body_html: str) -> str:
    """href="smartlink:<slug>" -> href="{{smart_link:<slug>}}" BEFORE the
    email sanitizer runs (it strips unknown schemes but allows {{...}}
    hrefs), so the placeholder survives rendering until send-time
    substitution replaces it with the per-contact signed URL."""
    return _HREF_SCHEME_RE.sub(r"\1{{smart_link:\2}}\3", body_html or "")


def substitute_smart_links(db: Session, body_html: str, body_text: str, *,
                           business_id: str,
                           cb: ContactBusiness | None,
                           source_type: str | None = None,
                           source_id: str | None = None,
                           email_send_id: str | None = None
                           ) -> tuple[str, str]:
    """Replace smart-link placeholders with per-recipient signed URLs.

    Unknown/inactive/deleted slugs (or no contact to attribute to) become
    "#" in HTML and are removed from text, so a typo never ships a raw
    placeholder or a dead smartlink: scheme to a recipient."""
    slugs = set(_PLACEHOLDER_RE.findall(body_html or "")) \
        | set(_PLACEHOLDER_RE.findall(body_text or "")) \
        | {m.group(2).lower()
           for m in _HREF_SCHEME_RE.finditer(body_html or "")}
    if not slugs:
        return body_html, body_text
    links = {}
    if cb is not None and cb.business_id == business_id:
        for link in db.query(SmartLink).filter(
                SmartLink.business_id == business_id,
                SmartLink.slug.in_(slugs), SmartLink.is_active.is_(True),
                SmartLink.deleted_at.is_(None)).all():
            links[link.slug] = link

    def url_for(slug: str, missing: str) -> str:
        link = links.get(slug)
        if not link:
            return missing
        return signed_url(link, cb, source_type=source_type,
                          source_id=source_id, email_send_id=email_send_id)

    html_out = _HREF_SCHEME_RE.sub(
        lambda m: f"{m.group(1)}{url_for(m.group(2).lower(), '#')}{m.group(3)}",
        body_html or "")
    html_out = _PLACEHOLDER_RE.sub(
        lambda m: url_for(m.group(1), "#"), html_out)
    text_out = _PLACEHOLDER_RE.sub(
        lambda m: url_for(m.group(1), ""), body_text or "")
    return html_out, text_out


# --------------------------------------------------------- action execution
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # never follow: a redirect could bounce to internal IPs


def default_webhook_sender(url, payload, headers):
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", **headers})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=5) as response:
            return {"status": response.status}
    except urllib.error.HTTPError as exc:  # 3xx/4xx/5xx still delivered
        return {"status": exc.code}


# Injectable for tests (same pattern as automation_service.WEBHOOK_SENDER).
WEBHOOK_SENDER = default_webhook_sender


def _emit(db, business_id, event_type, context, event_key):
    from .automation_service import emit_event
    emit_event(db, business_id, event_type, context, event_key=event_key)


def _action_dedupe_key(link, cb, index, kind, cfg) -> str:
    digest = hashlib.sha256(json.dumps(
        cfg, sort_keys=True, default=str).encode()).hexdigest()[:12]
    return f"smartlink:{link.id}:{cb.id}:{index}:{kind}:{digest}"


def _prior_executed_keys(db, link, cb, *, source_type=None, source_id=None,
                         since=None, exclude_click_id=None) -> set[str]:
    q = db.query(SmartLinkClick).filter(
        SmartLinkClick.smart_link_id == link.id,
        SmartLinkClick.contact_business_id == cb.id,
        SmartLinkClick.is_bot.is_(False),
        SmartLinkClick.token_valid.is_(True))
    if since is not None:
        q = q.filter(SmartLinkClick.clicked_at >= since,
                     SmartLinkClick.source_type == source_type,
                     SmartLinkClick.source_id == source_id)
    if exclude_click_id:
        q = q.filter(SmartLinkClick.id != exclude_click_id)
    keys = set()
    for click in q.all():
        try:
            entries = json.loads(click.actions_executed or "[]")
        except Exception:
            continue
        for entry in entries:
            if entry.get("status") == "executed" and entry.get("dedupe_key"):
                keys.add(entry["dedupe_key"])
    return keys


def _find_pipeline_stage(db, business_id, cfg):
    pipeline = None
    if cfg.get("pipeline_id"):
        pipeline = db.query(Pipeline).filter_by(
            id=cfg["pipeline_id"], business_id=business_id).first()
    elif cfg.get("pipeline_name"):
        pipeline = db.query(Pipeline).filter_by(
            business_id=business_id, name=cfg["pipeline_name"]).first()
    stage = None
    if cfg.get("stage_id"):
        stage = db.query(PipelineStage).filter_by(
            id=cfg["stage_id"], business_id=business_id).first()
        if stage and not pipeline:
            pipeline = db.query(Pipeline).filter_by(
                id=stage.pipeline_id, business_id=business_id).first()
    elif cfg.get("stage_name") and pipeline:
        stage = db.query(PipelineStage).filter_by(
            business_id=business_id, pipeline_id=pipeline.id,
            name=cfg["stage_name"]).first()
    return pipeline, stage


def _create_deal(db, link, cb, cfg, *, title_default):
    pipeline, stage = _find_pipeline_stage(db, link.business_id, cfg)
    if not pipeline:
        pipeline = (db.query(Pipeline).filter_by(
            business_id=link.business_id, status="active")
            .filter(Pipeline.deleted_at.is_(None))
            .order_by(Pipeline.is_default.desc(), Pipeline.sort_order)
            .first())
    if not pipeline or not pipeline.stages:
        raise ValueError("No pipeline with stages in this business")
    if stage and stage.pipeline_id != pipeline.id:
        raise ValueError("Stage does not belong to the pipeline")
    stage = stage or pipeline.stages[0]
    contact = cb.contact
    title = str(cfg.get("title") or title_default).strip()[:300]
    deal = Deal(business_id=link.business_id, pipeline_id=pipeline.id,
                stage_id=stage.id, contact_business_id=cb.id,
                company_id=cb.company_id,
                owner_user_id=cfg.get("owner_user_id") or cb.owner_user_id
                or link.created_by_user_id,
                title=title, source=f"smart_link:{link.id}"[:120],
                probability=100 if stage.is_won else stage.probability,
                status="won" if stage.is_won else "open",
                won_at=now() if stage.is_won else None,
                stage_entered_at=now())
    db.add(deal)
    db.flush()
    db.add(DealStageHistory(
        business_id=link.business_id, deal_id=deal.id,
        pipeline_id=pipeline.id, to_stage_id=stage.id,
        to_stage_name=stage.name, actor_user_id=link.created_by_user_id,
        note=f"Smart link: {link.name}"))
    db.flush()
    _emit(db, link.business_id, "deal_created",
          {"contact_business_id": cb.id, "deal_id": deal.id,
           "pipeline_id": pipeline.id, "stage_id": stage.id},
          f"smartlink-deal:{deal.id}")
    return deal, stage


def _execute_one(db, link, cb, kind, cfg, dedupe_key,
                 source_type=None, source_id=None):
    """Run one action; returns a JSON-able detail dict. Raises on error."""
    from .automation_service import _list, _move_deal, _tag
    business_id = link.business_id
    actor_id = link.created_by_user_id

    if kind in ("add_tag", "remove_tag"):
        tag = _tag(db, business_id, cfg, create=(kind == "add_tag"))
        existing = db.query(ContactTag).filter_by(
            contact_business_id=cb.id, tag_id=tag.id).first()
        if kind == "add_tag" and not existing:
            db.add(ContactTag(business_id=business_id,
                              contact_business_id=cb.id, tag_id=tag.id))
            db.flush()
            _emit(db, business_id, "tag_added",
                  {"contact_business_id": cb.id, "tag_id": tag.id,
                   "tag_name": tag.name},
                  f"smartlink-tag:{link.id}:{cb.id}:{tag.id}:"
                  f"{uuid.uuid4().hex}")
        if kind == "remove_tag" and existing:
            db.delete(existing)
            db.flush()
        return {"tag": tag.name, "changed": bool(existing) != (kind == "add_tag")}
    if kind in ("add_list", "remove_list"):
        row = _list(db, business_id, cfg, create=(kind == "add_list"))
        existing = db.query(ContactListMember).filter_by(
            contact_business_id=cb.id, list_id=row.id).first()
        if kind == "add_list" and not existing:
            db.add(ContactListMember(business_id=business_id,
                                     contact_business_id=cb.id,
                                     list_id=row.id))
            db.flush()
            _emit(db, business_id, "list_added",
                  {"contact_business_id": cb.id, "list_id": row.id},
                  f"smartlink-list:{link.id}:{cb.id}:{row.id}:"
                  f"{uuid.uuid4().hex}")
        if kind == "remove_list" and existing:
            db.delete(existing)
            db.flush()
        return {"list": row.name,
                "changed": bool(existing) != (kind == "add_list")}
    if kind in ("start_automation", "stop_automation"):
        automation = None
        if cfg.get("automation_id"):
            automation = db.query(Automation).filter_by(
                id=cfg["automation_id"], business_id=business_id).first()
        elif cfg.get("automation_name"):
            automation = db.query(Automation).filter_by(
                business_id=business_id, name=cfg["automation_name"]).first()
        if not automation or automation.deleted_at:
            raise ValueError("Automation not found in this business")
        if kind == "stop_automation":
            rows = db.query(AutomationEnrollment).filter(
                AutomationEnrollment.business_id == business_id,
                AutomationEnrollment.automation_id == automation.id,
                AutomationEnrollment.contact_business_id == cb.id,
                AutomationEnrollment.status.in_(("active", "waiting"))).all()
            for row in rows:
                row.status = "stopped"
                row.due_at = None
            if rows:
                db.query(AutomationRun).filter(
                    AutomationRun.enrollment_id.in_([r.id for r in rows]),
                    AutomationRun.status.in_(("running", "waiting"))).update(
                    {"status": "stopped", "finished_at": now()},
                    synchronize_session=False)
            db.flush()
            return {"automation": automation.name, "stopped": len(rows)}
        if automation.status != "active":
            raise ValueError("Automation is not active")
        from .automation_service import enroll
        run = enroll(db, automation,
                     {"contact_business_id": cb.id,
                      "smart_link_id": link.id, "smart_link_slug": link.slug},
                     event_key=f"{dedupe_key}:{source_type or '-'}:{source_id or '-'}",
                     actor_id=actor_id, force=True)
        return {"automation": automation.name, "run_id": run.id,
                "run_status": run.status}
    if kind in ("start_sequence", "stop_sequence"):
        seq = None
        if cfg.get("sequence_id"):
            seq = db.query(EmailSequence).filter_by(
                id=cfg["sequence_id"], business_id=business_id).first()
        elif cfg.get("sequence_name"):
            seq = db.query(EmailSequence).filter_by(
                business_id=business_id, name=cfg["sequence_name"]).first()
        if kind == "stop_sequence" and not seq \
                and not (cfg.get("sequence_id") or cfg.get("sequence_name")):
            rows = db.query(SequenceEnrollment).filter_by(
                business_id=business_id, contact_business_id=cb.id,
                status="active").all()
            for row in rows:
                row.status = "stopped"
                row.stopped_reason = "smart_link"
                row.next_send_at = None
            db.flush()
            return {"stopped": len(rows)}
        if not seq or seq.deleted_at:
            raise ValueError("Sequence not found in this business")
        enrollment = db.query(SequenceEnrollment).filter_by(
            sequence_id=seq.id, contact_business_id=cb.id).first()
        if kind == "stop_sequence":
            stopped = bool(enrollment and enrollment.status == "active")
            if stopped:
                enrollment.status = "stopped"
                enrollment.stopped_reason = "smart_link"
                enrollment.next_send_at = None
                db.flush()
            return {"sequence": seq.name, "stopped": stopped}
        if seq.status != "active":
            raise ValueError("Sequence is not active")
        if enrollment and enrollment.status == "active":
            return {"sequence": seq.name, "enrollment_id": enrollment.id,
                    "unchanged": True}
        if not enrollment:
            enrollment = SequenceEnrollment(
                business_id=business_id, sequence_id=seq.id,
                contact_business_id=cb.id, status="active",
                current_step_order=0, next_send_at=now())
            db.add(enrollment)
        else:
            enrollment.status = "active"
            enrollment.current_step_order = 0
            enrollment.next_send_at = now()
            enrollment.stopped_reason = None
        db.flush()
        job_dedupe = (f"smartlink-seq:{enrollment.id}:"
                          f"{source_type or '-'}:{source_id or '-'}:"
                          f"{int(now().timestamp())}")
        if not db.query(EmailJob).filter_by(dedupe_key=job_dedupe).first():
            db.add(EmailJob(business_id=business_id, job_type="sequence_step",
                            payload=json.dumps(
                                {"enrollment_id": enrollment.id}),
                            dedupe_key=job_dedupe, status="pending",
                            run_at=now()))
            db.flush()
        return {"sequence": seq.name, "enrollment_id": enrollment.id}
    if kind == "move_deal_stage":
        pipeline, stage = _find_pipeline_stage(db, business_id, cfg)
        if not stage:
            raise ValueError("Target stage not found in this business")
        deal = (db.query(Deal).filter(
            Deal.business_id == business_id,
            Deal.contact_business_id == cb.id, Deal.status == "open",
            Deal.deleted_at.is_(None),
            Deal.pipeline_id == stage.pipeline_id)
            .order_by(Deal.created_at.desc()).first())
        if not deal:
            if cfg.get("create_if_missing") is False:
                return {"skipped": "no_open_deal"}
            deal, stage = _create_deal(
                db, link, cb, {**cfg, "pipeline_id": stage.pipeline_id,
                               "stage_id": stage.id},
                title_default=f"Deal for "
                              f"{cb.contact.first_name if cb.contact else 'contact'}")
            return {"deal_id": deal.id, "stage": stage.name, "created": True}
        return _move_deal(db, business_id, deal,
                          {"stage_id": stage.id}, actor_id, 0)
    if kind == "create_deal":
        # Natural once-guard (concurrent clicks): a deal this link already
        # created for the contact, in any status, blocks a second one.
        existing = db.query(Deal).filter(
            Deal.business_id == business_id,
            Deal.contact_business_id == cb.id,
            Deal.source == f"smart_link:{link.id}",
            Deal.deleted_at.is_(None)).first()
        if existing:
            return {"deal_id": existing.id, "unchanged": True}
        deal, stage = _create_deal(
            db, link, cb, cfg,
            title_default=f"Deal for "
                          f"{cb.contact.first_name if cb.contact else 'contact'}")
        return {"deal_id": deal.id, "stage": stage.name, "created": True}
    if kind == "set_custom_field":
        cf = None
        if cfg.get("custom_field_id"):
            cf = db.query(CustomField).filter_by(
                id=cfg["custom_field_id"], business_id=business_id).first()
        elif cfg.get("key"):
            cf = db.query(CustomField).filter_by(
                business_id=business_id, key=cfg["key"]).first()
        if not cf:
            raise ValueError("Custom field not found in this business")
        row = db.query(CustomFieldValue).filter_by(
            contact_business_id=cb.id, custom_field_id=cf.id).first()
        if row:
            row.value = json.dumps(cfg.get("value"))
        else:
            db.add(CustomFieldValue(business_id=business_id,
                                    contact_business_id=cb.id,
                                    custom_field_id=cf.id,
                                    value=json.dumps(cfg.get("value"))))
        db.flush()
        return {"key": cf.key, "value": cfg.get("value")}
    if kind == "set_lifecycle":
        value = cfg.get("lifecycle_stage") or cfg.get("value")
        if value not in LIFECYCLES:
            raise ValueError("Invalid lifecycle_stage")
        old = cb.lifecycle_stage
        cb.lifecycle_stage = value
        db.flush()
        if old != value:
            _emit(db, business_id, "lifecycle_changed",
                  {"contact_business_id": cb.id, "lifecycle_stage": value},
                  f"smartlink-lifecycle:{cb.id}:{old}->{value}:"
                  f"{uuid.uuid4().hex}")
        return {"lifecycle_stage": value, "changed": old != value}
    if kind == "notify_owner":
        from .notification_service import create_notification
        target = cfg.get("user_id") or cb.owner_user_id \
            or link.created_by_user_id
        if not target:
            raise ValueError("No contact owner to notify")
        contact = cb.contact
        name = f"{contact.first_name} {contact.last_name}".strip() \
            if contact else "A contact"
        note = create_notification(
            db, business_id=business_id, user_id=target,
            notification_type="smart_link_click",
            title=str(cfg.get("title")
                      or f"{name} clicked '{link.name}'")[:300],
            body=(str(cfg["body"])[:500] if cfg.get("body") else
                  f"Smart link /s/{link.slug} -> {link.destination_url}"[:500]),
            entity_type="contact", entity_id=cb.id, link_url="/contacts",
            dedupe_key=dedupe_key)
        return {"notified_user_id": target, "created": note is not None}
    if kind == "create_task":
        existing = db.query(Task).filter(
            Task.business_id == business_id,
            Task.contact_business_id == cb.id,
            Task.source == f"smart_link:{link.id}",
            Task.deleted_at.is_(None)).first()
        if existing:
            return {"task_id": existing.id, "unchanged": True}
        from .project_service import create_task_record
        target = cfg.get("assignee_user_id") or cfg.get("user_id") \
            or cb.owner_user_id or link.created_by_user_id
        if target and not db.query(Membership).filter_by(
                business_id=business_id, user_id=target).first():
            target = None
        due = now() + timedelta(days=float(cfg.get("due_in_days", 1)))
        task = create_task_record(
            db, business_id,
            title=str(cfg.get("title") or f"Follow up: {link.name}"),
            actor_id=actor_id, contact_business_id=cb.id,
            company_id=cb.company_id,
            description=cfg.get("description"), due_at=due,
            priority=str(cfg.get("priority") or "normal"),
            assignee_ids=[target] if target else [],
            source=f"smart_link:{link.id}"[:60])
        return {"task_id": task.id, "due_at": due.isoformat()}
    if kind == "webhook":
        from .automation_service import _ssrf_check
        url = validate_destination_url(str(cfg.get("url") or ""))
        _ssrf_check(url)
        contact = cb.contact
        payload = {
            "event": "smart_link.clicked", "business_id": business_id,
            "smart_link_id": link.id, "smart_link_slug": link.slug,
            "smart_link_name": link.name,
            "destination_url": link.destination_url,
            "contact_business_id": cb.id, "contact_id": cb.contact_id,
            "contact_email": contact.email if contact else None,
            "contact_name": (f"{contact.first_name} {contact.last_name}"
                             .strip() if contact else None),
            "clicked_at": now().isoformat(),
        }
        secret = str(cfg.get("secret") or get_settings().secret_key)
        body = json.dumps(payload, sort_keys=True).encode()
        headers = {"X-CRM-Event": "smart_link.clicked",
                   "X-CRM-Signature": "sha256=" + hmac.new(
                       secret.encode(), body, hashlib.sha256).hexdigest()}
        result = WEBHOOK_SENDER(url, payload, headers)
        return {"url_host": urlparse(url).hostname, "result": result}
    raise ValueError(f"Unsupported action: {kind}")


def execute_actions(db: Session, link: SmartLink, cb: ContactBusiness, *,
                    source_type=None, source_id=None,
                    exclude_click_id=None) -> tuple[list[dict], bool]:
    """Run the link's actions for one human click. Per-action errors are
    captured in the log, never raised: the redirect must still happen.
    Returns (action_log, any_deduped). Caller commits."""
    actions = parse_actions(link)
    once_done = _prior_executed_keys(db, link, cb,
                                     exclude_click_id=exclude_click_id)
    window_done = _prior_executed_keys(
        db, link, cb, source_type=source_type, source_id=source_id,
        since=now() - DEDUPE_WINDOW, exclude_click_id=exclude_click_id)
    log, deduped = [], False
    for index, action in enumerate(actions):
        kind = action.get("type")
        cfg = action.get("config") or {}
        key = _action_dedupe_key(link, cb, index, kind, cfg)
        entry = {"type": kind, "dedupe_key": key}
        if (kind in ONCE_ACTIONS and key in once_done) or \
                (kind in WINDOW_ACTIONS and key in window_done):
            entry["status"] = "deduped"
            deduped = True
            log.append(entry)
            continue
        try:
            # Savepoint per action: one failing action (bad ref, webhook
            # down) must not roll back the actions that already ran.
            with db.begin_nested():
                detail = _execute_one(db, link, cb, kind, cfg, key,
                                      source_type=source_type,
                                      source_id=source_id)
            entry["status"] = "executed"
            entry["detail"] = detail
        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)[:500]
        log.append(entry)
    return log, deduped


def record_click(db: Session, link: SmartLink, *,
                 cb: ContactBusiness | None, token_valid: bool,
                 source_type=None, source_id=None, email_send_id=None,
                 user_agent=None, headers=None, ip=None,
                 method="GET") -> SmartLinkClick:
    """Record one public click and, for a valid-token human click, run
    actions + timeline + email-click attribution. Caller commits."""
    bot_reason = detect_bot(user_agent, headers, method)
    is_bot = bot_reason is not None
    device, client = parse_user_agent(user_agent)
    attributed = bool(token_valid and cb is not None
                      and cb.business_id == link.business_id
                      and not cb.deleted_at)
    click = SmartLinkClick(
        business_id=link.business_id, smart_link_id=link.id,
        contact_business_id=cb.id if attributed else None,
        contact_id=cb.contact_id if attributed else None,
        source_type=source_type if attributed else None,
        source_id=source_id if attributed else None,
        email_send_id=email_send_id if attributed else None,
        clicked_at=now(), ip_hash=ip_hash(ip),
        user_agent=(user_agent or "")[:500] or None, device=device,
        client=client, is_bot=is_bot, bot_reason=bot_reason,
        token_valid=bool(token_valid),
        dedupe_key=(f"smartlink:{link.id}:{cb.id}:"
                    f"{source_type or '-'}:{source_id or '-'}"
                    if attributed else None),
        actions_executed="[]")
    db.add(click)
    db.flush()
    if attributed and not is_bot:
        log, deduped = execute_actions(
            db, link, cb, source_type=source_type, source_id=source_id,
            exclude_click_id=click.id)
        click.actions_executed = json.dumps(log, default=str)
        click.deduped = deduped
        contact = cb.contact
        name = f"{contact.first_name} {contact.last_name}".strip() \
            if contact else ""
        db.add(TimelineEvent(
            business_id=link.business_id, contact_business_id=cb.id,
            event_type="smart_link",
            title=f"Clicked smart link: {link.name}"[:300],
            details=json.dumps({
                "smart_link_id": link.id, "slug": link.slug,
                "destination_url": link.destination_url,
                "source_type": source_type, "source_id": source_id,
                "device": device, "deduped": deduped,
                "actions": [{"type": e["type"], "status": e["status"]}
                            for e in log]})))
        if email_send_id:
            send = db.get(EmailSend, email_send_id)
            if send and send.business_id == link.business_id \
                    and send.contact_business_id == cb.id:
                first_click = not send.clicked_count
                send.clicked_count += 1
                send.first_clicked_at = send.first_clicked_at or now()
                if not send.opened_count:
                    send.opened_count = 1
                    send.first_opened_at = send.first_clicked_at
                db.add(EmailEvent(
                    business_id=link.business_id,
                    campaign_id=send.campaign_id, email_send_id=send.id,
                    contact_business_id=cb.id, event_type="click",
                    url=link.destination_url[:2000],
                    user_agent=(user_agent or "")[:500] or None,
                    device=device, client=client))
                if first_click:
                    _emit(db, link.business_id, "email_clicked",
                          {"contact_business_id": cb.id,
                           "email_send_id": send.id,
                           "campaign_id": send.campaign_id,
                           "sequence_id": send.sequence_id,
                           "smart_link_id": link.id},
                          f"email_clicked:{send.id}")
        db.flush()
    return click


# ------------------------------------------------------------------- stats
def link_stats(db: Session, link: SmartLink,
               recent_limit: int = 50) -> dict:
    base = db.query(SmartLinkClick).filter(
        SmartLinkClick.smart_link_id == link.id,
        SmartLinkClick.business_id == link.business_id)
    total = base.count()
    human = base.filter(SmartLinkClick.is_bot.is_(False),
                        SmartLinkClick.token_valid.is_(True))
    human_count = human.count()
    bot_count = base.filter(SmartLinkClick.is_bot.is_(True)).count()
    unique = human.filter(
        SmartLinkClick.contact_business_id.isnot(None)).with_entities(
        func.count(func.distinct(SmartLinkClick.contact_business_id))
        ).scalar() or 0
    last = base.with_entities(func.max(SmartLinkClick.clicked_at)).scalar()
    by_source = []
    human_expr = func.sum(case(
        ((SmartLinkClick.is_bot.is_(False)
          & SmartLinkClick.token_valid.is_(True)), 1), else_=0))
    for st, si, clicks, humans, uniques in (
            base.with_entities(
                SmartLinkClick.source_type, SmartLinkClick.source_id,
                func.count(SmartLinkClick.id), human_expr,
                func.count(func.distinct(SmartLinkClick.contact_business_id)))
            .group_by(SmartLinkClick.source_type, SmartLinkClick.source_id)
            .order_by(func.count(SmartLinkClick.id).desc()).all()):
        by_source.append({"source_type": st, "source_id": si,
                          "clicks": clicks, "human_clicks": int(humans or 0),
                          "unique_clicks": uniques})
    by_device = [{"device": d, "clicks": c} for d, c in (
        human.with_entities(SmartLinkClick.device,
                            func.count(SmartLinkClick.id))
        .group_by(SmartLinkClick.device)
        .order_by(func.count(SmartLinkClick.id).desc()).all())]
    recent = (base.order_by(SmartLinkClick.clicked_at.desc(),
                            SmartLinkClick.id.desc())
              .limit(max(1, min(recent_limit, 200))).all())
    contacts = {}
    cb_ids = {c.contact_business_id for c in recent
              if c.contact_business_id}
    if cb_ids:
        for cb in db.query(ContactBusiness).filter(
                ContactBusiness.id.in_(cb_ids),
                ContactBusiness.business_id == link.business_id).all():
            contact = cb.contact
            contacts[cb.id] = {
                "contact_name": (f"{contact.first_name} "
                                 f"{contact.last_name}".strip()
                                 if contact else None),
                "contact_email": contact.email if contact else None}
    recent_clicks = []
    for c in recent:
        try:
            actions = json.loads(c.actions_executed or "[]")
        except Exception:
            actions = []
        recent_clicks.append({
            "id": c.id, "contact_business_id": c.contact_business_id,
            "contact_id": c.contact_id,
            **contacts.get(c.contact_business_id,
                           {"contact_name": None, "contact_email": None}),
            "source_type": c.source_type, "source_id": c.source_id,
            "email_send_id": c.email_send_id,
            "clicked_at": c.clicked_at.isoformat() if c.clicked_at else None,
            "device": c.device, "client": c.client, "is_bot": c.is_bot,
            "bot_reason": c.bot_reason, "token_valid": c.token_valid,
            "deduped": c.deduped, "actions_executed": actions})
    return {"smart_link_id": link.id, "total_clicks": total,
            "human_clicks": human_count, "bot_clicks": bot_count,
            "invalid_token_clicks": base.filter(
                SmartLinkClick.token_valid.is_(False),
                SmartLinkClick.is_bot.is_(False)).count(),
            "unique_clicks": unique, "unique_human_clicks": unique,
            "last_clicked_at": last.isoformat() if last else None,
            "by_source": by_source, "by_device": by_device,
            "recent_clicks": recent_clicks}


def stats_summary(db: Session, link_ids: list[str]) -> dict[str, dict]:
    """Batch {link_id: {total,human,unique,last}} for list serialization."""
    if not link_ids:
        return {}
    rows = (db.query(SmartLinkClick.smart_link_id,
                     func.count(SmartLinkClick.id),
                     func.max(SmartLinkClick.clicked_at))
            .filter(SmartLinkClick.smart_link_id.in_(link_ids))
            .group_by(SmartLinkClick.smart_link_id).all())
    human_rows = (db.query(
        SmartLinkClick.smart_link_id, func.count(SmartLinkClick.id),
        func.count(func.distinct(SmartLinkClick.contact_business_id)))
        .filter(SmartLinkClick.smart_link_id.in_(link_ids),
                SmartLinkClick.is_bot.is_(False),
                SmartLinkClick.token_valid.is_(True))
        .group_by(SmartLinkClick.smart_link_id).all())
    out = {lid: {"total_clicks": 0, "human_clicks": 0, "unique_clicks": 0,
                 "last_clicked_at": None} for lid in link_ids}
    for lid, total, last in rows:
        out[lid]["total_clicks"] = total
        out[lid]["last_clicked_at"] = last.isoformat() if last else None
    for lid, humans, uniques in human_rows:
        out[lid]["human_clicks"] = humans
        out[lid]["unique_clicks"] = uniques
    return out
