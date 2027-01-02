"""Phase 8: unified inbox + reply sync.

Mailboxes (IMAP), conversations/threads, reply/compose (Phase 7 sending
accounts), one-click actions, notifications, inbound webhook. All
business-scoped and permission-checked; inbound HTML sanitized in
inbox_service; mailbox passwords Fernet-encrypted, never returned.
"""
import base64, hashlib, hmac, json, re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import and_, case, exists, func, or_
from sqlalchemy.orm import joinedload
from collections import defaultdict
from sqlalchemy.orm import Session

from .. import ai_service
from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..email_service import (encrypt_secret, is_suppressed, now, render_email,
                             send_smtp, suppress)
from ..inbox_service import (CLASSIFICATIONS, normalize_subject, parse_raw_email,
                             process_inbound, send_outbound_message, sync_mailbox)
from ..models import (Business, Company, Contact, ContactBusiness, ContactList,
                      ContactListMember, ContactTag, Conversation,
                      ConversationUserState, Deal, EmailIdentityAssignment,
                      DealActivity, EmailJob, EmailSequence, ExitReason,
                      InboxMessage, InboxSenderRule, InboxSettings, Mailbox,
                      Membership, Note, Notification,
                      Pipeline, PipelineStage, Product, SendingAccount,
                      SequenceEnrollment, Tag, TimelineEvent, User)
from ..permissions import has_permission
from ..email_connections_service import (can_access_conversation,
                                         can_access_mailbox,
                                         ensure_identity_for_mailbox,
                                         inbox_account_error, route_inbound_by_to)
from ..email_service import default_identity_account, validate_email_host
from .contacts import _like_pattern, check_company, check_owner, get_cb
from ..inbox_segmentation import (CATEGORIES, CATEGORY_LABELS, VIEWS,
                                  apply_auto_star, apply_category,
                                  auto_star_config,
                                  get_settings as inbox_settings_row,
                                  mailbox_color, segment_conversation,
                                  set_star)
from ..pagination import envelope, page_params, paginate_query
from .deals import (DealIn, ExitIn, LineItemIn, MoveIn, apply_exit,
                    create_deal, get_pipeline, get_stage, move_deal,
                    serialize_deal, serialize_pipeline, serialize_product)

router = APIRouter(tags=["inbox"])
B = "/api/v1/businesses/{business_id}/inbox"


def iso(v):
    if not v:
        return None
    return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()


def aware(v):
    if v is None:
        return None
    return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


# ---------------- schemas ----------------
class MailboxIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    email_address: EmailStr
    imap_host: str = Field(default="localhost", max_length=240)
    imap_port: int = Field(default=993, ge=1, le=65535)
    imap_username: str | None = Field(default=None, max_length=240)
    password: str | None = Field(default=None, max_length=500)
    use_ssl: bool = True
    folder: str = Field(default="INBOX", max_length=120)
    sending_account_id: str | None = None
    create_contacts: bool = False
    is_active: bool = True


class MailboxPatch(BaseModel):
    name: str | None = None
    email_address: EmailStr | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_username: str | None = None
    password: str | None = None
    use_ssl: bool | None = None
    folder: str | None = None
    sending_account_id: str | None = None
    create_contacts: bool | None = None
    is_active: bool | None = None


class ConversationPatch(BaseModel):
    assigned_user_id: str | None = None
    classification: str | None = None
    category: str | None = None  # manual correction -> sender rule
    status: str | None = None  # open|archived|snoozed
    snoozed_until: datetime | None = None
    labels: list[str] | None = Field(default=None, max_length=20)
    is_starred: bool | None = None
    unread: bool | None = None
    needs_reply: bool | None = None
    deal_id: str | None = None


class InboxSettingsIn(BaseModel):
    notify_categories: list[str] | None = None
    auto_archive_newsletters_days: int | None = Field(default=None, ge=0, le=3650)
    clear_auto_archive: bool = False
    ai_segmentation: bool | None = None
    auto_star_categories: list[str] | None = None
    auto_star_senders: list[str] | None = Field(default=None, max_length=100)


class BulkStarItem(BaseModel):
    business_id: str
    conversation_id: str


class BulkStarIn(BaseModel):
    items: list[BulkStarItem] = Field(min_length=1, max_length=200)
    starred: bool


class SegmentBackfillIn(BaseModel):
    limit: int = Field(default=100, ge=1, le=200)
    use_ai: bool = False
    confirm_cost: bool = False
    only_uncategorized: bool = True


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class ReplyIn(BaseModel):
    body_text: str = Field(default="", max_length=100000)
    body_html: str = Field(default="", max_length=200000)
    subject: str | None = Field(default=None, max_length=500)
    to_email: EmailStr | None = None  # forward target
    mode: str = "reply"  # reply|forward
    sending_account_id: str | None = None
    scheduled_at: datetime | None = None
    include_signature: bool = True
    include_footer: bool = True


class ComposeIn(BaseModel):
    contact_business_id: str | None = None
    to_email: EmailStr | None = None
    subject: str = Field(min_length=1, max_length=500)
    body_text: str = Field(default="", max_length=100000)
    body_html: str = Field(default="", max_length=200000)
    sending_account_id: str | None = None
    scheduled_at: datetime | None = None
    deal_id: str | None = None
    include_signature: bool = True
    include_footer: bool = True


class ActionIn(BaseModel):
    action: str
    deal_id: str | None = None
    stage_id: str | None = None
    pipeline_id: str | None = None
    title: str | None = Field(default=None, max_length=300)
    due_at: datetime | None = None
    tag_id: str | None = None
    list_id: str | None = None
    sequence_id: str | None = None
    exit_reason_id: str | None = None
    exit_category: str | None = None
    exit_note: str | None = Field(default=None, max_length=5000)
    competitor: str | None = Field(default=None, max_length=200)


# ---------------- serializers ----------------
def mailbox_dict(m: Mailbox):
    return {"id": m.id, "business_id": m.business_id, "name": m.name,
            "email_address": m.email_address, "imap_host": m.imap_host,
            "imap_port": m.imap_port, "imap_username": m.imap_username,
            "has_password": bool(m.password_encrypted),
            "use_ssl": m.use_ssl, "folder": m.folder,
            "sending_account_id": m.sending_account_id,
            "create_contacts": m.create_contacts, "is_active": m.is_active,
            "sync_status": m.sync_status, "sync_message": m.sync_message,
            "last_synced_at": iso(m.last_synced_at), "last_uid": m.last_uid,
            "source": m.source, "email_identity_id": m.email_identity_id,
            "email_connection_id": m.email_connection_id,
            "assignment_user_id": m.assignment_user_id,
            "color": mailbox_color(m.email_address, m.color),
            "created_at": iso(m.created_at)}


def message_dict(msg: InboxMessage):
    return {"id": msg.id, "direction": msg.direction,
            "from_email": msg.from_email, "from_name": msg.from_name,
            "to_emails": json.loads(msg.to_emails or "[]"),
            "cc_emails": json.loads(msg.cc_emails or "[]"),
            "subject": msg.subject, "body_text": msg.body_text,
            "body_html": msg.body_html, "snippet": msg.snippet,
            "message_id": msg.message_id, "in_reply_to": msg.in_reply_to,
            "references": json.loads(msg.references or "[]"),
            "attachments": json.loads(msg.attachments or "[]"),
            "classification": msg.classification,
            "is_auto_reply": msg.is_auto_reply, "status": msg.status,
            "scheduled_at": iso(msg.scheduled_at), "sent_at": iso(msg.sent_at),
            "received_at": iso(msg.received_at), "created_at": iso(msg.created_at)}


def _user_unread(db, c, user) -> int:
    if user is None:
        return c.unread_count or 0
    st = db.query(ConversationUserState).filter_by(
        conversation_id=c.id, user_id=user.id).first()
    if st is None or not st.read_tracked:
        return c.unread_count or 0
    q = db.query(InboxMessage).filter_by(conversation_id=c.id,
                                         direction="inbound")
    if st.last_read_at is not None:
        q = q.filter(InboxMessage.created_at > st.last_read_at)
    return q.count()


def _mark_read(db, c, user, read=True):
    st = db.query(ConversationUserState).filter_by(
        conversation_id=c.id, user_id=user.id).first()
    if st is None:
        st = ConversationUserState(conversation_id=c.id, user_id=user.id)
        db.add(st)
    st.last_read_at = now() if read else None
    st.read_tracked = True
    db.flush()
    return st


def _conversation_context(db, convs, user=None):
    """Batch-preload contact/company/deal/stage/assignee/business and the
    latest-message snippet for a page of conversations (window function,
    one query) — no per-thread N+1."""
    ids = [c.id for c in convs] or ["-"]
    cb_ids = list({c.contact_business_id for c in convs if c.contact_business_id}) or ["-"]
    cbs = {cb.id: cb for cb in db.query(ContactBusiness)
           .options(joinedload(ContactBusiness.contact),
                    joinedload(ContactBusiness.company))
           .filter(ContactBusiness.id.in_(cb_ids)).all()}
    deal_ids = list({c.deal_id for c in convs if c.deal_id}) or ["-"]
    deals = {d.id: d for d in db.query(Deal).filter(Deal.id.in_(deal_ids)).all()}
    stage_ids = list({d.stage_id for d in deals.values()}) or ["-"]
    stages = {s.id: s for s in db.query(PipelineStage)
              .filter(PipelineStage.id.in_(stage_ids)).all()}
    user_ids = list({c.assigned_user_id for c in convs if c.assigned_user_id}) or ["-"]
    users = {u.id: u for u in db.query(User).filter(User.id.in_(user_ids)).all()}
    biz_ids = list({c.business_id for c in convs}) or ["-"]
    businesses = {b.id: b for b in db.query(Business).filter(Business.id.in_(biz_ids)).all()}
    ranked = (db.query(InboxMessage.conversation_id, InboxMessage.snippet,
                       func.row_number().over(
                           partition_by=InboxMessage.conversation_id,
                           order_by=(InboxMessage.created_at.desc(),
                                     InboxMessage.id.desc())).label("rn"))
              .filter(InboxMessage.conversation_id.in_(ids),
                      InboxMessage.direction != "internal")
              .subquery())
    snippets = dict(db.query(ranked.c.conversation_id, ranked.c.snippet)
                    .filter(ranked.c.rn == 1).all())
    mailbox_ids = list({c.mailbox_id for c in convs if c.mailbox_id}) or ["-"]
    mailboxes = {m.id: m for m in db.query(Mailbox).filter(
        Mailbox.id.in_(mailbox_ids)).all()}
    states, unread, starred = {}, {}, {}
    if user is not None:
        states = {st.conversation_id: st for st in db.query(
            ConversationUserState).filter(
            ConversationUserState.conversation_id.in_(ids),
            ConversationUserState.user_id == user.id).all()}
        for c in convs:
            st = states.get(c.id)
            starred[c.id] = bool(st and st.is_starred)
            if st is None or not st.read_tracked:
                unread[c.id] = c.unread_count or 0
            elif st.last_read_at is None:
                unread[c.id] = db.query(InboxMessage).filter_by(
                    conversation_id=c.id, direction="inbound").count()
            else:
                unread[c.id] = db.query(InboxMessage).filter(
                    InboxMessage.conversation_id == c.id,
                    InboxMessage.direction == "inbound",
                    InboxMessage.created_at > st.last_read_at).count()
    return {"cbs": cbs, "deals": deals, "stages": stages, "users": users,
            "businesses": businesses, "snippets": snippets,
            "mailboxes": mailboxes, "unread": unread, "starred": starred}


def conversation_dicts(db, convs, user=None):
    ctx = _conversation_context(db, convs, user=user)
    return [conversation_dict(db, c, ctx=ctx, user=user) for c in convs]


def conversation_dict(db, c: Conversation, detail: bool = False,
                      membership: Membership | None = None, ctx=None,
                      user=None):
    if ctx is not None:
        cb = ctx["cbs"].get(c.contact_business_id) if c.contact_business_id else None
        deal = ctx["deals"].get(c.deal_id) if c.deal_id else None
        stage = ctx["stages"].get(deal.stage_id) if deal else None
        assigned = ctx["users"].get(c.assigned_user_id) if c.assigned_user_id else None
        business = ctx["businesses"].get(c.business_id)
        snippet = ctx["snippets"].get(c.id, "")
        mailbox = ctx.get("mailboxes", {}).get(c.mailbox_id)
        unread_count = ctx.get("unread", {}).get(c.id, c.unread_count)
        is_starred = ctx.get("starred", {}).get(c.id, False)
    else:
        cb = db.get(ContactBusiness, c.contact_business_id) if c.contact_business_id else None
        deal = db.get(Deal, c.deal_id) if c.deal_id else None
        stage = db.get(PipelineStage, deal.stage_id) if deal else None
        assigned = db.get(User, c.assigned_user_id) if c.assigned_user_id else None
        business = db.get(Business, c.business_id)
        last = db.query(InboxMessage).filter_by(conversation_id=c.id).filter(
            InboxMessage.direction != "internal").order_by(
            InboxMessage.created_at.desc()).first()
        snippet = last.snippet if last else ""
        mailbox = db.get(Mailbox, c.mailbox_id) if c.mailbox_id else None
        unread_count = _user_unread(db, c, user)
        _st = db.query(ConversationUserState).filter_by(
            conversation_id=c.id, user_id=user.id).first() if user else None
        is_starred = bool(_st and _st.is_starred)
    contact = cb.contact if cb else None
    company = cb.company if cb else None
    out = {
        "id": c.id, "business_id": c.business_id,
        "business_name": business.name if business else None,
        "mailbox_id": c.mailbox_id,
        "mailbox_name": mailbox.name if mailbox else None,
        "mailbox_email": mailbox.email_address if mailbox else None,
        "mailbox_color": mailbox_color(mailbox.email_address, mailbox.color)
        if mailbox else None,
        "contact_business_id": c.contact_business_id,
        "contact_name": (f"{contact.first_name} {contact.last_name}".strip()
                         or contact.email) if contact else c.participant_name,
        "contact_email": (contact.email if contact else c.participant_email),
        "company_name": company.name if company else None,
        "company_role": cb.company_role if cb else None,
        "lead_score": cb.lead_score if cb else None,
        "lifecycle_stage": cb.lifecycle_stage if cb else None,
        "email_status": cb.email_status if cb else None,
        "deal_id": c.deal_id, "deal_title": deal.title if deal else None,
        "deal_status": deal.status if deal else None,
        "deal_stage_id": deal.stage_id if deal else None,
        "deal_stage_name": stage.name if stage else None,
        "pipeline_id": deal.pipeline_id if deal else None,
        "campaign_id": c.campaign_id, "sequence_id": c.sequence_id,
        "subject": c.subject, "status": c.status,
        "classification": c.classification,
        "classification_source": c.classification_source,
        "ai_classification": c.ai_classification,
        "ai_confidence": c.ai_confidence, "suggested_reply": c.suggested_reply,
        "category": c.category,
        "category_label": CATEGORY_LABELS.get(c.category),
        "category_confidence": c.category_confidence,
        "category_reason": c.category_reason,
        "category_source": c.category_source,
        "assigned_user_id": c.assigned_user_id,
        "assigned_name": assigned.name if assigned else None,
        "labels": json.loads(c.labels or "[]"),
        "unread_count": unread_count, "needs_reply": c.needs_reply,
        "is_starred": is_starred, "snoozed_until": iso(c.snoozed_until),
        "last_message_at": iso(c.last_message_at),
        "last_inbound_at": iso(c.last_inbound_at),
        "snippet": snippet,
        "source": c.source, "created_at": iso(c.created_at),
    }
    if detail:
        messages = db.query(InboxMessage).filter_by(conversation_id=c.id).order_by(
            InboxMessage.created_at).all()
        out["messages"] = [message_dict(m) for m in messages]
        out["contact"] = None
        if cb and contact:
            tags = db.query(Tag).join(ContactTag, ContactTag.tag_id == Tag.id).filter(
                ContactTag.contact_business_id == cb.id).all()
            lists = db.query(ContactList).join(
                ContactListMember, ContactListMember.list_id == ContactList.id).filter(
                ContactListMember.contact_business_id == cb.id).all()
            out["contact"] = {
                "id": cb.id, "name": out["contact_name"], "email": contact.email,
                "phone": contact.phone, "job_title": contact.job_title,
                "city": contact.city, "country": contact.country,
                "company_name": out["company_name"],
                "company_role": cb.company_role, "lead_score": cb.lead_score,
                "lifecycle_stage": cb.lifecycle_stage,
                "email_status": cb.email_status,
                "tags": [{"id": t.id, "name": t.name, "color": t.color} for t in tags],
                "lists": [{"id": l.id, "name": l.name} for l in lists],
            }
        out["deal"] = serialize_deal(db, deal) if deal else None
        out["finance"] = None
        if membership and has_permission(membership.role, "finance.view") and cb:
            from .finance import contact_finance
            try:
                fin = contact_finance(db, c.business_id, cb.id)
                out["finance"] = {"ltv_minor": fin.get("ltv_minor"),
                                  "mrr_minor": fin.get("mrr_minor"),
                                  "outstanding_minor": fin.get("outstanding_minor"),
                                  "currency": fin.get("primary_currency"),
                                  "next_billing_at": fin.get("next_billing_at")}
            except Exception:
                out["finance"] = None
        members = db.query(Membership).filter_by(business_id=c.business_id).all()
        member_names = {u.id: u.name for u in db.query(User).filter(
            User.id.in_([m.user_id for m in members] or ["-"])).all()}
        out["members"] = [{"user_id": m.user_id,
                           "name": member_names.get(m.user_id, m.user_id),
                           "role": m.role} for m in members]
        out["exit_reasons"] = [
            {"id": r.id, "name": r.name, "category": r.category}
            for r in db.query(ExitReason).filter_by(
                business_id=c.business_id, is_active=True).order_by(
                ExitReason.sort_order).all()]
    return out


def get_conversation(db, business_id, conversation_id) -> Conversation:
    c = db.query(Conversation).filter_by(id=conversation_id,
                                         business_id=business_id).filter(
        Conversation.deleted_at.is_(None)).first()
    if not c:
        raise HTTPException(404, "Conversation not found")
    return c


def get_mailbox(db, business_id, mailbox_id) -> Mailbox:
    m = db.query(Mailbox).filter_by(id=mailbox_id, business_id=business_id).filter(
        Mailbox.deleted_at.is_(None)).first()
    if not m:
        raise HTTPException(404, "Mailbox not found")
    return m


def check_sending_account(db, business_id, account_id):
    if not account_id:
        return None
    acc = db.query(SendingAccount).filter_by(id=account_id,
                                             business_id=business_id).filter(
        SendingAccount.deleted_at.is_(None)).first()
    if not acc:
        raise HTTPException(422, "Sending account not found in this business")
    return acc


def _propagate_legacy_mailbox(db, mailbox: Mailbox):
    if not mailbox.email_connection_id or mailbox.source == "email_connection":
        return
    from ..models import EmailConnection
    conn = db.get(EmailConnection, mailbox.email_connection_id)
    if conn:
        conn.imap_host, conn.imap_port = mailbox.imap_host, mailbox.imap_port
        conn.imap_username = mailbox.imap_username
        conn.imap_password_encrypted = mailbox.password_encrypted
        conn.imap_use_ssl, conn.imap_folder = mailbox.use_ssl, mailbox.folder

def _require_conversation_access(db, user, conv):
    if not can_access_conversation(db, user, conv):
        raise HTTPException(404, "Conversation not found")
    return conv

# ---------------- mailboxes ----------------
@router.get(B + "/mailboxes")
def list_mailboxes(business_id: str,
                   m: Membership = Depends(require_permission("inbox.view")),
                   user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    rows = db.query(Mailbox).filter_by(business_id=business_id).filter(
        Mailbox.deleted_at.is_(None)).order_by(Mailbox.created_at).all()
    return [mailbox_dict(r) for r in rows if can_access_mailbox(db, user, r)]


@router.post(B + "/mailboxes", status_code=201)
def create_mailbox(business_id: str, body: MailboxIn,
                   m: Membership = Depends(require_permission("email.accounts.manage")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    check_sending_account(db, business_id, body.sending_account_id)
    try: validate_email_host(body.imap_host)
    except ValueError as exc: raise HTTPException(422, str(exc))
    data = body.model_dump()
    password = data.pop("password", None)
    mailbox = Mailbox(business_id=business_id, **data)
    mailbox.email_address = mailbox.email_address.lower()
    if password:
        mailbox.password_encrypted = encrypt_secret(password)
    db.add(mailbox); db.flush()
    ensure_identity_for_mailbox(db, mailbox)  # connection+identity+assignment
    audit(db, business_id=business_id, actor_id=user.id, action="mailbox.created",
          entity_type="mailbox", entity_id=mailbox.id)
    db.commit(); db.refresh(mailbox)
    return mailbox_dict(mailbox)


@router.patch(B + "/mailboxes/{mailbox_id}")
def patch_mailbox(business_id: str, mailbox_id: str, body: MailboxPatch,
                  m: Membership = Depends(require_permission("email.accounts.manage")),
                  user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    mailbox = get_mailbox(db, business_id, mailbox_id)
    if mailbox.source == "email_connection":
        raise HTTPException(403, "This mailbox is managed in All-Businesses "
                                 "Email/SMTP settings")
    if not can_access_mailbox(db, user, mailbox):
        raise HTTPException(404, "Mailbox not found")
    data = body.model_dump(exclude_unset=True)
    if data.get("imap_host"):
        try: validate_email_host(data["imap_host"])
        except ValueError as exc: raise HTTPException(422, str(exc))
    password = data.pop("password", None)
    if data.get("sending_account_id"):
        check_sending_account(db, business_id, data["sending_account_id"])
    for k, v in data.items():
        setattr(mailbox, k, v.lower() if k == "email_address" and v else v)
    if password:
        mailbox.password_encrypted = encrypt_secret(password)
    _propagate_legacy_mailbox(db, mailbox)
    db.commit(); db.refresh(mailbox)
    return mailbox_dict(mailbox)


@router.delete(B + "/mailboxes/{mailbox_id}")
def delete_mailbox(business_id: str, mailbox_id: str,
                   m: Membership = Depends(require_permission("email.accounts.manage")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    mailbox = get_mailbox(db, business_id, mailbox_id)
    if mailbox.source == "email_connection":
        raise HTTPException(403, "This mailbox is managed in All-Businesses "
                                 "Email/SMTP settings")
    if not can_access_mailbox(db, user, mailbox):
        raise HTTPException(404, "Mailbox not found")
    mailbox.is_active = False; mailbox.deleted_at = now()
    _propagate_legacy_mailbox(db, mailbox)
    audit(db, business_id=business_id, actor_id=user.id, action="mailbox.deleted",
          entity_type="mailbox", entity_id=mailbox.id)
    db.commit()
    return {"ok": True}


@router.post(B + "/mailboxes/{mailbox_id}/sync")
def sync_one_mailbox(business_id: str, mailbox_id: str,
                     m: Membership = Depends(require_permission("inbox.edit")),
                     user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    mailbox = get_mailbox(db, business_id, mailbox_id)
    if not can_access_mailbox(db, user, mailbox):
        raise HTTPException(404, "Mailbox not found")
    if not mailbox.is_active:
        raise HTTPException(422, "Mailbox is inactive")
    try:
        result = sync_mailbox(db, mailbox)
    except ValueError as exc:
        db.commit()  # persist sync_status=error
        raise HTTPException(502, str(exc))
    db.commit()
    return {**result, "mailbox": mailbox_dict(mailbox)}


# ---------------- conversations ----------------
def _accessible_mailbox_clause(db, user, business_ids):
    """SQL clause matching can_access_conversation: mailbox-less threads,
    threads on mailboxes the user may access, and threads whose mailbox
    row is gone. Mailboxes are few, so resolve accessible ids once
    instead of filtering 50k conversations in Python."""
    mailboxes = db.query(Mailbox).filter(
        Mailbox.business_id.in_(business_ids or ["-"])).all()
    accessible = [m.id for m in mailboxes if can_access_mailbox(db, user, m)]
    known = [m.id for m in mailboxes]
    return or_(Conversation.mailbox_id.is_(None),
               Conversation.mailbox_id.in_(accessible or ["-"]),
               ~Conversation.mailbox_id.in_(known or ["-"]))


def _unread_clause(user):
    """Per-user unread: state row -> inbound after last_read_at; no row ->
    legacy global count."""
    st = ConversationUserState.__table__.alias("cus")
    has_state = exists().where(st.c.conversation_id == Conversation.id,
                               st.c.user_id == user.id,
                               st.c.read_tracked.is_(True))
    state_exists_unread = exists().where(
        st.c.conversation_id == Conversation.id, st.c.user_id == user.id,
        st.c.read_tracked.is_(True),
        exists().where(
            InboxMessage.conversation_id == Conversation.id,
            InboxMessage.direction == "inbound",
            or_(st.c.last_read_at.is_(None),
                InboxMessage.created_at > st.c.last_read_at)))
    return or_(and_(~has_state, Conversation.unread_count > 0),
               state_exists_unread)


def _starred_clause(user):
    """Per-user star: only my star counts on a shared mailbox."""
    return exists().where(
        ConversationUserState.conversation_id == Conversation.id,
        ConversationUserState.user_id == user.id,
        ConversationUserState.is_starred.is_(True))


def _conversation_query(db, user, business_ids, filter_name=None, classification=None,
                        assigned_user_id=None, search=None, include_archived=False,
                        category=None, view=None, mailbox_id=None,
                        starred=None):
    q = db.query(Conversation).filter(
        Conversation.business_id.in_(business_ids),
        Conversation.deleted_at.is_(None),
        _accessible_mailbox_clause(db, user, business_ids))
    if not include_archived:
        q = q.filter(Conversation.status != "archived")
    if filter_name == "unread":
        q = q.filter(_unread_clause(user))
    elif filter_name == "needs_reply":
        q = q.filter(Conversation.needs_reply.is_(True))
    elif filter_name == "archived":
        q = q.filter(Conversation.status == "archived")
    elif filter_name == "snoozed":
        q = q.filter(Conversation.status == "snoozed")
    elif filter_name == "starred":
        q = q.filter(_starred_clause(user))
    if starred is not None:
        q = q.filter(_starred_clause(user) if starred
                     else ~_starred_clause(user))
    if classification:
        q = q.filter(Conversation.classification == classification)
    if category:
        q = q.filter(Conversation.category == category)
    elif view and view in VIEWS and view != "all":
        cats = VIEWS[view]
        if view == "customers":
            # Uncategorized legacy threads stay visible with customers.
            q = q.filter(or_(Conversation.category.in_(cats),
                             Conversation.category.is_(None)))
        else:
            q = q.filter(Conversation.category.in_(cats))
    if mailbox_id:
        q = q.filter(Conversation.mailbox_id == mailbox_id)
    if assigned_user_id:
        q = q.filter(Conversation.assigned_user_id == assigned_user_id)
    if search:
        like = _like_pattern(search)
        q = q.filter(or_(func.lower(Conversation.subject).like(like, escape="\\"),
                         func.lower(Conversation.participant_email).like(like, escape="\\"),
                         func.lower(Conversation.participant_name).like(like, escape="\\")))
    return q.order_by(Conversation.last_message_at.desc(), Conversation.id)


def _unread_total(db, user, business_ids) -> int:
    rows = db.query(Conversation).filter(
        Conversation.business_id.in_(business_ids or ["-"]),
        Conversation.deleted_at.is_(None),
        Conversation.status != "archived",
        _accessible_mailbox_clause(db, user, business_ids),
        _unread_clause(user)).all()
    return sum(_user_unread(db, c, user) for c in rows)


def _mailbox_overview(db, user, business_ids):
    """Accessible mailboxes with per-user unread + shared assignees."""
    boxes = [m for m in db.query(Mailbox).filter(
        Mailbox.business_id.in_(business_ids or ["-"]),
        Mailbox.deleted_at.is_(None), Mailbox.is_active.is_(True)).order_by(
        Mailbox.business_id, Mailbox.email_address).all()
        if can_access_mailbox(db, user, m)]
    businesses = {b.id: b.name for b in db.query(Business).filter(
        Business.id.in_(business_ids or ["-"])).all()}
    out = []
    for m in boxes:
        convs = db.query(Conversation).filter_by(
            mailbox_id=m.id).filter(
            Conversation.deleted_at.is_(None),
            Conversation.status != "archived").all()
        unread = sum(_user_unread(db, c, user) for c in convs)
        assignees = []
        if m.email_identity_id:
            rows = db.query(EmailIdentityAssignment).filter_by(
                identity_id=m.email_identity_id, business_id=m.business_id,
                can_inbox=True).all()
            user_ids = [r.user_id for r in rows if r.user_id]
            names = {u.id: u.name for u in db.query(User).filter(
                User.id.in_(user_ids or ["-"])).all()}
            assignees = [{"user_id": uid, "name": names.get(uid, uid)}
                         for uid in user_ids]
        out.append({**mailbox_dict(m), "business_name": businesses.get(m.business_id),
                    "unread_count": unread, "conversation_count": len(convs),
                    "assignees": assignees, "shared": len(assignees) > 1})
    return out


def _category_counts(db, user, business_ids):
    base = db.query(Conversation).filter(
        Conversation.business_id.in_(business_ids or ["-"]),
        Conversation.deleted_at.is_(None),
        Conversation.status != "archived",
        _accessible_mailbox_clause(db, user, business_ids))
    counts = {c: 0 for c in CATEGORIES}
    counts["uncategorized"] = 0
    for cat, n in base.with_entities(Conversation.category,
                                     func.count(Conversation.id)).group_by(
            Conversation.category).all():
        counts[cat if cat in counts else "uncategorized"] += int(n)
    return counts


def _starred_total(db, user, business_ids) -> int:
    return db.query(Conversation).filter(
        Conversation.business_id.in_(business_ids or ["-"]),
        Conversation.deleted_at.is_(None),
        Conversation.status != "archived",
        _accessible_mailbox_clause(db, user, business_ids),
        _starred_clause(user)).count()


def _conversation_page(db, user, business_ids, page, page_size, **filters):
    rows, total = paginate_query(
        _conversation_query(db, user, business_ids, **filters), page, page_size)
    items = conversation_dicts(db, rows, user=user)
    return {**envelope(items, total, page, page_size),
            "conversations": items,
            "starred_count": _starred_total(db, user, business_ids),
            "unread_count": _unread_total(db, user, business_ids),
            "mailboxes": _mailbox_overview(db, user, business_ids),
            "category_counts": _category_counts(db, user, business_ids)}


@router.get(B + "/conversations")
def list_conversations(business_id: str, filter: str | None = None,
                       classification: str | None = None,
                       category: str | None = None, view: str | None = None,
                       mailbox_id: str | None = None,
                       assigned_user_id: str | None = None,
                       search: str | None = None,
                       starred: bool | None = None,
                       page: int = Query(default=1, ge=1),
                       page_size: int = Query(default=25),
                       m: Membership = Depends(require_permission("inbox.view")),
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    page, page_size = page_params(page, page_size)
    if filter == "mine":
        assigned_user_id = m.user_id; filter = None
    if category and category not in CATEGORIES:
        raise HTTPException(422, "Invalid category")
    if view and view not in VIEWS:
        raise HTTPException(422, "Invalid view")
    return _conversation_page(
        db, user, [business_id], page, page_size, filter_name=filter,
        classification=classification, category=category, view=view,
        mailbox_id=mailbox_id, assigned_user_id=assigned_user_id,
        search=search, starred=starred,
        include_archived=(filter == "archived" or starred))


@router.get("/api/v1/inbox/conversations")
def list_all_conversations(filter: str | None = None,
                           classification: str | None = None,
                           category: str | None = None, view: str | None = None,
                           mailbox_id: str | None = None,
                           business_id: str | None = None,
                           search: str | None = None,
                           starred: bool | None = None,
                           page: int = Query(default=1, ge=1),
                           page_size: int = Query(default=25),
                           user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    page, page_size = page_params(page, page_size)
    memberships = [m for m in db.query(Membership).filter_by(user_id=user.id).all()
                   if has_permission(m.role, "inbox.view")]
    business_ids = [m.business_id for m in memberships]
    if not business_ids:
        return {**envelope([], 0, page, page_size), "conversations": [],
                "unread_count": 0}
    if business_id:
        business_ids = [b for b in business_ids if b == business_id]
    if category and category not in CATEGORIES:
        raise HTTPException(422, "Invalid category")
    if view and view not in VIEWS:
        raise HTTPException(422, "Invalid view")
    assigned = user.id if filter == "mine" else None
    return _conversation_page(
        db, user, business_ids, page, page_size,
        filter_name=None if filter == "mine" else filter,
        classification=classification, category=category, view=view,
        mailbox_id=mailbox_id, assigned_user_id=assigned,
        search=search, starred=starred,
        include_archived=(filter == "archived" or starred))


@router.get(B + "/conversations/{conversation_id}")
def get_one_conversation(business_id: str, conversation_id: str,
                         m: Membership = Depends(require_permission("inbox.view")),
                         user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    conv = _require_conversation_access(
        db, user, get_conversation(db, business_id, conversation_id))
    return conversation_dict(db, conv, detail=True, membership=m, user=user)


@router.patch(B + "/conversations/{conversation_id}")
def patch_conversation(business_id: str, conversation_id: str,
                       body: ConversationPatch,
                       m: Membership = Depends(require_permission("inbox.edit")),
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    c = _require_conversation_access(
        db, user, get_conversation(db, business_id, conversation_id))
    data = body.model_dump(exclude_unset=True)
    if data.get("classification") and data["classification"] not in CLASSIFICATIONS:
        raise HTTPException(422, "Invalid classification")
    if data.get("category") and data["category"] not in CATEGORIES:
        raise HTTPException(422, "Invalid category")
    if data.get("status") and data["status"] not in {"open", "archived", "snoozed"}:
        raise HTTPException(422, "Invalid status")
    if data.get("assigned_user_id"):
        member = db.query(Membership).filter_by(
            business_id=business_id, user_id=data["assigned_user_id"]).first()
        if not member:
            raise HTTPException(422, "Assignee is not a member of this business")
        if c.mailbox_id:
            assignee = db.get(User, data["assigned_user_id"])
            mailbox = db.get(Mailbox, c.mailbox_id)
            if assignee is None or not can_access_mailbox(db, assignee, mailbox):
                raise HTTPException(
                    422, "Assignee has no access to this mailbox")
    if data.get("deal_id"):
        deal = db.query(Deal).filter_by(id=data["deal_id"],
                                        business_id=business_id).first()
        if not deal:
            raise HTTPException(422, "Deal not found in this business")
    unread = data.pop("unread", None)
    category = data.pop("category", None)
    starred = data.pop("is_starred", None)
    if "labels" in data and data["labels"] is not None:
        data["labels"] = json.dumps([str(x)[:60] for x in data["labels"]])
    for k, v in data.items():
        setattr(c, k, aware(v) if isinstance(v, datetime) else v)
    if data.get("classification"):
        c.classification_source = "manual"
    if data.get("status") == "snoozed" and not c.snoozed_until:
        from datetime import timedelta
        c.snoozed_until = now() + timedelta(days=1)
    if unread is not None:
        _mark_read(db, c, user, read=not unread)
    if starred is not None:
        set_star(db, c, user.id, starred)
    if category:
        apply_category(c, category, 100, "Corrected by user", "manual")
        if c.participant_email:
            rule = db.query(InboxSenderRule).filter_by(
                business_id=business_id,
                sender_email=c.participant_email.lower()).first()
            if rule is None:
                rule = InboxSenderRule(
                    business_id=business_id,
                    sender_email=c.participant_email.lower(),
                    category=category, created_by_user_id=user.id)
                db.add(rule)
            else:
                rule.category = category
                rule.created_by_user_id = user.id
        audit(db, business_id=business_id, actor_id=user.id,
              action="inbox.category_corrected", entity_type="conversation",
              entity_id=c.id, details={"category": category,
                                       "sender": c.participant_email})
    db.commit(); db.refresh(c)
    return conversation_dict(db, c, detail=True, membership=m, user=user)


@router.post(B + "/conversations/{conversation_id}/notes", status_code=201)
def add_internal_note(business_id: str, conversation_id: str, body: NoteIn,
                      m: Membership = Depends(require_permission("inbox.edit")),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _require_conversation_access(
        db, user, get_conversation(db, business_id, conversation_id))
    msg = InboxMessage(business_id=business_id, conversation_id=c.id,
                       direction="internal", from_email=user.email,
                       from_name=user.name, subject="Internal note",
                       body_text=body.body, snippet=body.body[:280],
                       status="note", author_user_id=user.id)
    db.add(msg)
    if c.contact_business_id:
        db.add(Note(business_id=business_id,
                    contact_business_id=c.contact_business_id,
                    author_user_id=user.id, body=body.body))
    db.commit(); db.refresh(msg)
    return message_dict(msg)


def _pick_sending_account(db, business_id, requested_id, conv=None, user=None):
    def eligible(acc):
        if acc is None or not acc.is_active:
            return False
        if user is None:
            return True
        return inbox_account_error(db, business_id, user, acc) is None
    if requested_id:
        acc = check_sending_account(db, business_id, requested_id)
        if user is not None:
            error = inbox_account_error(db, business_id, user, acc)
            if error:
                raise HTTPException(422, error)
        return acc
    if conv and conv.mailbox_id:
        mailbox = db.get(Mailbox, conv.mailbox_id)
        if mailbox and mailbox.sending_account_id:
            acc = check_sending_account(db, business_id, mailbox.sending_account_id)
            if eligible(acc):
                return acc
    if user is not None:
        default_acc = default_identity_account(db, business_id, "inbox", user.id)
        if eligible(default_acc):
            return default_acc
    for acc in db.query(SendingAccount).filter_by(
            business_id=business_id, is_active=True).filter(
            SendingAccount.deleted_at.is_(None)).order_by(
            SendingAccount.created_at).all():
        if eligible(acc):
            return acc
    raise HTTPException(422, "No active sending account available to you in this business")


def _store_outbound(db, business_id, conv, account, to_email, subject,
                    body_text, body_html, user, scheduled_at=None,
                    in_reply_to=None, references=None, cb=None,
                    include_signature=True, include_footer=True):
    if is_suppressed(db, business_id, to_email):
        raise HTTPException(422, "Recipient is suppressed in this business")
    if not body_text and not body_html:
        raise HTTPException(422, "Message body is required")
    if cb is None and conv.contact_business_id:
        cb = db.query(ContactBusiness).filter_by(
            id=conv.contact_business_id, business_id=business_id).first()
    # Shared renderer: variables + signature + business footer exactly once,
    # identical to POST /email/preview. The rendered body is stored, so
    # scheduled sends deliver exactly what was previewed (incl. opt-outs).
    rendered = render_email(
        db, business_id=business_id, subject=subject, body_html=body_html,
        body_text=body_text, cb=cb, user=user, account=account,
        participant_name=conv.participant_name,
        participant_email=conv.participant_email, purpose="reply",
        include_signature=include_signature, include_footer=include_footer,
        seed="preview")
    subject, body_text, body_html = (rendered["subject"], rendered["text"],
                                     rendered["html"])
    scheduled = aware(scheduled_at)
    is_scheduled = bool(scheduled and scheduled > now())
    msg = InboxMessage(
        business_id=business_id, conversation_id=conv.id, direction="outbound",
        from_email=account.from_email, from_name=account.from_name,
        to_emails=json.dumps([to_email.lower()]), subject=subject[:500],
        body_text=body_text, body_html=body_html,
        snippet=(body_text or subject)[:280], in_reply_to=in_reply_to,
        references=json.dumps(references or []),
        status="scheduled" if is_scheduled else "queued",
        sending_account_id=account.id, author_user_id=user.id,
        scheduled_at=scheduled if is_scheduled else None)
    db.add(msg); db.flush()
    if is_scheduled:
        db.add(EmailJob(business_id=business_id, job_type="inbox_reply",
                        payload=json.dumps({"message_id": msg.id}),
                        dedupe_key=f"job:inbox:{msg.id}", run_at=scheduled))
        db.commit(); db.refresh(msg)
        return msg
    try:
        send_outbound_message(db, msg, sender=send_smtp)
    except ValueError as exc:
        db.commit()
        raise HTTPException(502, str(exc))
    db.commit(); db.refresh(msg)
    return msg


@router.post(B + "/conversations/{conversation_id}/reply", status_code=201)
def reply_conversation(business_id: str, conversation_id: str, body: ReplyIn,
                       m: Membership = Depends(require_permission("inbox.send")),
                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _require_conversation_access(
        db, user, get_conversation(db, business_id, conversation_id))
    if body.mode not in {"reply", "forward"}:
        raise HTTPException(422, "Invalid mode")
    account = _pick_sending_account(db, business_id, body.sending_account_id, c, user)
    last_inbound = db.query(InboxMessage).filter_by(
        conversation_id=c.id, direction="inbound").order_by(
        InboxMessage.created_at.desc()).first()
    to_email = body.to_email or c.participant_email
    if not to_email:
        raise HTTPException(422, "Conversation has no participant email")
    subject = body.subject or (
        f"Fwd: {c.subject}" if body.mode == "forward"
        else (c.subject if c.subject.lower().startswith("re:") else f"Re: {c.subject}"))
    references = []
    if last_inbound:
        references = json.loads(last_inbound.references or "[]")
        if last_inbound.message_id:
            references.append(last_inbound.message_id)
    msg = _store_outbound(db, business_id, c, account, to_email, subject,
                          body.body_text, body.body_html, user,
                          scheduled_at=body.scheduled_at,
                          include_signature=body.include_signature,
                          include_footer=body.include_footer,
                          in_reply_to=(last_inbound.message_id
                                       if last_inbound and body.mode == "reply" else None),
                          references=references if body.mode == "reply" else [])
    _mark_read(db, c, user, read=True); db.commit()
    return message_dict(msg)


@router.post(B + "/compose", status_code=201)
def compose_email(business_id: str, body: ComposeIn,
                  m: Membership = Depends(require_permission("inbox.send")),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    cb = None
    if body.contact_business_id:
        cb = db.query(ContactBusiness).filter_by(
            id=body.contact_business_id, business_id=business_id).filter(
            ContactBusiness.deleted_at.is_(None)).first()
        if not cb:
            raise HTTPException(404, "Contact not found")
    to_email = body.to_email or (cb.contact.email if cb else None)
    if not to_email:
        raise HTTPException(422, "to_email or a contact with email is required")
    if body.deal_id:
        deal = db.query(Deal).filter_by(id=body.deal_id,
                                        business_id=business_id).first()
        if not deal:
            raise HTTPException(422, "Deal not found in this business")
    account = _pick_sending_account(db, business_id, body.sending_account_id, user=user)
    mailbox = None
    if account.email_identity_id:
        mailbox = db.query(Mailbox).filter_by(
            business_id=business_id,
            email_identity_id=account.email_identity_id,
            is_active=True).filter(Mailbox.deleted_at.is_(None)).first()
    conv = Conversation(business_id=business_id,
                        mailbox_id=mailbox.id if mailbox else None,
                        category="customer_lead", category_confidence=100,
                        category_reason="Composed by user",
                        category_source="manual", categorized_at=now(),
                        contact_business_id=cb.id if cb else None,
                        deal_id=body.deal_id, subject=body.subject,
                        normalized_subject=normalize_subject(body.subject),
                        participant_email=to_email.lower(),
                        participant_name=(f"{cb.contact.first_name} {cb.contact.last_name}".strip()
                                          if cb else None),
                        assigned_user_id=user.id, last_message_at=now())
    db.add(conv); db.flush()
    msg = _store_outbound(db, business_id, conv, account, to_email, body.subject,
                          body.body_text, body.body_html, user,
                          scheduled_at=body.scheduled_at, cb=cb,
                          include_signature=body.include_signature,
                          include_footer=body.include_footer)
    _mark_read(db, conv, user, read=True); db.commit()
    return {"conversation": conversation_dict(db, conv, detail=True,
                                              membership=m, user=user),
            "message": message_dict(msg)}



@router.post("/api/v1/inbox/conversations/bulk-star")
def bulk_star(body: BulkStarIn, user: User = Depends(current_user),
              db: Session = Depends(get_db)):
    """Star/unstar many threads (any of my businesses) in one call.
    Per-user: only my star changes. Inaccessible items are skipped."""
    memberships = {m.business_id: m for m in db.query(Membership).filter_by(
        user_id=user.id).all() if has_permission(m.role, "inbox.edit")}
    updated = skipped = 0
    for item in body.items:
        if item.business_id not in memberships:
            skipped += 1; continue
        conv = db.query(Conversation).filter_by(
            id=item.conversation_id, business_id=item.business_id).filter(
            Conversation.deleted_at.is_(None)).first()
        if conv is None:
            skipped += 1; continue
        try:
            _require_conversation_access(db, user, conv)
        except HTTPException:
            skipped += 1; continue
        set_star(db, conv, user.id, body.starred)
        updated += 1
    db.commit()
    return {"updated": updated, "skipped": skipped, "starred": body.starred}


# ---------------- omni inbox: mailboxes, settings, backfill ----------------
@router.get("/api/v1/inbox/mailboxes")
def omni_mailboxes(user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    memberships = [m for m in db.query(Membership).filter_by(user_id=user.id).all()
                   if has_permission(m.role, "inbox.view")]
    return {"mailboxes": _mailbox_overview(
        db, user, [m.business_id for m in memberships])}


def _settings_dict(row):
    def _list(raw):
        try:
            value = json.loads(raw or "[]")
        except ValueError:
            return []
        return value if isinstance(value, list) else []
    return {"business_id": row.business_id,
            "notify_categories": [c for c in _list(row.notify_categories)
                                  if c in CATEGORIES],
            "auto_archive_newsletters_days": row.auto_archive_newsletters_days,
            "ai_segmentation": row.ai_segmentation,
            "auto_star_categories": [c for c in _list(
                row.auto_star_categories) if c in CATEGORIES],
            "auto_star_senders": [str(s) for s in _list(
                row.auto_star_senders)],
            "categories": [{"id": c, "label": CATEGORY_LABELS[c]}
                           for c in CATEGORIES]}


@router.get(B + "/settings")
def get_inbox_settings(business_id: str,
                       m: Membership = Depends(require_permission("inbox.view")),
                       db: Session = Depends(get_db)):
    row = inbox_settings_row(db, business_id); db.commit()
    return _settings_dict(row)


@router.patch(B + "/settings")
def patch_inbox_settings(business_id: str, body: InboxSettingsIn,
                         m: Membership = Depends(require_permission("inbox.edit")),
                         user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    row = inbox_settings_row(db, business_id)
    if body.notify_categories is not None:
        bad = [c for c in body.notify_categories if c not in CATEGORIES]
        if bad:
            raise HTTPException(422, f"Invalid categories: {bad}")
        row.notify_categories = json.dumps(body.notify_categories)
    if body.clear_auto_archive:
        row.auto_archive_newsletters_days = None
    elif body.auto_archive_newsletters_days is not None:
        row.auto_archive_newsletters_days = body.auto_archive_newsletters_days
    if body.ai_segmentation is not None:
        row.ai_segmentation = body.ai_segmentation
    auto_star_changed = False
    if body.auto_star_categories is not None:
        bad = [c for c in body.auto_star_categories if c not in CATEGORIES]
        if bad:
            raise HTTPException(422, f"Invalid categories: {bad}")
        row.auto_star_categories = json.dumps(body.auto_star_categories)
        auto_star_changed = True
    if body.auto_star_senders is not None:
        senders = sorted({s.strip().lower() for s in body.auto_star_senders
                          if s and "@" in s})
        row.auto_star_senders = json.dumps(senders)
        auto_star_changed = True
    db.flush()
    applied = 0
    if auto_star_changed:
        # Apply new rules to existing matching threads right away.
        cats, senders = auto_star_config(db, business_id)
        if cats or senders:
            rows = db.query(Conversation).filter(
                Conversation.business_id == business_id,
                Conversation.deleted_at.is_(None),
                or_(Conversation.category.in_(cats or ["-"]),
                    func.lower(Conversation.participant_email).in_(
                        senders or ["-"]))).all()
            for conv in rows:
                applied += apply_auto_star(db, conv)
    audit(db, business_id=business_id, actor_id=user.id,
          action="inbox.settings_updated", entity_type="inbox_settings",
          entity_id=row.id, details={"auto_star_applied": applied})
    db.commit()
    return {**_settings_dict(row), "auto_star_applied": applied}


@router.post(B + "/segment-backfill")
def segment_backfill(business_id: str, body: SegmentBackfillIn,
                     m: Membership = Depends(require_permission("inbox.edit")),
                     user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    """Classify existing threads in batches (frontend loops for progress).
    Rules are free; AI only when use_ai + confirm_cost for big batches."""
    q = db.query(Conversation).filter(
        Conversation.business_id == business_id,
        Conversation.deleted_at.is_(None),
        _accessible_mailbox_clause(db, user, [business_id]))
    if body.only_uncategorized:
        q = q.filter(or_(Conversation.category.is_(None),
                         Conversation.category_source.is_(None)))
    else:
        q = q.filter(or_(Conversation.category_source.is_(None),
                         Conversation.category_source != "manual"))
    remaining_before = q.count()
    if body.use_ai and remaining_before > 50 and not body.confirm_cost:
        raise HTTPException(
            422, f"{remaining_before} threads may need AI classification. "
                 "Confirm cost to continue, or run rules-only first.")
    rows = q.order_by(Conversation.last_message_at.desc()).limit(body.limit).all()
    processed = ai_used = 0
    by_category: dict[str, int] = {}
    for conv in rows:
        msg = db.query(InboxMessage).filter_by(
            conversation_id=conv.id, direction="inbound").order_by(
            InboxMessage.created_at.desc()).first()
        if msg is None:
            apply_category(conv, "customer_lead", 60,
                           "Outbound-only thread", "rule")
            processed += 1
            by_category["customer_lead"] = by_category.get("customer_lead", 0) + 1
            continue
        try:
            headers = json.loads(msg.headers or "{}")
        except ValueError:
            headers = {}
        cb = db.get(ContactBusiness, conv.contact_business_id) \
            if conv.contact_business_id else None
        result = segment_conversation(
            db, conv,
            {"from_email": msg.from_email, "subject": msg.subject,
             "body_text": msg.body_text, "headers": headers},
            cb, matched_send=bool(conv.email_send_id), use_ai=body.use_ai)
        processed += 1
        ai_used += 1 if result["ai_used"] else 0
        by_category[result["category"]] = \
            by_category.get(result["category"], 0) + 1
    db.commit()
    remaining = max(0, remaining_before - processed) \
        if body.only_uncategorized else 0
    return {"processed": processed, "ai_used": ai_used,
            "by_category": by_category, "remaining": remaining,
            "total_before": remaining_before}


# ---------------- one-click actions ----------------
@router.post(B + "/conversations/{conversation_id}/actions")
def conversation_action(business_id: str, conversation_id: str, body: ActionIn,
                        m: Membership = Depends(require_permission("inbox.edit")),
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _require_conversation_access(
        db, user, get_conversation(db, business_id, conversation_id))
    cb = db.get(ContactBusiness, c.contact_business_id) if c.contact_business_id else None
    action = body.action

    def need(permission):
        if not has_permission(m.role, permission):
            raise HTTPException(403, f"Missing permission: {permission}")

    def get_deal():
        deal_id = body.deal_id or c.deal_id
        if not deal_id:
            raise HTTPException(422, "No deal linked to this conversation")
        deal = db.query(Deal).filter_by(id=deal_id, business_id=business_id).filter(
            Deal.deleted_at.is_(None)).first()
        if not deal:
            raise HTTPException(404, "Deal not found")
        return deal

    if action == "move_deal":
        need("deals.edit")
        deal = get_deal()
        if not body.stage_id:
            raise HTTPException(422, "stage_id is required")
        stage = db.query(PipelineStage).filter_by(id=body.stage_id,
                                                  business_id=business_id).first()
        exit_payload = None
        if stage and stage.is_lost:
            exit_payload = ExitIn(exit_type="lost", reason_id=body.exit_reason_id,
                                  category=body.exit_category, note=body.exit_note,
                                  competitor=body.competitor)
        result = move_deal(business_id, deal.id,
                           MoveIn(stage_id=body.stage_id, exit=exit_payload), m, user, db)
        c.deal_id = deal.id; db.commit()
        return {"ok": True, "deal": result,
                "conversation": conversation_dict(db, c, detail=True, membership=m)}
    if action == "create_deal":
        need("deals.edit")
        pipeline_id = body.pipeline_id
        if not pipeline_id:
            pipeline = db.query(Pipeline).filter_by(
                business_id=business_id, is_default=True).filter(
                Pipeline.deleted_at.is_(None)).first() or db.query(Pipeline).filter_by(
                business_id=business_id).filter(Pipeline.deleted_at.is_(None)).first()
            if not pipeline:
                raise HTTPException(422, "No pipeline in this business")
            pipeline_id = pipeline.id
        title = body.title or f"{c.participant_name or c.participant_email or 'Inbox lead'} — {c.subject}"[:300]
        result = create_deal(business_id, DealIn(
            title=title, pipeline_id=pipeline_id, stage_id=body.stage_id,
            contact_business_id=c.contact_business_id,
            company_id=cb.company_id if cb else None, source="inbox"), m, user, db)
        c.deal_id = result["id"]; db.commit()
        return {"ok": True, "deal": result,
                "conversation": conversation_dict(db, c, detail=True, membership=m)}
    if action == "create_next_action":
        # Phase 10: real Task linked to conversation/contact/deal.
        if not (has_permission(m.role, "projects.edit")
                or has_permission(m.role, "deals.edit")):
            raise HTTPException(403, "Missing permission: projects.edit")
        from ..project_service import create_task_record
        title = body.title or "Follow up on email reply"
        deal_id = body.deal_id or c.deal_id
        deal = get_deal() if deal_id else None
        if not deal and not cb:
            raise HTTPException(422, "No deal or contact linked to this conversation")
        task = create_task_record(
            db, business_id, title=title, actor_id=user.id,
            contact_business_id=c.contact_business_id,
            company_id=cb.company_id if cb else (deal.company_id if deal else None),
            deal_id=deal.id if deal else None, conversation_id=c.id,
            due_at=aware(body.due_at), assignee_ids=[user.id], source="inbox")
        activity_id = None
        if deal:
            activity = DealActivity(business_id=business_id, deal_id=deal.id,
                                    activity_type="task", title=title,
                                    due_at=aware(body.due_at), owner_user_id=user.id)
            db.add(activity)
            deal.next_action = title
            deal.next_action_date = aware(body.due_at)
            db.flush()
            activity_id = activity.id
        result = {"activity_id": activity_id, "task_id": task.id,
                  "deal_id": deal.id if deal else None, "title": title}
        db.commit()
        return {"ok": True, **result,
                "conversation": conversation_dict(db, c, detail=True, membership=m)}
    if action in {"add_tag", "add_list"}:
        need("contacts.edit")
        if not cb:
            raise HTTPException(422, "No contact linked to this conversation")
        if action == "add_tag":
            tag = db.query(Tag).filter_by(id=body.tag_id or "",
                                          business_id=business_id).first()
            if not tag:
                raise HTTPException(422, "Tag not found in this business")
            if not db.query(ContactTag).filter_by(contact_business_id=cb.id,
                                                  tag_id=tag.id).first():
                db.add(ContactTag(business_id=business_id,
                                  contact_business_id=cb.id, tag_id=tag.id))
        else:
            lst = db.query(ContactList).filter_by(id=body.list_id or "",
                                                  business_id=business_id).first()
            if not lst:
                raise HTTPException(422, "List not found in this business")
            if not db.query(ContactListMember).filter_by(
                    contact_business_id=cb.id, list_id=lst.id).first():
                db.add(ContactListMember(business_id=business_id,
                                         contact_business_id=cb.id, list_id=lst.id))
        db.commit()
        return {"ok": True,
                "conversation": conversation_dict(db, c, detail=True, membership=m)}
    if action in {"suppress", "unsubscribe"}:
        need("email.edit")
        email = c.participant_email or (cb.contact.email if cb else None)
        if not email:
            raise HTTPException(422, "No participant email to suppress")
        suppress(db, business_id, email,
                 "unsubscribe" if action == "unsubscribe" else "manual", cb,
                 "Suppressed from inbox")
        c.needs_reply = False
        db.commit()
        return {"ok": True,
                "conversation": conversation_dict(db, c, detail=True, membership=m)}
    if action == "stop_sequence":
        need("email.edit")
        if not cb:
            raise HTTPException(422, "No contact linked to this conversation")
        stopped = 0
        for enr in db.query(SequenceEnrollment).filter_by(
                contact_business_id=cb.id, status="active").all():
            enr.status = "stopped"; enr.stopped_reason = "inbox_action"
            enr.next_send_at = None; stopped += 1
        db.commit()
        return {"ok": True, "stopped": stopped,
                "conversation": conversation_dict(db, c, detail=True, membership=m)}
    if action == "start_sequence":
        need("email.edit")
        if not cb or not body.sequence_id:
            raise HTTPException(422, "Contact and sequence_id are required")
        seq = db.query(EmailSequence).filter_by(id=body.sequence_id,
                                                business_id=business_id).filter(
            EmailSequence.deleted_at.is_(None)).first()
        if not seq:
            raise HTTPException(422, "Sequence not found in this business")
        enr = db.query(SequenceEnrollment).filter_by(
            sequence_id=seq.id, contact_business_id=cb.id).first()
        if enr and enr.status == "active":
            return {"ok": True, "enrollment_id": enr.id, "already_active": True}
        if enr:
            enr.status = "active"; enr.current_step_order = 0
            enr.stopped_reason = None; enr.next_send_at = now()
        else:
            enr = SequenceEnrollment(business_id=business_id, sequence_id=seq.id,
                                     contact_business_id=cb.id, status="active",
                                     next_send_at=now())
            db.add(enr)
        db.flush()
        db.add(EmailJob(business_id=business_id, job_type="sequence_step",
                        payload=json.dumps({"enrollment_id": enr.id}),
                        dedupe_key=f"job:inbox-start:{enr.id}:{int(now().timestamp())}",
                        run_at=now()))
        db.commit()
        return {"ok": True, "enrollment_id": enr.id}
    if action in {"mark_won", "mark_lost"}:
        need("deals.edit")
        deal = get_deal()
        stages = db.query(PipelineStage).filter_by(
            business_id=business_id, pipeline_id=deal.pipeline_id).all()
        target = next((s for s in stages
                       if s.is_won if action == "mark_won"), None) or \
            next((s for s in stages if s.is_lost if action == "mark_lost"), None)
        if action == "mark_lost" and not target:
            apply_exit(db, deal, ExitIn(
                exit_type="lost", reason_id=body.exit_reason_id,
                category=body.exit_category, note=body.exit_note,
                competitor=body.competitor), user.id)
            db.commit(); db.refresh(deal)
            return {"ok": True, "deal": serialize_deal(db, deal, detail=True)}
        if not target:
            raise HTTPException(422, "Pipeline has no won/lost stage")
        exit_payload = ExitIn(exit_type="lost", reason_id=body.exit_reason_id,
                              category=body.exit_category, note=body.exit_note,
                              competitor=body.competitor) if action == "mark_lost" else None
        result = move_deal(business_id, deal.id,
                           MoveIn(stage_id=target.id, exit=exit_payload), m, user, db)
        return {"ok": True, "deal": result,
                "conversation": conversation_dict(db, c, detail=True, membership=m)}
    raise HTTPException(422, f"Unknown action: {action}")



# ---------------- add to pipeline (deal from conversation) ----------------
class InboxLineItemIn(BaseModel):
    """Existing deal line-item shape, plus currency/recurring_interval
    aliases the inbox modal sends (interval is the stored field)."""
    product_id: str | None = None
    name: str | None = Field(default=None, max_length=240)
    quantity: int = Field(default=1, ge=1, le=100000)
    unit_price_minor: int | None = Field(default=None, ge=0, le=10**12)
    currency: str | None = Field(default=None, min_length=3, max_length=3,
                                 pattern=r"^[A-Z]{3}$")
    interval: str | None = None
    recurring_interval: str | None = None
    discount_percent: int = Field(default=0, ge=0, le=100)
    setup_fee_minor: int | None = Field(default=None, ge=0, le=10**12)
    trial_days: int | None = Field(default=None, ge=0, le=365)


class InboxCreateDealIn(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=10000)
    contact_business_id: str | None = None
    company_id: str | None = None
    pipeline_id: str | None = None
    stage_id: str | None = None
    owner_user_id: str | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3,
                                 pattern=r"^[A-Z]{3}$")
    probability: int | None = Field(default=None, ge=0, le=100)
    expected_close_at: datetime | None = None
    expected_close_date: datetime | None = None  # existing deal field name
    next_action: str | None = Field(default=None, max_length=300)
    next_action_date: datetime | None = None
    next_action_at: datetime | None = None
    source: str | None = Field(default="inbox", max_length=120)
    line_items: list[InboxLineItemIn] = Field(default_factory=list,
                                              max_length=100)
    force: bool = False


class AiSummaryIn(BaseModel):
    mode: str = Field(default="full", pattern=r"^(full|selected)$")
    message_ids: list[str] = Field(default_factory=list, max_length=200)


def _membership_with(db, user, business_id, *permissions):
    """Membership first (non-member = 404, no existence leak), then any-of
    permission check (403)."""
    m = get_membership(db, user, business_id)
    if not any(has_permission(m.role, p) for p in permissions):
        raise HTTPException(403, f"Missing permission: {permissions[0]}")
    return m


def _accessible_conversation(db, user, business_id, conversation_id):
    return _require_conversation_access(
        db, user, get_conversation(db, business_id, conversation_id))


def _active_pipelines(db, business_id):
    return (db.query(Pipeline).filter_by(business_id=business_id,
                                         status="active")
            .filter(Pipeline.deleted_at.is_(None))
            .order_by(Pipeline.sort_order, Pipeline.created_at).all())


def _default_pipeline(db, business_id):
    pipelines = _active_pipelines(db, business_id)
    return next((p for p in pipelines if p.is_default),
                pipelines[0] if pipelines else None)


def _clean_subject(subject):
    text = (subject or "").strip()
    while True:
        stripped = re.sub(r"^(re|fwd?|aw|wg)\s*:\s*", "", text,
                          flags=re.IGNORECASE)
        if stripped == text:
            return text
        text = stripped.strip()


def _default_deal_title(db, conv, cb):
    contact = cb.contact if cb else None
    name = ((f"{contact.first_name} {contact.last_name}".strip()
             or contact.email) if contact
            else (conv.participant_name or conv.participant_email))
    subject = _clean_subject(conv.subject)
    if name and subject:
        return f"{name} — {subject}"[:300]
    return (subject or name or "Inbox lead")[:300]


def _existing_contact_cb(db, business_id, conv, explicit_id):
    """Resolve an existing contact without creating anything: explicit id
    (validated in-business), the conversation's contact, or a contact in
    this business matching the participant email."""
    if explicit_id:
        return get_cb(db, business_id, explicit_id)
    if conv.contact_business_id:
        cb = db.query(ContactBusiness).filter_by(
            id=conv.contact_business_id, business_id=business_id).filter(
            ContactBusiness.deleted_at.is_(None)).first()
        if cb:
            return cb
    if conv.participant_email:
        person = db.query(Contact).filter(
            func.lower(Contact.email) == conv.participant_email.strip().lower()
        ).first()
        if person:
            return db.query(ContactBusiness).filter_by(
                business_id=business_id, contact_id=person.id).filter(
                ContactBusiness.deleted_at.is_(None)).first()
    return None


def _create_participant_contact(db, business_id, conv, company_id):
    """Participant-only conversation: find-or-create the person (stored
    once globally) + this business's contact record, like inbox sync
    with create_contacts on. Caller checked contacts.edit."""
    email = (conv.participant_email or "").strip().lower()
    if not email or "@" not in email:
        return None
    person = db.query(Contact).filter(
        func.lower(Contact.email) == email).first()
    if not person:
        parts = (conv.participant_name or "").strip().split(" ", 1)
        person = Contact(first_name=parts[0][:120] if parts else "",
                         last_name=parts[1][:120] if len(parts) > 1 else "",
                         email=email)
        db.add(person); db.flush()
    cb = db.query(ContactBusiness).filter_by(
        business_id=business_id, contact_id=person.id).first()
    if cb:  # soft-deleted record: revive rather than duplicate (unique pair)
        cb.deleted_at = None
        if company_id and not cb.company_id:
            cb.company_id = company_id
    else:
        cb = ContactBusiness(business_id=business_id, contact_id=person.id,
                             company_id=company_id, source="inbox",
                             lifecycle_stage="lead")
        db.add(cb)
    db.flush()
    return cb


def _contact_option(db, conv, cb):
    if cb:
        contact = cb.contact
        company = db.get(Company, cb.company_id) if cb.company_id else None
        return {"id": cb.id, "contact_business_id": cb.id,
                "name": (f"{contact.first_name} {contact.last_name}".strip()
                         or contact.email) if contact else None,
                "email": contact.email if contact else None,
                "company_id": cb.company_id,
                "company_name": company.name if company else None}
    return {"id": None, "contact_business_id": None,
            "name": conv.participant_name, "email": conv.participant_email,
            "company_id": None, "company_name": None}


@router.get(B + "/conversations/{conversation_id}/deal-options")
def conversation_deal_options(business_id: str, conversation_id: str,
                              user: User = Depends(current_user),
                              db: Session = Depends(get_db)):
    """Everything the Add-to-pipeline modal needs in one call. All options
    are always returned; defaults auto-select the default/first pipeline,
    its first stage, the current user as owner, the contact's company
    (or the only company), and a title from subject/contact."""
    m = _membership_with(db, user, business_id, "inbox.view", "inbox.edit")
    if not (has_permission(m.role, "deals.view")
            or has_permission(m.role, "deals.edit")):
        raise HTTPException(403, "Missing permission: deals.view")
    conv = _accessible_conversation(db, user, business_id, conversation_id)
    pipelines = _active_pipelines(db, business_id)
    default_pipeline = next((p for p in pipelines if p.is_default),
                            pipelines[0] if pipelines else None)
    default_stage = (default_pipeline.stages[0]
                     if default_pipeline and default_pipeline.stages
                     else None)
    products = (db.query(Product).filter_by(business_id=business_id,
                                            is_active=True)
                .filter(Product.deleted_at.is_(None))
                .order_by(Product.sort_order, Product.name).all())
    members = db.query(Membership).filter_by(business_id=business_id).all()
    owners = []
    for member in members:
        member_user = db.get(User, member.user_id)
        if member_user:
            owners.append({"id": member_user.id,
                           "user_id": member_user.id,
                           "name": member_user.name,
                           "email": member_user.email,
                           "role": member.role})
    owners.sort(key=lambda o: o["name"].lower())
    companies = (db.query(Company).filter_by(business_id=business_id)
                 .filter(Company.deleted_at.is_(None))
                 .order_by(Company.name).limit(500).all())
    cb = _existing_contact_cb(db, business_id, conv, None)
    contact = _contact_option(db, conv, cb)
    business = db.get(Business, business_id)
    default_company_id = contact["company_id"] or (
        companies[0].id if len(companies) == 1 else None)
    return {
        "pipelines": [serialize_pipeline(db, p) for p in pipelines],
        "products": [serialize_product(p) for p in products],
        "owners": owners,
        "members": owners,
        "companies": [{"id": c.id, "name": c.name, "domain": c.domain,
                       "industry": c.industry, "website": c.website}
                      for c in companies],
        "contact": contact,
        "defaults": {
            "pipeline_id": default_pipeline.id if default_pipeline else None,
            "stage_id": default_stage.id if default_stage else None,
            "owner_user_id": user.id,
            "company_id": default_company_id,
            "contact_business_id": contact["contact_business_id"],
            "title": _default_deal_title(db, conv, cb),
            "description": None,
            "probability": default_stage.probability if default_stage else None,
            "currency": business.currency if business else "EUR",
            "source": "inbox",
        },
    }


@router.post(B + "/conversations/{conversation_id}/create-deal",
             status_code=201)
def conversation_create_deal(business_id: str, conversation_id: str,
                             body: InboxCreateDealIn = InboxCreateDealIn(),
                             user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    """Create a deal from a conversation and link it. Omitted fields fall
    back to the deal-options defaults. An existing OPEN deal for the same
    contact in the same pipeline is a 409 unless force=true."""
    m = _membership_with(db, user, business_id, "inbox.view", "inbox.edit")
    if not has_permission(m.role, "deals.edit"):
        raise HTTPException(403, "Missing permission: deals.edit")
    conv = _accessible_conversation(db, user, business_id, conversation_id)

    pipeline = (get_pipeline(db, business_id, body.pipeline_id)
                if body.pipeline_id
                else _default_pipeline(db, business_id))
    if not pipeline:
        raise HTTPException(422, "No pipeline in this business")
    if pipeline.status != "active":
        raise HTTPException(422, "Pipeline is archived")
    if not pipeline.stages:
        raise HTTPException(422, "Pipeline has no stages")
    stage = (get_stage(db, business_id, pipeline.id, body.stage_id)
             if body.stage_id else pipeline.stages[0])
    check_company(db, business_id, body.company_id)
    check_owner(db, business_id, body.owner_user_id)

    cb = _existing_contact_cb(db, business_id, conv,
                              body.contact_business_id)
    if cb and not body.force:
        existing = (db.query(Deal).filter_by(
            business_id=business_id, pipeline_id=pipeline.id,
            contact_business_id=cb.id, status="open")
            .filter(Deal.deleted_at.is_(None))
            .order_by(Deal.updated_at.desc()).all())
        if existing:
            return JSONResponse(status_code=409, content={"detail": {
                "message": "An open deal for this contact already exists "
                           "in this pipeline",
                "existing_deals": [{
                    "id": d.id, "title": d.title,
                    "pipeline_id": d.pipeline_id, "stage_id": d.stage_id,
                    "stage_name": (db.get(PipelineStage, d.stage_id).name
                                   if db.get(PipelineStage, d.stage_id)
                                   else None),
                } for d in existing]}})

    company_id = body.company_id or (cb.company_id if cb else None)
    if not cb and has_permission(m.role, "contacts.edit"):
        cb = _create_participant_contact(db, business_id, conv, company_id)
        if cb and not company_id:
            company_id = cb.company_id

    # Deal currency: explicit, else first line item, else its product,
    # else the business currency. Line items must match it (money rules).
    currency = body.currency
    if not currency and body.line_items:
        currency = next((li.currency for li in body.line_items
                         if li.currency), None)
    if not currency and body.line_items:
        for li in body.line_items:
            if li.product_id:
                product = db.query(Product).filter_by(
                    id=li.product_id, business_id=business_id).filter(
                    Product.deleted_at.is_(None)).first()
                if product:
                    currency = product.currency
                    break
    if not currency:
        business = db.get(Business, business_id)
        currency = business.currency if business else "EUR"
    line_items = []
    for li in body.line_items:
        if li.currency and li.currency != currency:
            raise HTTPException(
                422, f"Line item currency {li.currency} does not match "
                     f"deal currency {currency}")
        interval = li.interval or li.recurring_interval
        if interval == "none":
            interval = "one_time"
        line_items.append(LineItemIn(
            product_id=li.product_id, name=li.name, quantity=li.quantity,
            unit_price_minor=li.unit_price_minor, interval=interval,
            discount_percent=li.discount_percent,
            setup_fee_minor=li.setup_fee_minor, trial_days=li.trial_days))

    title = (body.title or "").strip() or _default_deal_title(db, conv, cb)
    result = create_deal(business_id, DealIn(
        title=title[:300],
        description=(body.description.strip() or None)
        if body.description else None,
        pipeline_id=pipeline.id, stage_id=stage.id,
        contact_business_id=cb.id if cb else None,
        company_id=company_id,
        owner_user_id=body.owner_user_id or user.id,
        currency=currency, probability=body.probability,
        expected_close_date=body.expected_close_at
        or body.expected_close_date,
        source=(body.source or "inbox").strip() or "inbox",
        next_action=body.next_action,
        next_action_date=body.next_action_date or body.next_action_at,
        line_items=line_items), m, user, db)
    # create_deal committed; link the conversation + timeline in one go.
    conv = get_conversation(db, business_id, conversation_id)
    conv.deal_id = result["id"]
    if cb and not conv.contact_business_id:
        conv.contact_business_id = cb.id
    db.add(TimelineEvent(
        business_id=business_id,
        contact_business_id=cb.id if cb else None,
        company_id=company_id, actor_user_id=user.id,
        event_type="inbox_deal_created",
        title=f"Deal created from inbox: {result['title']}"[:300],
        details=json.dumps({"conversation_id": conv.id,
                            "deal_id": result["id"],
                            "pipeline_id": pipeline.id,
                            "stage_id": stage.id})))
    audit(db, business_id=business_id, actor_id=user.id,
          action="inbox.deal_created", entity_type="deal",
          entity_id=result["id"],
          details={"conversation_id": conv.id, "pipeline_id": pipeline.id,
                   "stage_id": stage.id, "forced": body.force})
    db.commit()
    return {**result, "conversation_id": conv.id}


@router.post(B + "/conversations/{conversation_id}/ai-summary")
def conversation_ai_summary(business_id: str, conversation_id: str,
                            body: AiSummaryIn = AiSummaryIn(),
                            user: User = Depends(current_user),
                            db: Session = Depends(get_db)):
    """AI summary of the full thread or selected messages, for prefilling
    the deal description. Not configured is a 200 with configured=false
    and a fallback excerpt (never fake AI text)."""
    m = _membership_with(db, user, business_id, "inbox.view", "inbox.edit")
    if not has_permission(m.role, "ai.use"):
        raise HTTPException(403, "Missing permission: ai.use")
    conv = _accessible_conversation(db, user, business_id, conversation_id)
    query = db.query(InboxMessage).filter_by(
        business_id=business_id, conversation_id=conv.id).filter(
        InboxMessage.direction.in_(("inbound", "outbound")))
    if body.mode == "selected":
        ids = list(dict.fromkeys(body.message_ids))
        if not ids:
            raise HTTPException(
                422, "message_ids is required when mode is selected")
        messages = query.filter(InboxMessage.id.in_(ids)).order_by(
            InboxMessage.created_at).all()
        if len(messages) != len(ids):
            raise HTTPException(
                422, "Message not found in this conversation")
    else:
        messages = query.order_by(InboxMessage.created_at).all()
    if not messages:
        raise HTTPException(422, "No messages to summarize")
    try:
        out = ai_service.conversation_summary(db, conv, user.id, messages)
    except ai_service.AiError as exc:
        db.commit()  # persist usage log for the failed attempt
        raise HTTPException(exc.status, str(exc))
    audit(db, business_id=business_id, actor_id=user.id,
          action="inbox.ai_summary", entity_type="conversation",
          entity_id=conv.id,
          details={"mode": body.mode, "message_count": len(messages),
                   "configured": out["configured"],
                   "truncated": out["truncated"]})
    db.commit()
    return {**out, "mode": body.mode, "conversation_id": conv.id}


# ---------------- notifications + unread ----------------
@router.get("/api/v1/inbox/unread-count")
def unread_count(user: User = Depends(current_user), db: Session = Depends(get_db)):
    memberships = [m for m in db.query(Membership).filter_by(user_id=user.id).all()
                   if has_permission(m.role, "inbox.view")]
    business_ids = [m.business_id for m in memberships]
    notifications = db.query(Notification).filter_by(
        user_id=user.id, is_read=False).count()
    return {"unread_conversations": _unread_total(db, user, business_ids),
            "unread_notifications": notifications}


@router.get("/api/v1/inbox/notifications")
def list_notifications(limit: int = Query(default=30, ge=1, le=100),
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    rows = db.query(Notification).filter_by(user_id=user.id).order_by(
        Notification.created_at.desc()).limit(limit).all()
    return [{"id": n.id, "business_id": n.business_id, "type": n.notification_type,
             "title": n.title, "body": n.body, "entity_type": n.entity_type,
             "entity_id": n.entity_id, "link_url": n.link_url,
             "is_read": n.is_read,
             "created_at": iso(n.created_at)} for n in rows]


@router.post("/api/v1/inbox/notifications/{notification_id}/read")
def read_notification(notification_id: str, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    n = db.query(Notification).filter_by(id=notification_id, user_id=user.id).first()
    if not n:
        raise HTTPException(404, "Notification not found")
    n.is_read = True; db.commit()
    return {"ok": True}


@router.post("/api/v1/inbox/notifications/read-all")
def read_all_notifications(user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    db.query(Notification).filter_by(user_id=user.id, is_read=False).update(
        {"is_read": True})
    db.commit()
    return {"ok": True}


# ---------------- public inbound webhook ----------------
@router.post("/api/v1/public/inbox/webhooks/{business_id}")
async def inbound_webhook(business_id: str, request: Request,
                          x_webhook_secret: str | None = Header(default=None),
                          db: Session = Depends(get_db)):
    secret = get_settings().email_webhook_secret
    if not secret:
        raise HTTPException(503, "Webhook secret not configured")
    if not x_webhook_secret or not hmac.compare_digest(x_webhook_secret, secret):
        raise HTTPException(401, "Invalid webhook secret")
    if not db.get(Business, business_id):
        raise HTTPException(404, "Business not found")
    body = await request.json()
    mailbox = None
    if body.get("mailbox_id"):
        mailbox = db.query(Mailbox).filter_by(id=body["mailbox_id"],
                                              business_id=business_id).first()
        if not mailbox:
            raise HTTPException(422, "Mailbox not found in this business")
    if body.get("raw_email"):
        raw = body["raw_email"]
        raw_bytes = base64.b64decode(raw) if body.get("raw_email_base64") \
            else str(raw).encode()
        data = parse_raw_email(raw_bytes)
    else:
        data = body
    if mailbox is None:
        from ..inbox_service import normalize_inbound
        routed = route_inbound_by_to(db, normalize_inbound(data)["to"])
        if routed:
            business_id, mailbox = routed
    result = process_inbound(
        db, business_id, data, mailbox=mailbox,
        create_contacts=bool(body.get("create_contacts")
                             or (mailbox.create_contacts if mailbox else False)))
    db.commit()
    return {"ok": True, **result}
