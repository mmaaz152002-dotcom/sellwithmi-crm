"""Phase 7: email management inside the app (sending).

Accounts/domains/templates/campaigns/cold sequences/suppression/analytics,
plus public tracking/unsubscribe/webhook endpoints. All business-scoped and
permission-checked; suppression checked before every send (email_service).
"""
import hashlib, hmac, json, re, uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, exists, func, not_, or_
from sqlalchemy.orm import Session, joinedload

from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..email_service import (BAD_EMAIL_STATUSES, TEMPLATE_PURPOSES,
                             TEMPLATE_VISIBILITIES, decrypt_secret,
                             effective_daily_cap, encrypt_secret, extract_variables,
                             is_suppressed, normalize_body, now, parse_click_token,
                             parse_footer_links, parse_tracking_token,
                             parse_unsubscribe_token, process_due_jobs,
                             purpose_for_category, queue_stats, render_email,
                             sanitize_html,
                             send_smtp, sent_today, suppress, test_smtp_connection,
                             build_message)
from ..models import (Business, BusinessEmailFooter, CampaignRecipient,
                      Contact, ContactBusiness, ContactListMember, ContactTag,
                      Conversation, EmailCampaign, EmailEvent,
                      EmailJob, EmailSend, EmailSequence, EmailTemplate,
                      Membership, Segment, SendingAccount, SendingDomain,
                      SequenceEnrollment, SequenceStep, Suppression,
                      TimelineEvent, User, UserBusinessSignature)
from ..permissions import has_permission
from ..system_log_service import log_system_event, log_warning
from ..email_connections_service import (campaign_account_error,
                                         can_access_conversation,
                                         ensure_identity_for_account,
                                         inbox_account_error)
from ..email_service import default_identity_account, validate_email_host
from .contacts import segment_condition
from ..automation_service import emit_event
from ..campaign_service import (apply_plan, audience_from_campaign,
                                campaign_progress, compute_schedule,
                                ensure_campaign_job, local_day_bounds,
                                normalize_audience, normalize_plan,
                                pace_cap_today, parse_user_agent,
                                plan_from_campaign,
                                resolve_audience as resolve_campaign_audience,
                                schedule_summary, snapshot_campaign)
from ..email_design import DesignError, compile_design, design_checks, subject_checks, validate_design
from ..email_service import account_cap_for_date
from .email_design import snapshot_design

router = APIRouter(tags=["email"])
B = "/api/v1/businesses/{business_id}/email"

# ---------------- schemas ----------------
class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    provider: str = "smtp"
    host: str = Field(default="localhost", max_length=240)
    port: int = Field(default=1025, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=240)
    password: str | None = Field(default=None, max_length=500)
    use_tls: bool = False
    use_ssl: bool = False
    from_name: str = Field(default="", max_length=160)
    from_email: EmailStr
    reply_to: EmailStr | None = None
    daily_limit: int = Field(default=50, ge=0, le=100000)
    warmup_enabled: bool = False
    warmup_start_cap: int = Field(default=10, ge=0, le=100000)
    warmup_daily_increment: int = Field(default=5, ge=0, le=100000)
    is_active: bool = True

class AccountPatch(BaseModel):
    name: str | None = None; host: str | None = None; port: int | None = None
    username: str | None = None; password: str | None = None
    use_tls: bool | None = None; use_ssl: bool | None = None
    from_name: str | None = None; from_email: EmailStr | None = None
    reply_to: EmailStr | None = None; daily_limit: int | None = None
    warmup_enabled: bool | None = None; warmup_start_cap: int | None = None
    warmup_daily_increment: int | None = None; is_active: bool | None = None

class DomainIn(BaseModel):
    domain: str = Field(min_length=3, max_length=240, pattern=r"^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
    dkim_selector: str = Field(default="default", max_length=80)

class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    subject: str = Field(default="", max_length=500)
    body_html: str = Field(default="", max_length=400000)
    body_text: str = Field(default="", max_length=400000)
    design_json: str | None = Field(default=None, max_length=600000)
    preheader: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=60)
    purpose: Literal["reply", "campaign", "general"] | None = None
    visibility: Literal["private", "shared"] = "shared"

class TemplatePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    subject: str | None = Field(default=None, max_length=500)
    body_html: str | None = Field(default=None, max_length=400000)
    body_text: str | None = Field(default=None, max_length=400000)
    design_json: str | None = Field(default=None, max_length=600000)
    preheader: str | None = Field(default=None, max_length=200)
    category: str | None = Field(default=None, max_length=60)
    purpose: Literal["reply", "campaign", "general"] | None = None
    visibility: Literal["private", "shared"] | None = None

class FooterIn(BaseModel):
    enabled: bool = True
    body_html: str = Field(default="", max_length=400000)
    body_text: str = Field(default="", max_length=400000)
    design_json: str | None = Field(default=None, max_length=600000)
    logo_url: str | None = Field(default=None, max_length=1000)
    address: str | None = Field(default=None, max_length=2000)
    links: Any = []  # [{label,url}] | {label:url} | JSON/text lines
    legal_text: str | None = Field(default=None, max_length=5000)

class SignatureIn(BaseModel):
    enabled: bool = True
    body_html: str = Field(default="", max_length=400000)
    body_text: str = Field(default="", max_length=400000)
    design_json: str | None = Field(default=None, max_length=600000)

class PreviewIn(BaseModel):
    subject: str = Field(default="", max_length=500)
    body_html: str = Field(default="", max_length=400000)
    body_text: str = Field(default="", max_length=400000)
    design_json: str | None = Field(default=None, max_length=600000)
    contact_business_id: str | None = None
    conversation_id: str | None = None
    identity_id: str | None = None
    sending_account_id: str | None = None
    template_id: str | None = None
    purpose: Literal["reply", "campaign", "general"] = "general"
    include_signature: bool = True
    include_footer: bool = True

class TestSendIn(BaseModel):
    sending_account_id: str; to_email: EmailStr
    subject: str = "Test email from Agency CRM"; body_html: str = "<p>This is a test.</p>"
    body_text: str = "This is a test."
    design_json: str | None = Field(default=None, max_length=600000)

class CampaignIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    sending_account_id: str | None = None
    template_id: str | None = None
    subject: str = Field(default="", max_length=500)
    subject_b: str | None = Field(default=None, max_length=500)
    ab_split_percent: int = Field(default=50, ge=0, le=100)
    body_html: str = Field(default="", max_length=400000)
    body_text: str = Field(default="", max_length=400000)
    design_json: str | None = Field(default=None, max_length=600000)
    preheader: str | None = Field(default=None, max_length=200)
    audience_type: str = "all_subscribed"
    audience_id: str | None = None
    exclude_tag_ids: list[str] = []
    exclude_list_ids: list[str] = []
    audience: dict | None = None  # full builder {include, exclude}
    audience_mode: Literal["snapshot", "dynamic"] = "snapshot"
    track_opens: bool = True; track_clicks: bool = True
    scheduled_at: datetime | None = None
    send_mode: Literal["immediate", "scheduled", "paced"] | None = None
    pace_per_day: int | None = Field(default=None, ge=1, le=1000000)
    pace_start_date: str | None = None
    pace_time: str = "09:00"
    pace_timezone: str | None = None
    pace_weekdays_only: bool = False
    pace_spread_hours: float = Field(default=0, ge=0, le=24)
    pace_ramp_amount: int = Field(default=0, ge=0, le=1000000)
    pace_ramp_percent: int = Field(default=0, ge=0, le=1000)
    pace_cap: int | None = Field(default=None, ge=1, le=1000000)

class AudiencePreviewIn(BaseModel):
    audience: dict | None = None
    audience_type: str = "all_subscribed"
    audience_id: str | None = None
    exclude_tag_ids: list[str] = []
    exclude_list_ids: list[str] = []

class PacePreviewIn(BaseModel):
    count: int = Field(ge=0, le=10000000)
    sending_account_id: str | None = None
    send_mode: Literal["immediate", "scheduled", "paced"] = "paced"
    scheduled_at: datetime | None = None
    pace_per_day: int | None = Field(default=None, ge=1, le=1000000)
    pace_start_date: str | None = None
    pace_time: str = "09:00"
    pace_timezone: str | None = None
    pace_weekdays_only: bool = False
    pace_spread_hours: float = Field(default=0, ge=0, le=24)
    pace_ramp_amount: int = Field(default=0, ge=0, le=1000000)
    pace_ramp_percent: int = Field(default=0, ge=0, le=1000)
    pace_cap: int | None = Field(default=None, ge=1, le=1000000)

class PacePatchIn(PacePreviewIn):
    count: int = Field(default=0, ge=0, le=10000000)

class CampaignTestSendIn(BaseModel):
    to_email: EmailStr

class StepIn(BaseModel):
    delay_days: int = Field(default=0, ge=0, le=365)
    delay_hours: int = Field(default=0, ge=0, le=720)
    subject: str = Field(default="", max_length=500)
    body_html: str = Field(default="", max_length=400000)
    body_text: str = Field(default="", max_length=400000)
    design_json: str | None = Field(default=None, max_length=600000)
    design_json_b: str | None = Field(default=None, max_length=600000)
    preheader: str | None = Field(default=None, max_length=200)
    subject_b: str | None = None; body_html_b: str | None = None; body_text_b: str | None = None
    ab_split_percent: int = Field(default=50, ge=0, le=100)

class SequenceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    sending_account_ids: list[str] = []
    window_start_hour: int = Field(default=9, ge=0, le=23)
    window_end_hour: int = Field(default=17, ge=1, le=24)
    window_timezone: str = "Europe/Budapest"
    window_weekdays: list[int] = [0, 1, 2, 3, 4]
    daily_cap: int | None = Field(default=None, ge=1)
    stop_on_reply: bool = True; stop_on_bounce: bool = True; stop_on_unsubscribe: bool = True
    exclude_customers: bool = True
    track_opens: bool = True; track_clicks: bool = True
    steps: list[StepIn] = []

class EnrollIn(BaseModel):
    contact_business_ids: list[str] = []
    list_id: str | None = None; tag_id: str | None = None; segment_id: str | None = None

class SuppressionIn(BaseModel):
    email: EmailStr; reason: str = "manual"; details: str | None = None

class ContactSuppressionIn(BaseModel):
    action: str  # suppress|unsuppress
    reason: str = "manual"

# ---------------- serializers ----------------
def iso(v):
    # Stored timestamps are naive UTC; emit the offset so clients don't
    # parse them as local time (scheduled_at shifted by the UTC offset).
    if not v:
        return None
    return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()

def _compiled(design_json, lite=False):
    """Server-side recompile: stored body_html/body_text always match the
    design (client-compiled HTML is never trusted). 422 on bad design."""
    try:
        out = compile_design(design_json, lite=lite)
    except DesignError as exc:
        raise HTTPException(422, str(exc))
    return json.dumps(out["design"]), out["html"], out["text"], out["preheader"]

def account_dict(db, a: SendingAccount):
    return {"id": a.id, "business_id": a.business_id, "name": a.name, "provider": a.provider,
            "host": a.host, "port": a.port, "username": a.username,
            "has_password": bool(a.password_encrypted),  # password itself never returned
            "use_tls": a.use_tls, "use_ssl": a.use_ssl, "from_name": a.from_name,
            "from_email": a.from_email, "reply_to": a.reply_to,
            "daily_limit": a.daily_limit, "effective_daily_cap": effective_daily_cap(a),
            "sent_today": sent_today(db, a.id),
            "warmup_enabled": a.warmup_enabled, "warmup_start_cap": a.warmup_start_cap,
            "warmup_daily_increment": a.warmup_daily_increment,
            "warmup_started_at": iso(a.warmup_started_at),
            "health_status": a.health_status, "health_message": a.health_message,
            "last_checked_at": iso(a.last_checked_at), "is_active": a.is_active,
            "source": a.source, "email_identity_id": a.email_identity_id,
            "email_connection_id": a.email_connection_id, "created_at": iso(a.created_at)}

def domain_dict(d: SendingDomain):
    return {"id": d.id, "business_id": d.business_id, "domain": d.domain,
            "dkim_selector": d.dkim_selector, "spf_status": d.spf_status,
            "dkim_status": d.dkim_status, "dmarc_status": d.dmarc_status,
            "spf_record": d.spf_record, "dkim_record": d.dkim_record,
            "dmarc_record": d.dmarc_record, "last_checked_at": iso(d.last_checked_at)}

def send_stats(db, **filters):
    rows = db.query(EmailSend).filter_by(**filters).all()
    out = {"total": len(rows), "queued": 0, "sent": 0, "delivered": 0, "opened": 0,
           "clicked": 0, "replied": 0, "bounced": 0, "complained": 0,
           "unsubscribed": 0, "failed": 0, "skipped": 0}
    for r in rows:
        if r.status in out and r.status not in {"sent", "delivered"}: out[r.status] += 1
        if r.status in {"sent", "delivered"}: out["sent"] += 1
        if r.status == "delivered": out["delivered"] += 1
        if r.status.startswith("skipped"): out["skipped"] += 1
        if r.opened_count: out["opened"] += 1
        if r.clicked_count: out["clicked"] += 1
        if r.replied_at: out["replied"] += 1
    return out

def _campaign_unsubscribes(db, c: EmailCampaign) -> int:
    """Unsubscribes attributed to this campaign (suppression.campaign_id),
    falling back to recipient emails suppressed after launch for legacy."""
    attributed = db.query(Suppression).filter_by(
        business_id=c.business_id, reason="unsubscribe", campaign_id=c.id).count()
    if attributed or not c.launched_at:
        return attributed
    emails = [r[0] for r in db.query(CampaignRecipient.email)
              .filter_by(campaign_id=c.id).all()]
    if not emails:
        return 0
    return db.query(Suppression).filter(
        Suppression.business_id == c.business_id,
        Suppression.reason == "unsubscribe",
        Suppression.email.in_(emails),
        Suppression.created_at >= c.launched_at).count()

def campaign_dict(db, c: EmailCampaign):
    stats = send_stats(db, campaign_id=c.id)
    stats["unsubscribed"] = _campaign_unsubscribes(db, c)
    sent = stats["sent"] or 0
    for key, num in (("open_rate", stats["opened"]), ("click_rate", stats["clicked"]),
                     ("bounce_rate", stats["bounced"]),
                     ("unsubscribe_rate", stats["unsubscribed"])):
        stats[key] = round(100 * num / sent, 1) if sent else 0
    progress = campaign_progress(db, c)
    account = db.get(SendingAccount, c.sending_account_id) \
        if c.sending_account_id else None
    try:
        plan = plan_from_campaign(c)
    except ValueError:
        plan = {"send_mode": c.send_mode or "immediate", "pace_timezone": "Europe/Budapest"}
    day_start, day_end = local_day_bounds(plan["pace_timezone"], now())
    sent_today_campaign = db.query(EmailSend).filter(
        EmailSend.campaign_id == c.id,
        EmailSend.status.in_(["sent", "delivered"]),
        EmailSend.sent_at >= day_start, EmailSend.sent_at < day_end).count()
    progress.update({
        "sent_today": sent_today_campaign,
        "pace_cap_today": pace_cap_today(plan, now()),
        "account_cap_today": effective_daily_cap(account) if account else None,
        "account_sent_today": sent_today(db, account.id) if account else None,
        "per_day": c.pace_per_day, "send_mode": c.send_mode})
    audience = audience_from_campaign(c)
    return {"id": c.id, "business_id": c.business_id, "name": c.name, "status": c.status,
            "sending_account_id": c.sending_account_id, "email_identity_id": c.email_identity_id,
            "template_id": c.template_id,
            "subject": c.subject, "subject_b": c.subject_b, "ab_split_percent": c.ab_split_percent,
            "body_html": c.body_html, "body_text": c.body_text,
            "design_json": c.design_json, "preheader": c.preheader,
            "audience_type": c.audience_type, "audience_id": c.audience_id,
            "audience": audience, "audience_mode": c.audience_mode or "snapshot",
            "audience_count": progress["total"] or c.audience_count or 0,
            "audience_snapshot_at": iso(c.audience_snapshot_at),
            "exclude_tag_ids": audience["exclude"]["tag_ids"],
            "exclude_list_ids": audience["exclude"]["list_ids"],
            "track_opens": c.track_opens, "track_clicks": c.track_clicks,
            "scheduled_at": iso(c.scheduled_at), "sent_at": iso(c.sent_at),
            "send_mode": c.send_mode or "immediate",
            "pace_per_day": c.pace_per_day, "pace_start_date": c.pace_start_date,
            "pace_time": c.pace_time or "09:00",
            "pace_timezone": c.pace_timezone or "Europe/Budapest",
            "pace_weekdays_only": bool(c.pace_weekdays_only),
            "pace_spread_hours": c.pace_spread_hours or 0,
            "pace_ramp_amount": c.pace_ramp_amount or 0,
            "pace_ramp_percent": c.pace_ramp_percent or 0,
            "pace_cap": c.pace_cap,
            "launched_at": iso(c.launched_at), "completed_at": iso(c.completed_at),
            "archived_at": iso(c.archived_at), "archived": bool(c.archived_at),
            "test_sent_at": iso(c.test_sent_at), "test_sent_to": c.test_sent_to,
            "sender": ({"id": account.id, "name": account.name,
                        "from_name": account.from_name,
                        "from_email": account.from_email,
                        "reply_to": account.reply_to,
                        "is_active": account.is_active,
                        "health_status": account.health_status,
                        "daily_limit": account.daily_limit,
                        "effective_daily_cap": effective_daily_cap(account),
                        "sent_today": sent_today(db, account.id)}
                       if account else None),
            "progress": progress,
            "source": c.source, "stats": stats, "created_at": iso(c.created_at),
            "updated_at": iso(c.updated_at)}

def step_dict(db, s: SequenceStep):
    return {"id": s.id, "sort_order": s.sort_order, "delay_days": s.delay_days,
            "delay_hours": s.delay_hours, "subject": s.subject, "body_html": s.body_html,
            "body_text": s.body_text, "subject_b": s.subject_b, "body_html_b": s.body_html_b,
            "body_text_b": s.body_text_b, "ab_split_percent": s.ab_split_percent,
            "design_json": s.design_json, "design_json_b": s.design_json_b,
            "preheader": s.preheader,
            "stats": send_stats(db, step_id=s.id),
            "variant_a": send_stats(db, step_id=s.id, variant="A"),
            "variant_b": send_stats(db, step_id=s.id, variant="B")}

def sequence_dict(db, s: EmailSequence):
    enrollments = db.query(SequenceEnrollment).filter_by(sequence_id=s.id).all()
    by_status: dict[str, int] = {}
    for e in enrollments: by_status[e.status] = by_status.get(e.status, 0) + 1
    return {"id": s.id, "business_id": s.business_id, "name": s.name, "status": s.status,
            "sending_account_ids": json.loads(s.sending_account_ids or "[]"),
            "window_start_hour": s.window_start_hour, "window_end_hour": s.window_end_hour,
            "window_timezone": s.window_timezone,
            "window_weekdays": json.loads(s.window_weekdays or "[]"),
            "daily_cap": s.daily_cap, "stop_on_reply": s.stop_on_reply,
            "stop_on_bounce": s.stop_on_bounce, "stop_on_unsubscribe": s.stop_on_unsubscribe,
            "exclude_customers": s.exclude_customers, "track_opens": s.track_opens,
            "track_clicks": s.track_clicks, "source": s.source,
            "steps": [step_dict(db, st) for st in sorted(s.steps, key=lambda x: x.sort_order)],
            "enrollments": by_status, "stats": send_stats(db, sequence_id=s.id),
            "created_at": iso(s.created_at)}

def get_or_404(db, model, business_id, row_id, label):
    row = db.query(model).filter_by(id=row_id, business_id=business_id).first()
    if not row or getattr(row, "deleted_at", None): raise HTTPException(404, f"{label} not found")
    return row

def _guard_shadow_edit(db, a: SendingAccount, m: Membership):
    """Connection-managed shadows are edited in All-Businesses settings
    (owner/admin). Legacy migrated accounts stay editable here."""
    if not a.email_identity_id:
        return
    from ..models import EmailIdentity
    ident = db.get(EmailIdentity, a.email_identity_id)
    if ident and ident.is_system:
        raise HTTPException(403, "The system identity is managed in Email/SMTP settings")
    if a.source == "email_connection":
        raise HTTPException(403, "This account is managed in All-Businesses "
                                 "Email/SMTP settings")
    if m.role not in {"owner", "admin", "manager"}:
        raise HTTPException(403, "Missing permission: email.accounts.manage")

def _propagate_legacy_account(db, a: SendingAccount):
    """Keep connection+identity in sync when a legacy account is edited
    through the per-business endpoint (single-business identity only)."""
    if not a.email_identity_id or a.source == "email_connection":
        return
    from ..models import EmailConnection, EmailIdentity
    from ..email_connections_service import identity_business_ids
    ident = db.get(EmailIdentity, a.email_identity_id)
    conn = db.get(EmailConnection, a.email_connection_id) if a.email_connection_id else None
    if not ident or identity_business_ids(db, ident.id) - {a.business_id}:
        return
    ident.name, ident.from_name = a.name, a.from_name
    ident.from_email, ident.reply_to = a.from_email, a.reply_to
    ident.daily_limit, ident.warmup_enabled = a.daily_limit, a.warmup_enabled
    ident.warmup_start_cap = a.warmup_start_cap
    ident.warmup_daily_increment = a.warmup_daily_increment
    ident.warmup_started_at = a.warmup_started_at
    ident.is_active = a.is_active and not a.deleted_at
    if conn:
        conn.name, conn.host, conn.port = a.name, a.host, a.port
        conn.username, conn.password_encrypted = a.username, a.password_encrypted
        conn.use_tls, conn.use_ssl = a.use_tls, a.use_ssl
        conn.is_active = a.is_active and not a.deleted_at

# ---------------- sending accounts ----------------
@router.get(B + "/accounts")
def list_accounts(business_id: str, m: Membership = Depends(require_permission("email.view")),
                  db: Session = Depends(get_db)):
    rows = db.query(SendingAccount).filter_by(business_id=business_id).filter(
        SendingAccount.deleted_at.is_(None)).order_by(SendingAccount.created_at).all()
    return [account_dict(db, a) for a in rows]

@router.post(B + "/accounts", status_code=201)
def create_account(business_id: str, body: AccountIn,
                   m: Membership = Depends(require_permission("email.accounts.manage")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.provider != "smtp":
        raise HTTPException(422, "Use All-Businesses Email/SMTP settings for SES connections")
    try: validate_email_host(body.host)
    except ValueError as exc: raise HTTPException(422, str(exc))
    a = SendingAccount(business_id=business_id, **{k: v for k, v in body.model_dump().items()
                                                   if k != "password"})
    a.from_email = str(body.from_email).lower()
    a.reply_to = str(body.reply_to).lower() if body.reply_to else None
    if body.password: a.password_encrypted = encrypt_secret(body.password)
    if body.warmup_enabled: a.warmup_started_at = now()
    db.add(a); db.flush()
    ensure_identity_for_account(db, a)  # connection+identity+assignment (0014 model)
    audit(db, business_id=business_id, actor_id=user.id, action="email.account_created", entity_type="sending_account", entity_id=a.id)
    db.commit(); return account_dict(db, a)

@router.patch(B + "/accounts/{account_id}")
def patch_account(business_id: str, account_id: str, body: AccountPatch,
                  m: Membership = Depends(require_permission("email.accounts.manage")),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = get_or_404(db, SendingAccount, business_id, account_id, "Sending account")
    _guard_shadow_edit(db, a, m)
    data = body.model_dump(exclude_unset=True)
    if data.get("host"):
        try: validate_email_host(data["host"])
        except ValueError as exc: raise HTTPException(422, str(exc))
    password = data.pop("password", None)
    for k, v in data.items(): setattr(a, k, str(v).lower() if k in {"from_email", "reply_to"} and v else v)
    if password: a.password_encrypted = encrypt_secret(password)
    if body.warmup_enabled and not a.warmup_started_at: a.warmup_started_at = now()
    _propagate_legacy_account(db, a)
    audit(db, business_id=business_id, actor_id=user.id, action="email.account_updated", entity_type="sending_account", entity_id=a.id)
    db.commit(); return account_dict(db, a)

@router.delete(B + "/accounts/{account_id}")
def delete_account(business_id: str, account_id: str,
                   m: Membership = Depends(require_permission("email.accounts.manage")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = get_or_404(db, SendingAccount, business_id, account_id, "Sending account")
    _guard_shadow_edit(db, a, m)
    a.deleted_at = now(); a.is_active = False
    _propagate_legacy_account(db, a)
    audit(db, business_id=business_id, actor_id=user.id, action="email.account_deleted", entity_type="sending_account", entity_id=a.id)
    db.commit(); return {"deleted": True}

@router.post(B + "/accounts/{account_id}/test-connection")
def test_connection(business_id: str, account_id: str,
                    m: Membership = Depends(require_permission("email.accounts.manage")),
                    db: Session = Depends(get_db)):
    a = get_or_404(db, SendingAccount, business_id, account_id, "Sending account")
    try:
        test_smtp_connection(a)
        a.health_status = "ok"; a.health_message = "SMTP connection OK"
    except Exception as exc:
        a.health_status = "error"; a.health_message = str(exc)[:500]
        log_system_event(db, level="error", source="email",
                         message=f"SMTP connection test failed "
                                 f"({a.provider} {a.host}): {exc}",
                         exc=exc, business_id=business_id,
                         context={"sending_account_id": a.id,
                                  "provider": a.provider, "host": a.host})
    a.last_checked_at = now(); db.commit()
    return account_dict(db, a)

@router.post(B + "/test-send")
def test_send(business_id: str, body: TestSendIn,
              m: Membership = Depends(require_permission("email.send")),
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = get_or_404(db, SendingAccount, business_id, body.sending_account_id, "Sending account")
    error = campaign_account_error(db, business_id, user.id, a)
    if error and "system" in error.lower():
        raise HTTPException(422, error)
    if is_suppressed(db, business_id, str(body.to_email)):
        raise HTTPException(422, "Recipient is on the suppression list")
    test_html, test_text = sanitize_html(body.body_html), body.body_text
    if body.design_json:
        _, test_html, test_text, _ = _compiled(body.design_json)
    msg = build_message(a, str(body.to_email), body.subject, test_html, test_text)
    try:
        message_id = send_smtp(a, msg)
    except Exception as exc:
        raise HTTPException(502, f"SMTP send failed: {str(exc)[:300]}")
    audit(db, business_id=business_id, actor_id=user.id, action="email.test_send", entity_type="sending_account", entity_id=a.id,
          details={"to": str(body.to_email)})
    db.commit(); return {"sent": True, "message_id": message_id}

# ---------------- sending domains / DNS ----------------
@router.get(B + "/domains")
def list_domains(business_id: str, m: Membership = Depends(require_permission("email.view")),
                 db: Session = Depends(get_db)):
    return [domain_dict(d) for d in db.query(SendingDomain).filter_by(business_id=business_id).all()]

@router.post(B + "/domains", status_code=201)
def create_domain(business_id: str, body: DomainIn,
                  m: Membership = Depends(require_permission("email.accounts.manage")),
                  db: Session = Depends(get_db)):
    if db.query(SendingDomain).filter_by(business_id=business_id, domain=body.domain.lower()).first():
        raise HTTPException(409, "Domain already exists for this business")
    d = SendingDomain(business_id=business_id, domain=body.domain.lower(),
                      dkim_selector=body.dkim_selector)
    db.add(d); db.commit(); return domain_dict(d)

@router.delete(B + "/domains/{domain_id}")
def delete_domain(business_id: str, domain_id: str,
                  m: Membership = Depends(require_permission("email.accounts.manage")),
                  db: Session = Depends(get_db)):
    d = get_or_404(db, SendingDomain, business_id, domain_id, "Domain")
    db.delete(d); db.commit(); return {"deleted": True}

def _txt_records(name: str) -> list[str]:
    try:
        import dns.resolver
        answers = dns.resolver.resolve(name, "TXT", lifetime=5)
        return ["".join(part.decode() if isinstance(part, bytes) else str(part)
                        for part in r.strings) for r in answers]
    except Exception:
        return []

@router.post(B + "/domains/{domain_id}/check-dns")
def check_dns(business_id: str, domain_id: str,
              m: Membership = Depends(require_permission("email.accounts.manage")),
              db: Session = Depends(get_db)):
    d = get_or_404(db, SendingDomain, business_id, domain_id, "Domain")
    spf = [r for r in _txt_records(d.domain) if r.lower().startswith("v=spf1")]
    dkim = [r for r in _txt_records(f"{d.dkim_selector}._domainkey.{d.domain}")
            if "v=dkim1" in r.lower() or "p=" in r.lower()]
    dmarc = [r for r in _txt_records(f"_dmarc.{d.domain}") if r.lower().startswith("v=dmarc1")]
    d.spf_status, d.spf_record = ("ok", spf[0]) if spf else ("missing", None)
    d.dkim_status, d.dkim_record = ("ok", dkim[0][:500]) if dkim else ("missing", None)
    d.dmarc_status, d.dmarc_record = ("ok", dmarc[0]) if dmarc else ("missing", None)
    d.last_checked_at = now(); db.commit()
    return domain_dict(d)

# ---------------- templates / footer / signature / preview ----------------
# Visibility: private templates are visible only to their creator (404 to
# everyone else, incl. owner/admin); shared templates are visible to
# email/inbox members of the business. Creator edits/deletes their own;
# owner/admin/manager (settings.edit or email.accounts.manage) manages
# shared templates and the business footer. Every user with email.edit or
# inbox.send/inbox.edit can create templates and set their own signature.
def _can_view_email(m): return any(has_permission(m.role, p) for p in
    ("email.view", "inbox.view", "email.edit", "inbox.edit", "inbox.send", "email.send"))
def _can_create_template(m): return any(has_permission(m.role, p) for p in
    ("email.edit", "inbox.send", "inbox.edit"))
def _can_manage_shared(m): return any(has_permission(m.role, p) for p in
    ("settings.edit", "email.accounts.manage", "email.brand.manage"))

def _require_view(db, business_id, user):
    m = get_membership(db, user, business_id)
    if not _can_view_email(m):
        raise HTTPException(403, "Missing permission: email.view or inbox.view")
    return m

def _require_create(db, business_id, user):
    m = get_membership(db, user, business_id)
    if not _can_create_template(m):
        raise HTTPException(403, "Missing permission: email.edit or inbox.send or inbox.edit")
    return m

def template_dict(t: EmailTemplate, user=None, m: Membership | None = None,
                  creator_names: dict | None = None):
    is_mine = bool(user and t.created_by_user_id == user.id)
    can_edit = bool(is_mine or (t.visibility == "shared" and m and _can_manage_shared(m)))
    if creator_names is not None:
        creator_name = creator_names.get(t.created_by_user_id)
    else:
        creator_name = None
    try:
        variables = json.loads(t.variables or "[]")
    except Exception:
        variables = []
    return {"id": t.id, "business_id": t.business_id, "name": t.name,
            "subject": t.subject, "body_html": t.body_html, "body_text": t.body_text,
            "design_json": t.design_json, "preheader": t.preheader,
            "category": t.category, "purpose": t.purpose, "visibility": t.visibility,
            "variables": variables, "created_by_user_id": t.created_by_user_id,
            "created_by_name": creator_name, "is_mine": is_mine, "can_edit": can_edit,
            "source": t.source, "created_at": iso(t.created_at),
            "updated_at": iso(t.updated_at)}

def _template_dict(db, t, user, m):
    creator = db.get(User, t.created_by_user_id) if t.created_by_user_id else None
    return template_dict(t, user, m, {t.created_by_user_id: creator.name if creator else None})

def _visible_template(db, business_id, template_id, user) -> EmailTemplate:
    t = db.query(EmailTemplate).filter_by(id=template_id, business_id=business_id).filter(
        EmailTemplate.deleted_at.is_(None)).first()
    if not t or (t.visibility == "private" and t.created_by_user_id != user.id):
        raise HTTPException(404, "Template not found")
    return t

def _apply_template_fields(t: EmailTemplate, values: dict):
    if "name" in values:
        name = (values["name"] or "").strip()
        if not name:
            raise HTTPException(422, "Template name is required")
        t.name = name
    if "subject" in values:
        t.subject = values["subject"] or ""
    if values.get("design_json"):
        design_json, body_html, body_text, preheader = _compiled(values["design_json"])
        t.design_json, t.body_html, t.body_text = design_json, body_html, body_text
        t.preheader = values.get("preheader") or preheader or None
    elif "design_json" in values and values["design_json"] is None:
        t.design_json = None
        if "preheader" in values:
            t.preheader = values["preheader"]
    if not values.get("design_json") and "body_html" in values and "body_text" in values:
        t.body_html, t.body_text = normalize_body(values["body_html"], values["body_text"])
    elif not values.get("design_json") and "body_html" in values:
        # Partial edit of one side regenerates the other (no stale twin).
        t.body_html, t.body_text = normalize_body(values["body_html"], "")
    elif not values.get("design_json") and "body_text" in values:
        t.body_html, t.body_text = normalize_body("", values["body_text"])
    if "category" in values and values["category"] is not None:
        t.category = values["category"].strip() or "general"
    if "purpose" in values and values["purpose"]:
        t.purpose = values["purpose"]
    elif "purpose" not in values and "category" in values and values["category"]:
        # Legacy clients send only category; known aliases map to purpose.
        mapped = purpose_for_category(values["category"])
        if values["category"].strip().lower() in {
                "reply", "inbox", "inbox_reply", "campaign", "cold_outreach",
                "cold", "sequence", "marketing", "newsletter", "general"}:
            t.purpose = mapped
    if "visibility" in values and values["visibility"]:
        t.visibility = values["visibility"]
    t.variables = json.dumps(extract_variables(t.subject, t.body_html, t.body_text))

@router.get(B + "/templates")
def list_templates(business_id: str, purpose: str | None = None,
                   visibility: str | None = None, category: str | None = None,
                   q: str | None = None,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = _require_view(db, business_id, user)
    if purpose is not None and purpose not in TEMPLATE_PURPOSES:
        raise HTTPException(422, "purpose must be reply, campaign or general")
    if visibility is not None and visibility not in TEMPLATE_VISIBILITIES:
        raise HTTPException(422, "visibility must be private or shared")
    query = db.query(EmailTemplate).filter_by(business_id=business_id).filter(
        EmailTemplate.deleted_at.is_(None),
        (EmailTemplate.visibility == "shared") |
        (EmailTemplate.created_by_user_id == user.id))
    if purpose:
        query = query.filter_by(purpose=purpose)
    if visibility:
        query = query.filter_by(visibility=visibility)
    if category:
        query = query.filter_by(category=category)
    rows = query.order_by(EmailTemplate.created_at.desc()).all()
    if q:
        needle = q.strip().lower()
        rows = [t for t in rows if needle in t.name.lower()
                or needle in (t.subject or "").lower()]
    creator_ids = {t.created_by_user_id for t in rows if t.created_by_user_id}
    names = {u.id: u.name for u in db.query(User).filter(User.id.in_(creator_ids)).all()} \
        if creator_ids else {}
    return [template_dict(t, user, m, names) for t in rows]

@router.post(B + "/templates", status_code=201)
def create_template(business_id: str, body: TemplateIn,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = _require_create(db, business_id, user)
    t = EmailTemplate(business_id=business_id, name="", created_by_user_id=user.id,
                      visibility=body.visibility or "shared",
                      purpose=body.purpose or purpose_for_category(body.category),
                      category=(body.category.strip() if body.category else None)
                      or (body.purpose or "general"))
    _apply_template_fields(t, body.model_dump(exclude_unset=True))
    db.add(t); db.flush()
    snapshot_design(db, business_id=business_id, entity_type="template",
                    entity_id=t.id, subject=t.subject, design_json=t.design_json,
                    body_html=t.body_html, body_text=t.body_text, user_id=user.id)
    audit(db, business_id=business_id, actor_id=user.id, action="email.template_created",
          entity_type="email_template", entity_id=t.id,
          details={"visibility": t.visibility, "purpose": t.purpose})
    db.commit(); db.refresh(t)
    return _template_dict(db, t, user, m)

@router.get(B + "/templates/{template_id}")
def get_template(business_id: str, template_id: str,
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = _require_view(db, business_id, user)
    return _template_dict(db, _visible_template(db, business_id, template_id, user), user, m)

@router.patch(B + "/templates/{template_id}")
def patch_template(business_id: str, template_id: str, body: TemplatePatch,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = _require_create(db, business_id, user)
    t = _visible_template(db, business_id, template_id, user)
    is_mine = t.created_by_user_id == user.id
    if not is_mine and not (t.visibility == "shared" and _can_manage_shared(m)):
        raise HTTPException(403, "Only the creator or an owner/admin/manager "
                                 "can edit this shared template")
    values = body.model_dump(exclude_unset=True)
    if not is_mine and values.get("visibility") not in (None, t.visibility):
        # Only the creator changes visibility (making another user's shared
        # template private would hide it from its managers).
        raise HTTPException(422, "Only the creator can change template visibility")
    _apply_template_fields(t, values)
    snapshot_design(db, business_id=business_id, entity_type="template",
                    entity_id=t.id, subject=t.subject, design_json=t.design_json,
                    body_html=t.body_html, body_text=t.body_text, user_id=user.id)
    audit(db, business_id=business_id, actor_id=user.id, action="email.template_updated",
          entity_type="email_template", entity_id=t.id,
          details={"visibility": t.visibility, "purpose": t.purpose})
    db.commit(); db.refresh(t)
    return _template_dict(db, t, user, m)

@router.delete(B + "/templates/{template_id}")
def delete_template(business_id: str, template_id: str,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = _require_create(db, business_id, user)
    t = _visible_template(db, business_id, template_id, user)
    if t.created_by_user_id != user.id and not (
            t.visibility == "shared" and _can_manage_shared(m)):
        raise HTTPException(403, "Only the creator or an owner/admin/manager "
                                 "can delete this shared template")
    t.deleted_at = now()
    audit(db, business_id=business_id, actor_id=user.id, action="email.template_deleted",
          entity_type="email_template", entity_id=t.id,
          details={"visibility": t.visibility, "purpose": t.purpose})
    db.commit(); return {"deleted": True}

def _footer_dict(footer: BusinessEmailFooter | None, business_id: str, can_edit: bool):
    if footer is None:
        return {"business_id": business_id, "enabled": False, "body_html": "",
                "body_text": "", "design_json": None, "logo_url": None,
                "address": None, "links": [],
                "legal_text": None, "can_edit": can_edit}
    try:
        links = parse_footer_links(footer.links)
    except ValueError:
        links = []
    return {"business_id": business_id, "enabled": footer.enabled,
            "body_html": footer.body_html, "body_text": footer.body_text,
            "design_json": footer.design_json,
            "logo_url": footer.logo_url, "address": footer.address, "links": links,
            "legal_text": footer.legal_text, "can_edit": can_edit,
            "updated_at": iso(footer.updated_at)}

@router.get(B + "/footer")
def get_footer(business_id: str, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    m = _require_view(db, business_id, user)
    footer = db.query(BusinessEmailFooter).filter_by(business_id=business_id).first()
    return _footer_dict(footer, business_id, _can_manage_shared(m))

@router.put(B + "/footer")
def put_footer(business_id: str, body: FooterIn,
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    m = get_membership(db, user, business_id)
    if not _can_manage_shared(m):
        raise HTTPException(403, "Missing permission: settings.edit or email.accounts.manage")
    logo_url = (body.logo_url or "").strip() or None
    if logo_url and not re.match(r"^(https?://|/)", logo_url):
        raise HTTPException(422, "logo_url must start with http://, https:// or /")
    try:
        links = parse_footer_links(body.links)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    footer = db.query(BusinessEmailFooter).filter_by(business_id=business_id).first()
    if footer is None:
        footer = BusinessEmailFooter(business_id=business_id)
        db.add(footer)
    footer.enabled = body.enabled
    if body.design_json:
        footer.design_json, footer.body_html, footer.body_text, _ = _compiled(
            body.design_json, lite=True)
    else:
        footer.design_json = None
        footer.body_html, footer.body_text = normalize_body(body.body_html, body.body_text)
    footer.logo_url = logo_url
    footer.address = (body.address or "").strip() or None
    footer.links = json.dumps(links)
    footer.legal_text = (body.legal_text or "").strip() or None
    footer.updated_by_user_id = user.id
    db.flush()
    snapshot_design(db, business_id=business_id, entity_type="footer",
                    entity_id=footer.id, subject="", design_json=footer.design_json,
                    body_html=footer.body_html, body_text=footer.body_text,
                    user_id=user.id)
    audit(db, business_id=business_id, actor_id=user.id, action="email.footer_updated",
          entity_type="business_email_footer", entity_id=footer.id,
          details={"enabled": footer.enabled})
    db.commit(); db.refresh(footer)
    return _footer_dict(footer, business_id, True)

@router.get(B + "/my-signature")
def get_my_signature(business_id: str, user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    _require_view(db, business_id, user)
    row = db.query(UserBusinessSignature).filter_by(
        business_id=business_id, user_id=user.id).first()
    if row is None:
        return {"business_id": business_id, "user_id": user.id, "enabled": True,
                "body_html": "", "body_text": "", "design_json": None}
    return {"business_id": business_id, "user_id": user.id, "enabled": row.enabled,
            "body_html": row.body_html, "body_text": row.body_text,
            "design_json": row.design_json,
            "updated_at": iso(row.updated_at)}

@router.put(B + "/my-signature")
def put_my_signature(business_id: str, body: SignatureIn,
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    _require_create(db, business_id, user)
    row = db.query(UserBusinessSignature).filter_by(
        business_id=business_id, user_id=user.id).first()
    if row is None:
        row = UserBusinessSignature(business_id=business_id, user_id=user.id)
        db.add(row)
    row.enabled = body.enabled
    if body.design_json:
        row.design_json, row.body_html, row.body_text, _ = _compiled(
            body.design_json, lite=True)
    else:
        row.design_json = None
        row.body_html, row.body_text = normalize_body(body.body_html, body.body_text)
    db.flush()
    snapshot_design(db, business_id=business_id, entity_type="signature",
                    entity_id=row.id, subject="", design_json=row.design_json,
                    body_html=row.body_html, body_text=row.body_text, user_id=user.id)
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.signature_updated", entity_type="user_business_signature",
          entity_id=row.id, details={"enabled": row.enabled})
    db.commit(); db.refresh(row)
    return {"business_id": business_id, "user_id": user.id, "enabled": row.enabled,
            "body_html": row.body_html, "body_text": row.body_text,
            "design_json": row.design_json,
            "updated_at": iso(row.updated_at)}

def _preview_account(db, business_id, user, body: PreviewIn):
    """Resolve the sending account a preview should show as From, with the
    same eligibility rules as sending (inbox vs campaign assignment)."""
    def eligible(acc):
        if acc is None or not acc.is_active or acc.deleted_at:
            return False
        if body.purpose == "campaign":
            return campaign_account_error(db, business_id, user.id, acc) is None
        if body.purpose == "reply":
            return inbox_account_error(db, business_id, user, acc) is None
        return (inbox_account_error(db, business_id, user, acc) is None or
                campaign_account_error(db, business_id, user.id, acc) is None)
    account = None
    if body.sending_account_id:
        account = get_or_404(db, SendingAccount, business_id,
                             body.sending_account_id, "Sending account")
    if body.identity_id:
        shadow = db.query(SendingAccount).filter_by(
            business_id=business_id, email_identity_id=body.identity_id).filter(
            SendingAccount.deleted_at.is_(None)).first()
        if shadow is None:
            raise HTTPException(404, "Email identity not available in this business")
        if account is not None and account.id != shadow.id:
            raise HTTPException(422, "identity_id and sending_account_id do not match")
        account = shadow
    if account is not None:
        if not account.is_active:
            raise HTTPException(422, "Sending account is inactive")
        error = None
        if body.purpose == "campaign":
            error = campaign_account_error(db, business_id, user.id, account)
        elif body.purpose == "reply":
            error = inbox_account_error(db, business_id, user, account)
        elif not eligible(account):
            error = inbox_account_error(db, business_id, user, account)
        if error:
            raise HTTPException(422, error)
        return account
    purposes = ["campaign"] if body.purpose == "campaign" else ["inbox", "campaign"]
    for purpose in purposes:
        account = default_identity_account(db, business_id, purpose, user.id)
        if eligible(account):
            return account
    for acc in db.query(SendingAccount).filter_by(
            business_id=business_id, is_active=True).filter(
            SendingAccount.deleted_at.is_(None)).order_by(
            SendingAccount.created_at).all():
        if eligible(acc):
            return acc
    return None

def _do_preview(business_id: str, body: PreviewIn, user, db):
    _require_view(db, business_id, user)
    subject, body_html, body_text = body.subject, body.body_html, body.body_text
    if body.design_json:
        _, body_html, body_text, _ = _compiled(body.design_json)
    if body.template_id:
        t = _visible_template(db, business_id, body.template_id, user)
        subject = subject or t.subject
        body_html = body_html or t.body_html
        body_text = body_text or t.body_text
    conv = None
    if body.conversation_id:
        conv = db.query(Conversation).filter_by(
            id=body.conversation_id, business_id=business_id).filter(
            Conversation.deleted_at.is_(None)).first()
        if not conv or not can_access_conversation(db, user, conv):
            raise HTTPException(404, "Conversation not found")
    cb = None
    cb_id = body.contact_business_id or (conv.contact_business_id if conv else None)
    if cb_id:
        cb = db.query(ContactBusiness).filter_by(
            id=cb_id, business_id=business_id).filter(
            ContactBusiness.deleted_at.is_(None)).first()
        if not cb:
            raise HTTPException(404, "Contact not found")
    account = _preview_account(db, business_id, user, body)
    rendered = render_email(
        db, business_id=business_id, subject=subject, body_html=body_html,
        body_text=body_text, cb=cb, user=user, account=account,
        participant_name=conv.participant_name if conv else None,
        participant_email=conv.participant_email if conv else None,
        purpose=body.purpose, include_signature=body.include_signature,
        include_footer=body.include_footer, seed="preview",
        unsubscribe_placeholder=True)
    return {"from_name": rendered["from_name"], "from_email": rendered["from_email"],
            "subject": rendered["subject"], "html": rendered["html"],
            "text": rendered["text"], "body_html": rendered["html"],
            "body_text": rendered["text"], "variables": rendered["variables"],
            "purpose": body.purpose,
            "sending_account_id": account.id if account else None,
            "email_identity_id": account.email_identity_id if account else None,
            "conversation_id": conv.id if conv else None,
            "contact_business_id": cb.id if cb else None}

@router.post(B + "/preview")
def preview_email(business_id: str, body: PreviewIn,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Recipient-accurate preview: variables + signature + business footer
    exactly once; campaign previews show an unsubscribe placeholder note
    (the signed link is added at send time, never duplicated)."""
    return _do_preview(business_id, body, user, db)

@router.post(B + "/templates/preview")
def preview_template(business_id: str, body: PreviewIn,
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    # Legacy endpoint, same renderer; legacy keys body_html/body_text kept.
    return _do_preview(business_id, body, user, db)


# ---------------- audience ----------------
def audience_query(db, business_id, audience_type, audience_id,
                   exclude_tag_ids=None, exclude_list_ids=None,
                   subscribed_only=True):
    """Audience as one SQL query: tag/list/segment membership via EXISTS,
    suppression via anti-join, status filters in WHERE. Counting an
    audience never loads the contacts."""
    q = (db.query(ContactBusiness)
         .join(Contact, Contact.id == ContactBusiness.contact_id)
         .options(joinedload(ContactBusiness.contact))
         .filter(ContactBusiness.business_id == business_id,
                 ContactBusiness.deleted_at.is_(None),
                 Contact.email.isnot(None),
                 ContactBusiness.email_status.notin_(BAD_EMAIL_STATUSES),
                 not_(exists().where(and_(
                     Suppression.business_id == business_id,
                     func.lower(Suppression.email) == func.lower(Contact.email))))))
    if subscribed_only:
        q = q.filter(ContactBusiness.email_status == "subscribed")
    if audience_type == "list":
        q = q.filter(exists().where(and_(
            ContactListMember.contact_business_id == ContactBusiness.id,
            ContactListMember.business_id == business_id,
            ContactListMember.list_id == audience_id)))
    elif audience_type == "tag":
        q = q.filter(exists().where(and_(
            ContactTag.contact_business_id == ContactBusiness.id,
            ContactTag.business_id == business_id,
            ContactTag.tag_id == audience_id)))
    elif audience_type == "segment":
        seg = db.query(Segment).filter_by(id=audience_id, business_id=business_id).first()
        if not seg: raise HTTPException(422, "Segment not found in this business")
        q = q.filter(segment_condition(json.loads(seg.rules)))
    elif audience_type != "all_subscribed":
        raise HTTPException(422, "Invalid audience_type")
    for tag_id in exclude_tag_ids or []:
        q = q.filter(not_(exists().where(and_(
            ContactTag.contact_business_id == ContactBusiness.id,
            ContactTag.tag_id == tag_id))))
    for list_id in exclude_list_ids or []:
        q = q.filter(not_(exists().where(and_(
            ContactListMember.contact_business_id == ContactBusiness.id,
            ContactListMember.list_id == list_id))))
    return q


def resolve_audience(db, business_id, audience_type, audience_id,
                     exclude_tag_ids=None, exclude_list_ids=None,
                     subscribed_only=True) -> list[ContactBusiness]:
    return audience_query(db, business_id, audience_type, audience_id,
                          exclude_tag_ids, exclude_list_ids,
                          subscribed_only).all()


def _business_timezone(db, business_id) -> str:
    biz = db.get(Business, business_id)
    return (biz.timezone if biz and biz.timezone else "Europe/Budapest")

def _audience_or_422(db, business_id, raw, legacy_type="all_subscribed",
                     legacy_id=None, exclude_tag_ids=None, exclude_list_ids=None):
    try:
        audience = normalize_audience(
            raw, legacy_type=legacy_type, legacy_id=legacy_id,
            exclude_tag_ids=exclude_tag_ids, exclude_list_ids=exclude_list_ids)
        return resolve_campaign_audience(db, business_id, audience)
    except ValueError as exc:
        raise HTTPException(422, str(exc))

def _plan_or_422(db, business_id, body) -> dict:
    raw = body.model_dump() if hasattr(body, "model_dump") else dict(body)
    if not raw.get("send_mode"):
        raw["send_mode"] = "scheduled" if raw.get("scheduled_at") else "immediate"
    try:
        return normalize_plan(raw, _business_timezone(db, business_id))
    except ValueError as exc:
        raise HTTPException(422, str(exc))

@router.post(B + "/campaigns/audience-count")
def audience_count(business_id: str, body: CampaignIn,
                   m: Membership = Depends(require_permission("email.view")),
                   db: Session = Depends(get_db)):
    resolved = _audience_or_422(db, business_id, body.audience, body.audience_type,
                                body.audience_id, body.exclude_tag_ids,
                                body.exclude_list_ids)
    return {"count": resolved["breakdown"]["final"],
            "breakdown": resolved["breakdown"], "audience": resolved["audience"]}

@router.post(B + "/campaigns/audience-preview")
def audience_preview(business_id: str, body: AudiencePreviewIn,
                     m: Membership = Depends(require_permission("email.view")),
                     db: Session = Depends(get_db)):
    resolved = _audience_or_422(db, business_id, body.audience, body.audience_type,
                                body.audience_id, body.exclude_tag_ids,
                                body.exclude_list_ids)
    return {"count": resolved["breakdown"]["final"],
            "breakdown": resolved["breakdown"], "audience": resolved["audience"],
            "sample": resolved["recipients"][:5]}

@router.post(B + "/campaigns/pace-preview")
def pace_preview(business_id: str, body: PacePreviewIn,
                 m: Membership = Depends(require_permission("email.view")),
                 db: Session = Depends(get_db)):
    plan = _plan_or_422(db, business_id, body)
    account = None
    if body.sending_account_id:
        account = get_or_404(db, SendingAccount, business_id,
                             body.sending_account_id, "Sending account")
    summary = schedule_summary(
        body.count, plan,
        account_cap_for_date=account_cap_for_date(account) if account else None)
    summary.update({
        "account_cap_today": effective_daily_cap(account) if account else None,
        "account_daily_limit": account.daily_limit if account else None,
        "warmup_enabled": account.warmup_enabled if account else None,
        "effective_per_day": min(
            [x for x in (plan["pace_per_day"],
                         effective_daily_cap(account) if account else None)
             if x] or [None]),
        "plan": {**plan, "scheduled_at": iso(plan["scheduled_at"])}})
    return summary

# ---------------- campaigns ----------------
@router.get(B + "/campaigns")
def list_campaigns(business_id: str, search: str | None = None,
                   status: str | None = None, archived: bool = False,
                   m: Membership = Depends(require_permission("email.view")),
                   db: Session = Depends(get_db)):
    q = db.query(EmailCampaign).filter_by(business_id=business_id).filter(
        EmailCampaign.deleted_at.is_(None))
    q = q.filter(EmailCampaign.archived_at.isnot(None) if archived
                 else EmailCampaign.archived_at.is_(None))
    if status:
        if status not in {"draft", "scheduled", "sending", "sent", "paused", "cancelled"}:
            raise HTTPException(422, "Invalid status filter")
        q = q.filter(EmailCampaign.status == status)
    if search:
        like = f"%{search.strip().lower()}%"
        q = q.filter(or_(func.lower(EmailCampaign.name).like(like),
                         func.lower(EmailCampaign.subject).like(like)))
    rows = q.order_by(EmailCampaign.created_at.desc()).limit(500).all()
    return [campaign_dict(db, c) for c in rows]

@router.get(B + "/campaigns/{campaign_id}")
def get_campaign(business_id: str, campaign_id: str,
                 m: Membership = Depends(require_permission("email.view")),
                 db: Session = Depends(get_db)):
    return campaign_dict(db, get_or_404(db, EmailCampaign, business_id,
                                        campaign_id, "Campaign"))

def _apply_campaign(c: EmailCampaign, body: CampaignIn, db=None, user_id=None):
    if db is not None and body.template_id:
        t = db.query(EmailTemplate).filter_by(
            id=body.template_id, business_id=c.business_id).filter(
            EmailTemplate.deleted_at.is_(None)).first()
        if not t or (t.visibility == "private" and t.created_by_user_id != user_id):
            raise HTTPException(404, "Template not found")
    c.name, c.sending_account_id, c.template_id = body.name, body.sending_account_id, body.template_id
    if db is not None and not c.sending_account_id and user_id:
        default_acc = default_identity_account(db, c.business_id, "campaign", user_id)
        if default_acc:
            c.sending_account_id = default_acc.id
    if db is not None and c.sending_account_id:
        acc = get_or_404(db, SendingAccount, c.business_id, c.sending_account_id,
                         "Sending account")
        if user_id:
            error = campaign_account_error(db, c.business_id, user_id, acc)
            if error: raise HTTPException(422, error)
        c.email_identity_id = acc.email_identity_id
    c.subject, c.subject_b, c.ab_split_percent = body.subject, body.subject_b, body.ab_split_percent
    if body.design_json:
        c.design_json, c.body_html, c.body_text, preheader = _compiled(body.design_json)
        c.preheader = body.preheader or preheader or None
    else:
        c.design_json = None
        c.preheader = body.preheader
        c.body_html, c.body_text = sanitize_html(body.body_html), body.body_text
    # Audience builder (validated + business-scoped refs) + legacy mirror.
    if db is not None:
        resolved = _audience_or_422(db, c.business_id, body.audience,
                                    body.audience_type, body.audience_id,
                                    body.exclude_tag_ids, body.exclude_list_ids)
        audience = resolved["audience"]
    else:
        audience = normalize_audience(body.audience, legacy_type=body.audience_type,
                                      legacy_id=body.audience_id,
                                      exclude_tag_ids=body.exclude_tag_ids,
                                      exclude_list_ids=body.exclude_list_ids)
    c.audience_json = json.dumps(audience)
    c.audience_mode = body.audience_mode
    inc = audience["include"]
    if len(inc["list_ids"]) == 1 and not inc["tag_ids"] and not inc["segment_ids"] \
            and not inc["all_subscribed"]:
        c.audience_type, c.audience_id = "list", inc["list_ids"][0]
    elif len(inc["tag_ids"]) == 1 and not inc["list_ids"] and not inc["segment_ids"] \
            and not inc["all_subscribed"]:
        c.audience_type, c.audience_id = "tag", inc["tag_ids"][0]
    elif len(inc["segment_ids"]) == 1 and not inc["list_ids"] and not inc["tag_ids"] \
            and not inc["all_subscribed"]:
        c.audience_type, c.audience_id = "segment", inc["segment_ids"][0]
    else:
        c.audience_type, c.audience_id = body.audience_type, body.audience_id
    c.exclude_tag_ids = json.dumps(audience["exclude"]["tag_ids"])
    c.exclude_list_ids = json.dumps(audience["exclude"]["list_ids"])
    c.track_opens, c.track_clicks = body.track_opens, body.track_clicks
    if db is not None:
        apply_plan(c, _plan_or_422(db, c.business_id, body))
    else:
        c.scheduled_at = body.scheduled_at

@router.post(B + "/campaigns", status_code=201)
def create_campaign(business_id: str, body: CampaignIn,
                    m: Membership = Depends(require_permission("email.edit")),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = EmailCampaign(business_id=business_id, created_by_user_id=user.id)
    _apply_campaign(c, body, db, user.id); db.add(c); db.flush()
    snapshot_design(db, business_id=business_id, entity_type="campaign",
                    entity_id=c.id, subject=c.subject, design_json=c.design_json,
                    body_html=c.body_html, body_text=c.body_text, user_id=user.id)
    db.commit()
    return campaign_dict(db, c)

@router.patch(B + "/campaigns/{campaign_id}")
def patch_campaign(business_id: str, campaign_id: str, body: CampaignIn,
                   m: Membership = Depends(require_permission("email.edit")),
                   user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    if c.status not in {"draft", "scheduled"} or c.launched_at:
        raise HTTPException(409, "Only draft/scheduled campaigns can be edited; "
                                 "use Edit pace for a sending campaign")
    _apply_campaign(c, body, db, user.id)
    snapshot_design(db, business_id=business_id, entity_type="campaign",
                    entity_id=c.id, subject=c.subject, design_json=c.design_json,
                    body_html=c.body_html, body_text=c.body_text, user_id=user.id)
    db.commit(); return campaign_dict(db, c)

@router.delete(B + "/campaigns/{campaign_id}")
def delete_campaign(business_id: str, campaign_id: str,
                    m: Membership = Depends(require_permission("email.edit")),
                    db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    c.deleted_at = now(); c.status = "cancelled"; db.commit(); return {"deleted": True}

@router.post(B + "/campaigns/{campaign_id}/duplicate", status_code=201)
def duplicate_campaign(business_id: str, campaign_id: str,
                       m: Membership = Depends(require_permission("email.edit")),
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    src = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    c = EmailCampaign(
        business_id=business_id, created_by_user_id=user.id,
        name=f"{src.name} (copy)"[:200], status="draft",
        sending_account_id=src.sending_account_id,
        email_identity_id=src.email_identity_id, template_id=src.template_id,
        subject=src.subject, subject_b=src.subject_b,
        ab_split_percent=src.ab_split_percent, body_html=src.body_html,
        body_text=src.body_text, design_json=src.design_json,
        preheader=src.preheader, audience_type=src.audience_type,
        audience_id=src.audience_id, audience_json=src.audience_json,
        audience_mode=src.audience_mode, exclude_tag_ids=src.exclude_tag_ids,
        exclude_list_ids=src.exclude_list_ids, track_opens=src.track_opens,
        track_clicks=src.track_clicks, send_mode=src.send_mode,
        scheduled_at=None if src.send_mode == "scheduled" else src.scheduled_at,
        pace_per_day=src.pace_per_day, pace_start_date=src.pace_start_date,
        pace_time=src.pace_time, pace_timezone=src.pace_timezone,
        pace_weekdays_only=src.pace_weekdays_only,
        pace_spread_hours=src.pace_spread_hours,
        pace_ramp_amount=src.pace_ramp_amount,
        pace_ramp_percent=src.pace_ramp_percent, pace_cap=src.pace_cap)
    db.add(c); db.flush()
    snapshot_design(db, business_id=business_id, entity_type="campaign",
                    entity_id=c.id, subject=c.subject, design_json=c.design_json,
                    body_html=c.body_html, body_text=c.body_text, user_id=user.id)
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.campaign_duplicated", entity_type="email_campaign",
          entity_id=c.id, details={"source_campaign_id": src.id})
    db.commit(); return campaign_dict(db, c)

@router.post(B + "/campaigns/{campaign_id}/archive")
def archive_campaign(business_id: str, campaign_id: str,
                     m: Membership = Depends(require_permission("email.edit")),
                     user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    if c.status in {"sending", "scheduled"} and c.launched_at:
        raise HTTPException(409, "Pause or cancel the campaign before archiving")
    c.archived_at = now()
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.campaign_archived", entity_type="email_campaign",
          entity_id=c.id)
    db.commit(); return campaign_dict(db, c)

@router.post(B + "/campaigns/{campaign_id}/unarchive")
def unarchive_campaign(business_id: str, campaign_id: str,
                       m: Membership = Depends(require_permission("email.edit")),
                       db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    c.archived_at = None; db.commit(); return campaign_dict(db, c)

def _launch_account(db, business_id, c, user):
    if not c.sending_account_id:
        default_acc = default_identity_account(db, business_id, "campaign", user.id)
        if default_acc:
            c.sending_account_id = default_acc.id
            c.email_identity_id = default_acc.email_identity_id
    if not c.sending_account_id: raise HTTPException(422, "Select a sending account first")
    account = get_or_404(db, SendingAccount, business_id, c.sending_account_id, "Sending account")
    error = campaign_account_error(db, business_id, user.id, account)
    if error: raise HTTPException(422, error)
    if not account.is_active: raise HTTPException(422, "Sending account is inactive")
    return account

@router.post(B + "/campaigns/{campaign_id}/send")
def send_campaign(business_id: str, campaign_id: str,
                  m: Membership = Depends(require_permission("email.send")),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Launch: snapshot the audience into campaign_recipients with computed
    scheduled_for times and queue the worker job. Idempotent per recipient."""
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    if c.archived_at: raise HTTPException(409, "Campaign is archived")
    if c.status not in {"draft", "scheduled"} or c.launched_at:
        raise HTTPException(409, f"Campaign is {c.status}")
    if not c.subject.strip(): raise HTTPException(422, "Add a subject before launching")
    if not (c.body_html.strip() or c.body_text.strip()):
        raise HTTPException(422, "Add email content before launching")
    account = _launch_account(db, business_id, c, user)
    at = now()
    result = snapshot_campaign(db, c, account, at=at,
                               account_cap_for_date=account_cap_for_date(account))
    if not result["total"]:
        db.rollback()
        raise HTTPException(422, "Audience is empty (after suppression/status filters)")
    c.launched_at = at
    first_due = db.query(func.min(CampaignRecipient.scheduled_for)).filter_by(
        campaign_id=c.id, status="pending").scalar()
    if first_due is not None and first_due.tzinfo is None:
        first_due = first_due.replace(tzinfo=timezone.utc)
    ensure_campaign_job(db, c, first_due or at)
    c.status = "scheduled" if first_due and first_due > at else "sending"
    audit(db, business_id=business_id, actor_id=user.id, action="email.campaign_queued", entity_type="email_campaign", entity_id=c.id,
          details={"recipients": result["created"], "send_mode": c.send_mode,
                   "audience_mode": c.audience_mode,
                   "breakdown": result["breakdown"]})
    db.commit()
    return {**campaign_dict(db, c), "queued_recipients": result["created"],
            "breakdown": result["breakdown"],
            "schedule": result.get("summary")}

@router.post(B + "/campaigns/{campaign_id}/pause")
def pause_campaign(business_id: str, campaign_id: str,
                   m: Membership = Depends(require_permission("email.send")),
                   user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    if c.status in {"scheduled", "sending"}:
        c.status = "paused"
        audit(db, business_id=business_id, actor_id=user.id,
              action="email.campaign_paused", entity_type="email_campaign",
              entity_id=c.id)
    db.commit(); return campaign_dict(db, c)

@router.post(B + "/campaigns/{campaign_id}/resume")
def resume_campaign(business_id: str, campaign_id: str,
                    m: Membership = Depends(require_permission("email.send")),
                    user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    if c.status != "paused":
        raise HTTPException(409, f"Campaign is {c.status}, not paused")
    remaining = db.query(CampaignRecipient).filter(
        CampaignRecipient.campaign_id == c.id,
        CampaignRecipient.status == "pending").count()
    if not remaining:
        raise HTTPException(409, "No remaining recipients to resume")
    next_due = db.query(func.min(CampaignRecipient.scheduled_for)).filter_by(
        campaign_id=c.id, status="pending").scalar()
    if next_due is not None and next_due.tzinfo is None:
        next_due = next_due.replace(tzinfo=timezone.utc)
    run_at = max(now(), next_due) if next_due else now()
    ensure_campaign_job(db, c, run_at)
    c.status = "scheduled" if run_at > now() else "sending"
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.campaign_resumed", entity_type="email_campaign",
          entity_id=c.id, details={"remaining": remaining})
    db.commit(); return campaign_dict(db, c)

@router.post(B + "/campaigns/{campaign_id}/cancel")
def cancel_campaign(business_id: str, campaign_id: str,
                    m: Membership = Depends(require_permission("email.send")),
                    user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    """Cancel remaining (pending) recipients; already-sent mail is kept."""
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    if c.status in {"sent", "cancelled"}:
        raise HTTPException(409, f"Campaign is already {c.status}")
    pending = db.query(CampaignRecipient).filter_by(
        campaign_id=c.id, status="pending").all()
    for r in pending:
        r.status = "cancelled"
        send = db.get(EmailSend, r.email_send_id) if r.email_send_id else None
        if send and send.status == "queued":
            send.status = "skipped_status"; send.error = "Campaign cancelled"
    c.status = "cancelled"
    job = db.query(EmailJob).filter_by(dedupe_key=f"job:campaign:{c.id}").first()
    if job: job.status = "done"
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.campaign_cancelled", entity_type="email_campaign",
          entity_id=c.id, details={"cancelled_recipients": len(pending)})
    db.commit()
    return {**campaign_dict(db, c), "cancelled_recipients": len(pending)}

@router.patch(B + "/campaigns/{campaign_id}/pace")
def patch_campaign_pace(business_id: str, campaign_id: str, body: PacePatchIn,
                        m: Membership = Depends(require_permission("email.send")),
                        user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    """Edit pace mid-send: recompute scheduled_for for unsent recipients
    only, honoring what already went out today."""
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    if c.status not in {"scheduled", "sending", "paused"} or not c.launched_at:
        raise HTTPException(409, "Pace can be edited on a launched campaign; "
                                 "edit the draft otherwise")
    plan = _plan_or_422(db, business_id, body)
    apply_plan(c, plan)
    account = db.get(SendingAccount, c.sending_account_id) \
        if c.sending_account_id else None
    pending = db.query(CampaignRecipient).filter_by(
        campaign_id=c.id, status="pending") \
        .order_by(CampaignRecipient.position, CampaignRecipient.id).all()
    at = now()
    first_capacity = None
    from datetime import date as _date
    from zoneinfo import ZoneInfo as _ZoneInfo
    start_future = plan["pace_start_date"] and _date.fromisoformat(
        plan["pace_start_date"]) > at.astimezone(
            _ZoneInfo(plan["pace_timezone"])).date()
    if plan["send_mode"] == "paced" and not start_future:
        day_start, day_end = local_day_bounds(plan["pace_timezone"], at)
        sent_today_campaign = db.query(EmailSend).filter(
            EmailSend.campaign_id == c.id,
            EmailSend.status.in_(["sent", "delivered"]),
            EmailSend.sent_at >= day_start, EmailSend.sent_at < day_end).count()
        cap_today = pace_cap_today(plan, at) or 0
        first_capacity = max(0, cap_today - sent_today_campaign)
        if account:
            first_capacity = min(first_capacity, max(
                0, effective_daily_cap(account, at) - sent_today(db, account.id, at)))
    times = compute_schedule(
        len(pending), plan, at=at,
        account_cap_for_date=account_cap_for_date(account) if account else None,
        first_day_capacity=first_capacity)
    for recipient, when in zip(pending, times):
        recipient.scheduled_for = when
        send = db.get(EmailSend, recipient.email_send_id) \
            if recipient.email_send_id else None
        if send: send.scheduled_for = when
    if c.status != "paused" and pending:
        ensure_campaign_job(db, c, min(times) if times else at)
        c.status = "scheduled" if times and min(times) > at else "sending"
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.campaign_pace_edited", entity_type="email_campaign",
          entity_id=c.id, details={"send_mode": plan["send_mode"],
                                   "pace_per_day": plan["pace_per_day"],
                                   "rescheduled": len(pending)})
    db.commit()
    summary = schedule_summary(len(pending), plan, at=at,
                               account_cap_for_date=account_cap_for_date(account)
                               if account else None,
                               first_day_capacity=first_capacity)
    return {**campaign_dict(db, c), "schedule": summary,
            "rescheduled": len(pending)}

@router.post(B + "/campaigns/{campaign_id}/test-send")
def campaign_test_send(business_id: str, campaign_id: str,
                       body: CampaignTestSendIn,
                       m: Membership = Depends(require_permission("email.send")),
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    account = _launch_account(db, business_id, c, user)
    if is_suppressed(db, business_id, str(body.to_email)):
        raise HTTPException(422, "Recipient is on the suppression list")
    rendered = render_email(db, business_id=business_id, subject=c.subject or "(test)",
                            body_html=c.body_html, body_text=c.body_text,
                            user=user, account=account, purpose="campaign",
                            seed="test", unsubscribe_placeholder=True)
    msg = build_message(account, str(body.to_email), rendered["subject"],
                        rendered["html"], rendered["text"])
    try:
        message_id = send_smtp(account, msg)
    except Exception as exc:
        log_system_event(db, level="error", source="email",
                         message=f"Campaign test send failed: {exc}", exc=exc,
                         business_id=business_id, user_id=user.id,
                         context={"campaign_id": c.id})
        db.commit()
        raise HTTPException(502, f"SMTP send failed: {str(exc)[:300]}")
    c.test_sent_at = now(); c.test_sent_to = str(body.to_email)
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.campaign_test_send", entity_type="email_campaign",
          entity_id=c.id, details={"to": str(body.to_email)})
    db.commit()
    return {"sent": True, "message_id": message_id,
            "test_sent_at": iso(c.test_sent_at), "test_sent_to": c.test_sent_to}

def _review_checklist(db, business_id, c, user) -> dict:
    items = []
    def add(key, label, status, detail, blocking=False):
        items.append({"key": key, "label": label, "status": status,
                      "detail": detail, "blocking": blocking})
    account = db.get(SendingAccount, c.sending_account_id) \
        if c.sending_account_id else None
    if not account:
        add("identity", "Sender identity", "error",
            "No sending identity selected", blocking=True)
    else:
        error = campaign_account_error(db, business_id, user.id, account)
        if error or not account.is_active:
            add("identity", "Sender identity", "error",
                error or "Sending identity is inactive", blocking=True)
        else:
            add("identity", "Sender identity", "ok",
                f"{account.from_name or account.name} <{account.from_email}>"
                + (f", reply-to {account.reply_to}" if account.reply_to else ""))
    resolved = _audience_or_422(db, business_id, audience_from_campaign(c))
    breakdown = resolved["breakdown"]
    launched_total = campaign_progress(db, c)["total"]
    audience_n = launched_total or breakdown["final"]
    add("audience", "Audience", "ok" if audience_n else "error",
        f"{audience_n} recipient(s), {c.audience_mode} audience; "
        f"{breakdown['suppressed'] + breakdown['suppressed_total'] - breakdown['suppressed']} suppressed, "
        f"{breakdown['unsubscribed']} unsubscribed, {breakdown['already_sent']} already sent, "
        f"{breakdown['duplicates_removed'] + breakdown['duplicate_email']} duplicates removed",
        blocking=not audience_n)
    plan = plan_from_campaign(c)
    summary = schedule_summary(
        audience_n, plan,
        account_cap_for_date=account_cap_for_date(account) if account else None)
    if plan["send_mode"] == "paced":
        detail = (f"Paced {plan['pace_per_day']}/day from "
                  f"{plan['pace_start_date'] or 'today'} {plan['pace_time']} "
                  f"{plan['pace_timezone']}"
                  + (", weekdays only" if plan["pace_weekdays_only"] else "")
                  + (f", spread over {plan['pace_spread_hours']}h"
                     if plan["pace_spread_hours"] else ", burst")
                  + f"; {summary['sending_days']} sending day(s), finishes "
                    f"{summary['finish_date']}")
        if account and effective_daily_cap(account) < (plan["pace_per_day"] or 0):
            detail += (f". Account cap {effective_daily_cap(account)}/day is lower "
                       "and wins")
        add("pace", "Sending pace", "ok", detail)
    elif plan["send_mode"] == "scheduled":
        add("pace", "Sending pace", "ok", f"Scheduled for {iso(plan['scheduled_at'])}")
    else:
        add("pace", "Sending pace", "ok", "Send immediately at launch"
            + (f" (account cap {effective_daily_cap(account)}/day still applies)"
               if account else ""))
    add("subject", "Subject & preheader",
        "ok" if c.subject.strip() else "error",
        f"\"{c.subject}\"" + (f" · preheader \"{c.preheader}\"" if c.preheader
                              else " · no preheader"),
        blocking=not c.subject.strip())
    warnings = []
    if c.design_json:
        try:
            design = validate_design(json.loads(c.design_json))
            warnings = design_checks(design, c.body_html, c.subject)["warnings"]
        except Exception:
            warnings = subject_checks(c.subject)
    else:
        warnings = subject_checks(c.subject)
        for match in re.finditer(r'<img[^>]+>', c.body_html or "", re.I):
            if "alt=" not in match.group(0).lower():
                warnings.append({"level": "warning", "code": "image_alt",
                                 "message": "An image is missing alt text"})
        for match in re.finditer(r'href="([^"]*)"', c.body_html or ""):
            if match.group(1) in {"", "#"} or "example.com" in match.group(1):
                warnings.append({"level": "warning", "code": "link_placeholder",
                                 "message": f"Placeholder link: {match.group(1) or '(empty)'}"})
    spam = [w for w in warnings if "spam" in w["code"] or "caps" in w["code"]
            or "exclamation" in w["code"]]
    links = [w for w in warnings if w["code"].startswith("link")]
    images = [w for w in warnings if "image" in w["code"] or "contrast" in w["code"]]
    other = [w for w in warnings if w not in spam + links + images]
    add("spam", "Spam & subject checks", "warning" if spam else "ok",
        "; ".join(w["message"] for w in spam) or "No spam-trigger warnings")
    add("links", "Links", "warning" if links else "ok",
        "; ".join(w["message"] for w in links) or "All links look valid")
    add("images", "Images", "warning" if images else "ok",
        "; ".join(w["message"] for w in images) or "Images have alt text")
    if other:
        add("content", "Content checks", "warning",
            "; ".join(w["message"] for w in other))
    add("body", "Email content",
        "ok" if (c.body_html.strip() or c.body_text.strip()) else "error",
        "Block-editor design" if c.design_json else "HTML/text content",
        blocking=not (c.body_html.strip() or c.body_text.strip()))
    add("test", "Test email", "ok" if c.test_sent_at else "warning",
        f"Sent to {c.test_sent_to} at {iso(c.test_sent_at)}" if c.test_sent_at
        else "No test email sent for this campaign yet")
    dns_detail, dns_status = "No sending domain record to check", "warning"
    if account and "@" in account.from_email:
        domain = account.from_email.split("@")[-1].lower()
        row = db.query(SendingDomain).filter_by(business_id=business_id,
                                                domain=domain).first()
        if row:
            dns_detail = (f"{domain}: SPF {row.spf_status}, DKIM {row.dkim_status}, "
                          f"DMARC {row.dmarc_status}"
                          + (f" (checked {iso(row.last_checked_at)})"
                             if row.last_checked_at else " (never checked)"))
            dns_status = "ok" if {row.spf_status, row.dkim_status,
                                  row.dmarc_status} == {"ok"} else "warning"
        else:
            dns_detail = (f"No DNS record saved for {domain} — check SPF/DKIM/DMARC "
                          "in Settings → Email or Email → Domains")
    add("dns", "DNS (SPF/DKIM/DMARC)", dns_status, dns_detail)
    return {"items": items, "warnings": warnings, "breakdown": breakdown,
            "audience_count": audience_n, "schedule": summary,
            "ready": not any(i["blocking"] and i["status"] == "error" for i in items),
            "campaign": campaign_dict(db, c)}

@router.get(B + "/campaigns/{campaign_id}/review")
def campaign_review(business_id: str, campaign_id: str,
                    m: Membership = Depends(require_permission("email.view")),
                    user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    return _review_checklist(db, business_id, c, user)

@router.get(B + "/campaigns/{campaign_id}/report")
def campaign_report(business_id: str, campaign_id: str,
                    m: Membership = Depends(require_permission("email.view")),
                    db: Session = Depends(get_db)):
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    data = campaign_dict(db, c)
    stats = data["stats"]
    sends = db.query(EmailSend).filter_by(campaign_id=c.id).all()
    plan = plan_from_campaign(c)
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(plan["pace_timezone"])
    per_day: dict[str, dict] = {}
    for send in sends:
        if not send.sent_at:
            continue
        day = (send.sent_at if send.sent_at.tzinfo
               else send.sent_at.replace(tzinfo=timezone.utc)).astimezone(tz).date().isoformat()
        bucket = per_day.setdefault(day, {"date": day, "sent": 0, "delivered": 0,
                                          "opened": 0, "clicked": 0, "bounced": 0})
        bucket["sent"] += 1
        bucket["delivered"] += 1 if send.status == "delivered" else 0
        bucket["opened"] += 1 if send.opened_count else 0
        bucket["clicked"] += 1 if send.clicked_count else 0
        bucket["bounced"] += 1 if send.status == "bounced" else 0
    events = db.query(EmailEvent).filter_by(campaign_id=c.id).all()
    links: dict[str, dict] = {}
    devices: dict[str, int] = {}
    clients: dict[str, int] = {}
    for event in events:
        if event.event_type == "click" and event.url:
            entry = links.setdefault(event.url, {"url": event.url, "clicks": 0,
                                                 "recipients": set()})
            entry["clicks"] += 1
            entry["recipients"].add(event.email_send_id)
        devices[event.device] = devices.get(event.device, 0) + 1
        clients[event.client] = clients.get(event.client, 0) + 1
    top_links = sorted(({"url": v["url"], "clicks": v["clicks"],
                         "unique_recipients": len(v["recipients"])}
                        for v in links.values()),
                       key=lambda x: -x["clicks"])[:20]
    funnel = [{"stage": "Audience", "count": data["audience_count"]},
              {"stage": "Sent", "count": stats["sent"]},
              {"stage": "Delivered", "count": stats["delivered"]},
              {"stage": "Opened", "count": stats["opened"]},
              {"stage": "Clicked", "count": stats["clicked"]}]
    failures = [{"email": r.email, "error": r.last_error,
                 "scheduled_for": iso(r.scheduled_for)}
                for r in db.query(CampaignRecipient).filter_by(
                    campaign_id=c.id, status="failed")
                .order_by(CampaignRecipient.position).limit(50).all()]
    return {"campaign": data, "stats": stats, "progress": data["progress"],
            "funnel": funnel,
            "per_day": [per_day[d] for d in sorted(per_day)],
            "top_links": top_links,
            "devices": [{"device": k, "count": v} for k, v in
                        sorted(devices.items(), key=lambda x: -x[1])],
            "clients": [{"client": k, "count": v} for k, v in
                        sorted(clients.items(), key=lambda x: -x[1])],
            "device_client_available": bool(events),
            "failures": failures}

@router.get(B + "/campaigns/{campaign_id}/recipients")
def campaign_recipients(business_id: str, campaign_id: str,
                        page: int = Query(default=1, ge=1),
                        page_size: int = Query(default=25),
                        status: str | None = None, search: str | None = None,
                        m: Membership = Depends(require_permission("email.view")),
                        db: Session = Depends(get_db)):
    from ..pagination import envelope, page_params, paginate_query
    page, page_size = page_params(page, page_size)
    c = get_or_404(db, EmailCampaign, business_id, campaign_id, "Campaign")
    q = db.query(CampaignRecipient).filter_by(campaign_id=c.id)
    if status:
        q = q.filter(CampaignRecipient.status == status)
    if search:
        like = f"%{search.strip().lower()}%"
        q = q.filter(or_(func.lower(CampaignRecipient.email).like(like),
                         func.lower(CampaignRecipient.name).like(like)))
    q = q.order_by(CampaignRecipient.position, CampaignRecipient.id)
    rows, total = paginate_query(q, page, page_size)
    send_ids = [r.email_send_id for r in rows if r.email_send_id]
    sends = {s.id: s for s in db.query(EmailSend)
             .filter(EmailSend.id.in_(send_ids)).all()} if send_ids else {}
    items = []
    for r in rows:
        send = sends.get(r.email_send_id)
        items.append({
            "id": r.id, "email": r.email, "name": r.name, "status": r.status,
            "contact_business_id": r.contact_business_id,
            "scheduled_for": iso(r.scheduled_for), "sent_at": iso(r.sent_at),
            "variant": r.variant, "attempts": r.attempts,
            "last_error": r.last_error,
            "opened_count": send.opened_count if send else 0,
            "clicked_count": send.clicked_count if send else 0,
            "first_opened_at": iso(send.first_opened_at) if send else None,
            "first_clicked_at": iso(send.first_clicked_at) if send else None,
            "replied_at": iso(send.replied_at) if send else None})
    return envelope(items, total, page, page_size)

def _snapshot_sequence(db, business_id, s, user_id):
    db.flush()
    designs = [st.design_json for st in sorted(s.steps, key=lambda x: x.sort_order)]
    if any(designs):
        snapshot_design(db, business_id=business_id, entity_type="sequence",
                        entity_id=s.id, subject=s.name,
                        design_json=json.dumps(designs),
                        body_html="", body_text="", user_id=user_id)

# ---------------- sequences ----------------
@router.get(B + "/sequences")
def list_sequences(business_id: str, m: Membership = Depends(require_permission("email.view")),
                   db: Session = Depends(get_db)):
    rows = db.query(EmailSequence).filter_by(business_id=business_id).filter(
        EmailSequence.deleted_at.is_(None)).order_by(EmailSequence.created_at.desc()).all()
    return [sequence_dict(db, s) for s in rows]

def _apply_sequence(db, s: EmailSequence, body: SequenceIn, user_id=None):
    account_ids = list(body.sending_account_ids)
    if not account_ids and user_id:
        default_acc = default_identity_account(db, s.business_id, "campaign", user_id)
        if default_acc:
            account_ids = [default_acc.id]
    for aid in account_ids:
        acc = get_or_404(db, SendingAccount, s.business_id, aid, "Sending account")
        if user_id:
            error = campaign_account_error(db, s.business_id, user_id, acc)
            if error: raise HTTPException(422, error)
    s.name = body.name
    s.sending_account_ids = json.dumps(account_ids)
    s.window_start_hour, s.window_end_hour = body.window_start_hour, body.window_end_hour
    s.window_timezone = body.window_timezone
    s.window_weekdays = json.dumps(body.window_weekdays)
    s.daily_cap = body.daily_cap
    s.stop_on_reply, s.stop_on_bounce = body.stop_on_reply, body.stop_on_bounce
    s.stop_on_unsubscribe, s.exclude_customers = body.stop_on_unsubscribe, body.exclude_customers
    s.track_opens, s.track_clicks = body.track_opens, body.track_clicks
    if body.steps:
        for old in list(s.steps): db.delete(old)
        db.flush()
        for i, st in enumerate(body.steps):
            design_json = design_json_b = preheader = None
            body_html, body_text = sanitize_html(st.body_html), st.body_text
            body_html_b = sanitize_html(st.body_html_b) if st.body_html_b else None
            body_text_b = st.body_text_b
            if st.design_json:
                design_json, body_html, body_text, preheader = _compiled(st.design_json)
            if st.design_json_b:
                design_json_b, body_html_b, body_text_b, _ = _compiled(st.design_json_b)
            db.add(SequenceStep(business_id=s.business_id, sequence_id=s.id, sort_order=i,
                                delay_days=st.delay_days, delay_hours=st.delay_hours,
                                subject=st.subject, body_html=body_html,
                                body_text=body_text, subject_b=st.subject_b,
                                body_html_b=body_html_b,
                                body_text_b=body_text_b, ab_split_percent=st.ab_split_percent,
                                design_json=design_json, design_json_b=design_json_b,
                                preheader=st.preheader or preheader))

@router.post(B + "/sequences", status_code=201)
def create_sequence(business_id: str, body: SequenceIn,
                    m: Membership = Depends(require_permission("email.edit")),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = EmailSequence(business_id=business_id, name=body.name, created_by_user_id=user.id)
    db.add(s); db.flush(); _apply_sequence(db, s, body, user.id)
    _snapshot_sequence(db, business_id, s, user.id)
    db.commit(); db.refresh(s)
    return sequence_dict(db, s)

@router.patch(B + "/sequences/{sequence_id}")
def patch_sequence(business_id: str, sequence_id: str, body: SequenceIn,
                   m: Membership = Depends(require_permission("email.edit")),
                   user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    s = get_or_404(db, EmailSequence, business_id, sequence_id, "Sequence")
    _apply_sequence(db, s, body, user.id)
    _snapshot_sequence(db, business_id, s, user.id)
    db.commit(); db.refresh(s)
    return sequence_dict(db, s)

@router.post(B + "/sequences/{sequence_id}/status")
def sequence_status(business_id: str, sequence_id: str, body: dict,
                    m: Membership = Depends(require_permission("email.send")),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = get_or_404(db, EmailSequence, business_id, sequence_id, "Sequence")
    status = body.get("status")
    if status not in {"draft", "active", "paused", "archived"}:
        raise HTTPException(422, "Invalid status")
    if status == "active":
        if not s.steps: raise HTTPException(422, "Add at least one step before activating")
        if not json.loads(s.sending_account_ids or "[]"):
            default_acc = default_identity_account(db, business_id, "campaign", user.id)
            if default_acc:
                s.sending_account_ids = json.dumps([default_acc.id])
        if not json.loads(s.sending_account_ids or "[]"):
            raise HTTPException(422, "Select at least one sending account")
        for aid in json.loads(s.sending_account_ids or "[]"):
            acc = get_or_404(db, SendingAccount, business_id, aid, "Sending account")
            error = campaign_account_error(db, business_id, user.id, acc)
            if error: raise HTTPException(422, error)
    s.status = status
    audit(db, business_id=business_id, actor_id=user.id, action="email.sequence_status", entity_type="email_sequence", entity_id=s.id, details={"status": status})
    db.commit(); return sequence_dict(db, s)

@router.delete(B + "/sequences/{sequence_id}")
def delete_sequence(business_id: str, sequence_id: str,
                    m: Membership = Depends(require_permission("email.edit")),
                    db: Session = Depends(get_db)):
    s = get_or_404(db, EmailSequence, business_id, sequence_id, "Sequence")
    s.deleted_at = now(); s.status = "archived"; db.commit(); return {"deleted": True}

@router.post(B + "/sequences/{sequence_id}/enroll")
def enroll(business_id: str, sequence_id: str, body: EnrollIn,
           m: Membership = Depends(require_permission("email.send")),
           user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = get_or_404(db, EmailSequence, business_id, sequence_id, "Sequence")
    if s.status != "active": raise HTTPException(409, "Activate the sequence before enrolling")
    if body.list_id:
        candidates = resolve_audience(db, business_id, "list", body.list_id, subscribed_only=False)
    elif body.tag_id:
        candidates = resolve_audience(db, business_id, "tag", body.tag_id, subscribed_only=False)
    elif body.segment_id:
        candidates = resolve_audience(db, business_id, "segment", body.segment_id, subscribed_only=False)
    else:
        candidates = []
        for cb_id in body.contact_business_ids:
            cb = db.query(ContactBusiness).filter_by(id=cb_id, business_id=business_id).filter(
                ContactBusiness.deleted_at.is_(None)).first()
            if cb and cb.contact.email and cb.email_status not in BAD_EMAIL_STATUSES \
                    and not is_suppressed(db, business_id, cb.contact.email):
                candidates.append(cb)
    steps = sorted(s.steps, key=lambda x: x.sort_order)
    already = {r[0] for r in db.query(SequenceEnrollment.contact_business_id)
               .filter_by(sequence_id=s.id).all()}
    enrolled = skipped_customer = skipped_existing = 0
    for cb in candidates:
        if s.exclude_customers and cb.lifecycle_stage == "customer":
            skipped_customer += 1; continue
        if cb.id in already:
            skipped_existing += 1; continue
        already.add(cb.id)
        first = steps[0]
        next_at = now() + timedelta(days=first.delay_days, hours=first.delay_hours)
        enr = SequenceEnrollment(id=str(uuid.uuid4()), business_id=business_id,
                                 sequence_id=s.id, contact_business_id=cb.id,
                                 next_send_at=next_at)
        db.add(enr)
        db.add(EmailJob(business_id=business_id, job_type="sequence_step",
                        payload=json.dumps({"enrollment_id": enr.id}),
                        dedupe_key=f"job:seq:{s.id}:enr:{enr.id}:step:0", run_at=next_at))
        db.add(TimelineEvent(business_id=business_id, contact_business_id=cb.id,
                             actor_user_id=user.id, event_type="email",
                             title=f"Enrolled in sequence: {s.name}"))
        enrolled += 1
    audit(db, business_id=business_id, actor_id=user.id, action="email.sequence_enroll", entity_type="email_sequence", entity_id=s.id,
          details={"enrolled": enrolled})
    db.commit()
    return {"enrolled": enrolled, "skipped_customers": skipped_customer,
            "skipped_existing": skipped_existing, "candidates": len(candidates)}

@router.get(B + "/sequences/{sequence_id}/enrollments")
def list_enrollments(business_id: str, sequence_id: str,
                     m: Membership = Depends(require_permission("email.view")),
                     db: Session = Depends(get_db)):
    get_or_404(db, EmailSequence, business_id, sequence_id, "Sequence")
    rows = db.query(SequenceEnrollment).filter_by(business_id=business_id,
                                                  sequence_id=sequence_id).all()
    out = []
    for e in rows:
        cb = db.get(ContactBusiness, e.contact_business_id)
        out.append({"id": e.id, "contact_business_id": e.contact_business_id,
                    "name": f"{cb.contact.first_name} {cb.contact.last_name}".strip() if cb else None,
                    "email": cb.contact.email if cb else None, "status": e.status,
                    "current_step_order": e.current_step_order,
                    "next_send_at": iso(e.next_send_at), "stopped_reason": e.stopped_reason})
    return out

@router.post(B + "/sequences/{sequence_id}/enrollments/{enrollment_id}/stop")
def stop_enrollment(business_id: str, sequence_id: str, enrollment_id: str,
                    m: Membership = Depends(require_permission("email.send")),
                    db: Session = Depends(get_db)):
    e = db.query(SequenceEnrollment).filter_by(id=enrollment_id, business_id=business_id,
                                               sequence_id=sequence_id).first()
    if not e: raise HTTPException(404, "Enrollment not found")
    e.status = "stopped"; e.stopped_reason = "manual"; e.next_send_at = None
    db.commit(); return {"stopped": True}

# ---------------- suppression ----------------
@router.get(B + "/suppressions")
def list_suppressions(business_id: str, m: Membership = Depends(require_permission("email.view")),
                      db: Session = Depends(get_db)):
    rows = db.query(Suppression).filter_by(business_id=business_id).order_by(
        Suppression.created_at.desc()).limit(500).all()
    return [{"id": r.id, "email": r.email, "reason": r.reason, "details": r.details,
             "contact_business_id": r.contact_business_id, "created_at": iso(r.created_at)}
            for r in rows]

@router.post(B + "/suppressions", status_code=201)
def add_suppression(business_id: str, body: SuppressionIn,
                    m: Membership = Depends(require_permission("email.edit")),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.reason not in {"unsubscribe", "bounce", "complaint", "manual"}:
        raise HTTPException(422, "Invalid reason")
    email = str(body.email).lower()
    cb = next((r for r in db.query(ContactBusiness).filter_by(business_id=business_id).all()
               if r.contact.email and r.contact.email.lower() == email), None)
    row = suppress(db, business_id, email, body.reason, cb, body.details)
    audit(db, business_id=business_id, actor_id=user.id, action="email.suppression_added", entity_type="suppression", entity_id=row.id,
          details={"reason": body.reason})
    db.commit()
    return {"id": row.id, "email": row.email, "reason": row.reason}

@router.delete(B + "/suppressions/{suppression_id}")
def remove_suppression(business_id: str, suppression_id: str,
                       m: Membership = Depends(require_permission("email.edit")),
                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.query(Suppression).filter_by(id=suppression_id, business_id=business_id).first()
    if not row: raise HTTPException(404, "Suppression not found")
    if row.reason in {"unsubscribe", "complaint"}:
        raise HTTPException(409, "Unsubscribe/complaint suppressions cannot be removed here")
    cb = db.get(ContactBusiness, row.contact_business_id) if row.contact_business_id else None
    db.delete(row)
    if cb and cb.email_status in {"suppressed", "bounced"}: cb.email_status = "subscribed"
    audit(db, business_id=business_id, actor_id=user.id, action="email.suppression_removed", entity_type="suppression", entity_id=suppression_id)
    db.commit(); return {"deleted": True}

@router.get("/api/v1/businesses/{business_id}/contacts/{cb_id}/email-status")
def contact_email_status(business_id: str, cb_id: str,
                         m: Membership = Depends(require_permission("contacts.view")),
                         db: Session = Depends(get_db)):
    cb = db.query(ContactBusiness).filter_by(id=cb_id, business_id=business_id).first()
    if not cb: raise HTTPException(404, "Contact not found")
    sup = is_suppressed(db, business_id, cb.contact.email) if cb.contact.email else None
    return {"email": cb.contact.email, "email_status": cb.email_status,
            "suppressed": bool(sup), "suppression_reason": sup.reason if sup else None,
            "can_manage": has_permission(m.role, "email.edit")}

@router.post("/api/v1/businesses/{business_id}/contacts/{cb_id}/email-suppression")
def contact_suppression(business_id: str, cb_id: str, body: ContactSuppressionIn,
                        m: Membership = Depends(require_permission("email.edit")),
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    cb = db.query(ContactBusiness).filter_by(id=cb_id, business_id=business_id).first()
    if not cb or not cb.contact.email: raise HTTPException(404, "Contact not found")
    if body.action == "suppress":
        suppress(db, business_id, cb.contact.email, "manual", cb)
    elif body.action == "unsuppress":
        row = is_suppressed(db, business_id, cb.contact.email)
        if row and row.reason in {"unsubscribe", "complaint"}:
            raise HTTPException(409, "Cannot unsuppress unsubscribe/complaint")
        if row: db.delete(row)
        if cb.email_status in {"suppressed", "bounced"}: cb.email_status = "subscribed"
    else:
        raise HTTPException(422, "Invalid action")
    audit(db, business_id=business_id, actor_id=user.id, action=f"email.contact_{body.action}", entity_type="contact", entity_id=cb.id)
    db.commit()
    return contact_email_status(business_id, cb_id, m, db)

# ---------------- queue + analytics ----------------
@router.post(B + "/process-queue")
def process_queue(business_id: str, m: Membership = Depends(require_permission("email.send")),
                  db: Session = Depends(get_db)):
    # Worker normally does this; manual trigger for local/dev + tests.
    results = process_due_jobs(db, limit=100)
    mine = [r for r in results]
    return {"processed": len(mine), "results": mine, "queue": queue_stats(db, business_id)}

@router.get(B + "/queue")
def get_queue(business_id: str, m: Membership = Depends(require_permission("email.view")),
              db: Session = Depends(get_db)):
    jobs = db.query(EmailJob).filter_by(business_id=business_id).order_by(
        EmailJob.created_at.desc()).limit(50).all()
    return {"stats": queue_stats(db, business_id),
            "jobs": [{"id": j.id, "type": j.job_type, "status": j.status,
                      "run_at": iso(j.run_at), "attempts": j.attempts,
                      "last_error": j.last_error} for j in jobs]}

@router.get(B + "/analytics")
def analytics(business_id: str, m: Membership = Depends(require_permission("email.view")),
              db: Session = Depends(get_db)):
    sends = db.query(EmailSend).filter_by(business_id=business_id).all()
    def agg(rows):
        sent = sum(1 for r in rows if r.status in {"sent", "delivered"})
        return {"sent": sent,
                "delivered": sum(1 for r in rows if r.status == "delivered"),
                "opened": sum(1 for r in rows if r.opened_count),
                "clicked": sum(1 for r in rows if r.clicked_count),
                "replied": sum(1 for r in rows if r.replied_at),
                "bounced": sum(1 for r in rows if r.status == "bounced"),
                "complained": sum(1 for r in rows if r.status == "complained"),
                "failed": sum(1 for r in rows if r.status == "failed"),
                "skipped": sum(1 for r in rows if r.status.startswith("skipped")),
                "open_rate": round(100 * sum(1 for r in rows if r.opened_count) / sent, 1) if sent else 0,
                "click_rate": round(100 * sum(1 for r in rows if r.clicked_count) / sent, 1) if sent else 0}
    campaigns = db.query(EmailCampaign).filter_by(business_id=business_id).filter(
        EmailCampaign.deleted_at.is_(None)).all()
    sequences = db.query(EmailSequence).filter_by(business_id=business_id).filter(
        EmailSequence.deleted_at.is_(None)).all()
    accounts = db.query(SendingAccount).filter_by(business_id=business_id).filter(
        SendingAccount.deleted_at.is_(None)).all()
    return {"totals": agg(sends),
            "unsubscribed": db.query(Suppression).filter_by(
                business_id=business_id, reason="unsubscribe").count(),
            "campaigns": [{"id": c.id, "name": c.name, "status": c.status,
                           **agg([s for s in sends if s.campaign_id == c.id])} for c in campaigns],
            "sequences": [{"id": s.id, "name": s.name, "status": s.status,
                           **agg([x for x in sends if x.sequence_id == s.id])} for s in sequences],
            "accounts": [{"id": a.id, "name": a.name, "from_email": a.from_email,
                          "sent_today": sent_today(db, a.id),
                          "effective_daily_cap": effective_daily_cap(a),
                          **agg([x for x in sends if x.sending_account_id == a.id])} for a in accounts],
            "queue": queue_stats(db, business_id)}

# ---------------- public: tracking / unsubscribe / webhooks ----------------
GIF = bytes.fromhex("47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b")

def _record_event(db, send, event_type, request=None, url=None):
    ua = request.headers.get("user-agent") if request is not None else None
    device, client = parse_user_agent(ua)
    db.add(EmailEvent(business_id=send.business_id, campaign_id=send.campaign_id,
                      email_send_id=send.id,
                      contact_business_id=send.contact_business_id,
                      event_type=event_type, url=(url or "")[:2000] or None,
                      user_agent=(ua or "")[:500] or None,
                      device=device, client=client))

@router.get("/api/v1/public/email/open/{token}.gif")
def track_open(token: str, request: Request, db: Session = Depends(get_db)):
    send_id = parse_tracking_token(token)
    if send_id:
        send = db.get(EmailSend, send_id)
        if send:
            first = not send.opened_count
            send.opened_count += 1
            send.first_opened_at = send.first_opened_at or now()
            _record_event(db, send, "open", request)
            if first:
                emit_event(db, send.business_id, "email_opened",
                           {"contact_business_id": send.contact_business_id,
                            "email_send_id": send.id, "campaign_id": send.campaign_id,
                            "sequence_id": send.sequence_id},
                           event_key=f"email_opened:{send.id}")
            db.commit()
    return Response(GIF, media_type="image/gif", headers={"Cache-Control": "no-store"})

@router.get("/api/v1/public/email/click/{token}")
def track_click(token: str, request: Request, db: Session = Depends(get_db)):
    parsed = parse_click_token(token)
    if not parsed: raise HTTPException(404, "Invalid link")
    send_id, url = parsed
    if not re.match(r"^https?://", url): raise HTTPException(400, "Invalid destination")
    send = db.get(EmailSend, send_id)
    if send:
        first_click = not send.clicked_count
        send.clicked_count += 1
        send.first_clicked_at = send.first_clicked_at or now()
        _record_event(db, send, "click", request, url)
        if not send.opened_count:
            send.opened_count = 1; send.first_opened_at = send.first_clicked_at
        if first_click:
            emit_event(db, send.business_id, "email_clicked",
                       {"contact_business_id": send.contact_business_id,
                        "email_send_id": send.id, "campaign_id": send.campaign_id,
                        "sequence_id": send.sequence_id},
                       event_key=f"email_clicked:{send.id}")
        db.commit()
    return Response(status_code=302, headers={"Location": url, "Cache-Control": "no-store"})

def _do_unsubscribe(db, token: str):
    parsed = parse_unsubscribe_token(token)
    if not parsed: raise HTTPException(404, "Invalid unsubscribe link")
    business_id, cb_id, email = parsed
    cb = db.get(ContactBusiness, cb_id) if cb_id != "-" else None
    if cb and cb.business_id != business_id: cb = None
    latest = db.query(EmailSend).filter(
        EmailSend.business_id == business_id,
        EmailSend.campaign_id.isnot(None),
        func.lower(EmailSend.to_email) == email.lower(),
        EmailSend.status.in_(["sent", "delivered"])).order_by(
            EmailSend.sent_at.desc()).first()
    suppress(db, business_id, email, "unsubscribe", cb,
             campaign_id=latest.campaign_id if latest else None)
    if cb:
        db.add(TimelineEvent(business_id=business_id, contact_business_id=cb.id,
                             event_type="email", title="Unsubscribed from email"))
    emit_event(db, business_id, "email_unsubscribed",
               {"contact_business_id": cb.id if cb else None},
               event_key=f"email_unsubscribed:{business_id}:{email}")
    db.commit()
    biz = db.get(Business, business_id)
    return biz.name if biz else "this sender"

@router.get("/api/v1/public/email/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe_page(token: str, db: Session = Depends(get_db)):
    parsed = parse_unsubscribe_token(token)
    if not parsed: raise HTTPException(404, "Invalid unsubscribe link")
    biz = db.get(Business, parsed[0])
    name = biz.name if biz else "this sender"
    return (f"<html><body style='font-family:sans-serif;max-width:480px;margin:60px auto'>"
            f"<h2>Unsubscribe from {name}?</h2><p>{parsed[2]}</p>"
            f"<form method='post'><button style='background:#00B14F;color:#fff;border:0;"
            f"padding:12px 24px;border-radius:999px;font-weight:600'>Confirm unsubscribe</button>"
            f"</form></body></html>")

@router.post("/api/v1/public/email/unsubscribe/{token}", response_class=HTMLResponse)
def unsubscribe_confirm(token: str, db: Session = Depends(get_db)):
    name = _do_unsubscribe(db, token)
    return (f"<html><body style='font-family:sans-serif;max-width:480px;margin:60px auto'>"
            f"<h2>You're unsubscribed</h2><p>You will no longer receive email from {name}.</p>"
            f"</body></html>")

@router.post("/api/v1/public/email/webhooks/{business_id}")
async def email_webhook(business_id: str, request: Request,
                        x_webhook_secret: str | None = Header(default=None),
                        db: Session = Depends(get_db)):
    secret = get_settings().email_webhook_secret
    if not secret: raise HTTPException(503, "Webhook secret not configured")
    if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, secret):
        raise HTTPException(401, "Invalid webhook secret")
    if not db.get(Business, business_id): raise HTTPException(404, "Business not found")
    body = await request.json()
    event_type = str(body.get("type") or body.get("event") or "").lower()
    email = str(body.get("email") or "").lower()
    message_id = body.get("message_id")
    send = None
    if message_id:
        send = db.query(EmailSend).filter_by(business_id=business_id, message_id=message_id).first()
    if not send and email:
        send = db.query(EmailSend).filter_by(business_id=business_id, to_email=email).order_by(
            EmailSend.created_at.desc()).first()
    cb = db.get(ContactBusiness, send.contact_business_id) if send and send.contact_business_id else None
    if not email and send: email = send.to_email
    if event_type in {"bounce", "bounced", "hard_bounce"}:
        if send: send.status = "bounced"; send.bounced_at = now()
        if email: suppress(db, business_id, email, "bounce", cb, str(body.get("reason") or "")[:300],
                           campaign_id=send.campaign_id if send else None)
        log_warning(db, source="email", message="Email bounce received",
                    business_id=business_id,
                    context={"reason": str(body.get("reason") or "")[:300],
                             "send_id": send.id if send else None})
    elif event_type in {"complaint", "complained", "spam"}:
        if send: send.status = "complained"
        if email: suppress(db, business_id, email, "complaint", cb,
                           campaign_id=send.campaign_id if send else None)
        log_warning(db, source="email", message="Email complaint received",
                    business_id=business_id,
                    context={"send_id": send.id if send else None})
    elif event_type in {"delivered", "delivery"}:
        if send and send.status == "sent":
            send.status = "delivered"; send.delivered_at = now()
    elif event_type in {"unsubscribe", "unsubscribed"}:
        if email: suppress(db, business_id, email, "unsubscribe", cb,
                           campaign_id=send.campaign_id if send else None)
    else:
        raise HTTPException(422, "Unknown event type")
    if send and send.campaign_id:
        recipient = db.query(CampaignRecipient).filter_by(
            campaign_id=send.campaign_id, email_send_id=send.id).first()
        if recipient and send.status in {"delivered", "bounced", "complained"}:
            recipient.status = send.status
    if event_type in {"bounce", "bounced", "hard_bounce"}:
        emit_event(db, business_id, "email_bounced",
                   {"contact_business_id": cb.id if cb else None,
                    "email_send_id": send.id if send else None},
                   event_key=f"email_bounced:{send.id if send else email}")
    elif event_type in {"unsubscribe", "unsubscribed"}:
        emit_event(db, business_id, "email_unsubscribed",
                   {"contact_business_id": cb.id if cb else None},
                   event_key=f"email_unsubscribed:{business_id}:{email}")
    db.commit()
    return {"ok": True, "type": event_type}
