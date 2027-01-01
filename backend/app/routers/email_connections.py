"""Email connections API (All-Businesses Settings, owner/admin only) +
available identities + SES/SNS webhook. Contract fixed for the frontend;
secrets are write-only and never returned (has_* booleans only)."""
import hmac, json

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user, get_membership
from ..email_connections_service import (
    admin_business_ids, assignment_dict, assignments_of, can_access_mailbox,
    confirm_sns_subscription, connection_dict, connection_locked,
    connection_visible, dns_check, identity_dict, identity_locked,
    identity_visible, is_admin_of, normalize_connection, process_ses_notification,
    send_via_identity, sync_connection_shadows, sync_identity_shadows,
    test_connection, verify_sns_signature)
from ..email_service import encrypt_secret, now
from ..models import (Business, EmailConnection, EmailIdentity,
                      EmailIdentityAssignment, Mailbox, Membership,
                      SendingAccount, User)
from ..permissions import has_permission
from ..system_log_service import log_system_event

router = APIRouter(tags=["email-connections"])


# ---------------- schemas ----------------
class ConnectionIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    provider: str | None = None
    host: str | None = Field(default=None, max_length=240)
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=240)
    password: str | None = Field(default=None, max_length=1000)
    use_tls: bool | None = None
    use_ssl: bool | None = None
    region: str | None = Field(default=None, max_length=40)
    configuration_set: str | None = Field(default=None, max_length=120)
    access_key_id: str | None = Field(default=None, max_length=500)
    secret_access_key: str | None = Field(default=None, max_length=1000)
    is_active: bool | None = None
    imap_host: str | None = Field(default=None, max_length=240)
    imap_port: int | None = Field(default=None, ge=1, le=65535)
    imap_username: str | None = Field(default=None, max_length=240)
    imap_password: str | None = Field(default=None, max_length=1000)
    imap_use_ssl: bool | None = None
    imap_folder: str | None = Field(default=None, max_length=120)
    clear_password: bool = False
    clear_access_key: bool = False
    clear_secret_key: bool = False
    clear_imap_password: bool = False


class IdentityIn(BaseModel):
    connection_id: str
    name: str = Field(min_length=1, max_length=160)
    from_name: str = Field(default="", max_length=160)
    from_email: EmailStr
    reply_to: EmailStr | None = None
    signature: str | None = Field(default=None, max_length=5000)
    daily_limit: int = Field(default=50, ge=0, le=100000)
    warmup_enabled: bool = False
    warmup_start_cap: int = Field(default=10, ge=0, le=100000)
    warmup_daily_increment: int = Field(default=5, ge=0, le=100000)
    is_active: bool = True
    is_system: bool = False


class IdentityPatch(BaseModel):
    connection_id: str | None = None
    name: str | None = Field(default=None, min_length=1, max_length=160)
    from_name: str | None = Field(default=None, max_length=160)
    from_email: EmailStr | None = None
    reply_to: EmailStr | None = None
    signature: str | None = Field(default=None, max_length=5000)
    daily_limit: int | None = Field(default=None, ge=0, le=100000)
    warmup_enabled: bool | None = None
    warmup_start_cap: int | None = Field(default=None, ge=0, le=100000)
    warmup_daily_increment: int | None = Field(default=None, ge=0, le=100000)
    is_active: bool | None = None
    is_system: bool | None = None


class AssignmentIn(BaseModel):
    business_id: str
    user_id: str | None = None
    can_campaign: bool = False
    can_inbox: bool = False
    can_transactional: bool = False
    is_default_campaign: bool = False
    is_default_inbox: bool = False
    is_default_transactional: bool = False


class AssignmentsIn(BaseModel):
    assignments: list[AssignmentIn] = Field(default_factory=list, max_length=200)


class TestConnectionIn(BaseModel):
    identity_id: str | None = None


class TestSendIn(BaseModel):
    identity_id: str
    to_email: EmailStr


class DnsCheckIn(BaseModel):
    selector: str | None = Field(default=None, max_length=80)


# ---------------- helpers ----------------
def require_admin(db: Session, user: User) -> set[str]:
    admin_ids = admin_business_ids(db, user)
    if not admin_ids:
        raise HTTPException(403, "Email connections are managed by owner/admin only")
    return admin_ids


def get_connection(db, connection_id, admin_ids) -> EmailConnection:
    conn = db.get(EmailConnection, connection_id)
    if not conn or not connection_visible(db, conn, admin_ids):
        raise HTTPException(404, "Email connection not found")
    return conn


def get_identity(db, identity_id, admin_ids) -> EmailIdentity:
    ident = db.get(EmailIdentity, identity_id)
    if not ident or not identity_visible(db, ident, admin_ids):
        raise HTTPException(404, "Email identity not found")
    return ident


def _apply_connection(conn: EmailConnection, body: ConnectionIn, creating: bool):
    data = body.model_dump(exclude_unset=not creating)
    secrets = {"password": "password_encrypted",
               "access_key_id": "access_key_encrypted",
               "secret_access_key": "secret_key_encrypted",
               "imap_password": "imap_password_encrypted"}
    for field, column in secrets.items():
        value = data.pop(field, None)
        if value:  # blank/absent keeps existing
            setattr(conn, column, encrypt_secret(value))
    for flag, column in (("clear_password", "password_encrypted"),
                         ("clear_access_key", "access_key_encrypted"),
                         ("clear_secret_key", "secret_key_encrypted"),
                         ("clear_imap_password", "imap_password_encrypted")):
        if data.pop(flag, False):
            setattr(conn, column, None)
    for key, value in data.items():
        if value is None and key in {"name", "provider"}:
            continue
        if value is None and not creating and key not in {"username", "region",
                "configuration_set", "imap_host", "imap_username"}:
            continue
        if value is None and creating:
            continue  # model defaults
        setattr(conn, key, value)
    if creating and conn.host is None:
        conn.host = "localhost"
    try:
        normalize_connection(conn)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def _set_system(db, ident: EmailIdentity, user: User):
    """Make ident the single system identity; strip campaign rights."""
    for other in db.query(EmailIdentity).filter_by(is_system=True).all():
        if other.id != ident.id:
            other.is_system = False
            audit(db, actor_id=user.id, action="email.system_identity_cleared",
                  entity_type="email_identity", entity_id=other.id)
    ident.is_system = True
    for a in assignments_of(db, ident.id):
        a.can_campaign = False
        a.is_default_campaign = False
    audit(db, actor_id=user.id, action="email.system_identity_set",
          entity_type="email_identity", entity_id=ident.id,
          details={"from_email": ident.from_email})


# ---------------- read all ----------------
@router.get("/api/v1/email-connections")
def list_email_connections(user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    connections = [c for c in db.query(EmailConnection).filter(
        EmailConnection.deleted_at.is_(None)).order_by(EmailConnection.created_at).all()
        if connection_visible(db, c, admin_ids)]
    identities = [i for i in db.query(EmailIdentity).filter(
        EmailIdentity.deleted_at.is_(None)).order_by(EmailIdentity.created_at).all()
        if identity_visible(db, i, admin_ids)]
    assignments = [a for i in identities for a in assignments_of(db, i.id)
                   if a.business_id in admin_ids]
    businesses = [b for b in db.query(Business).filter(
        Business.deleted_at.is_(None)).order_by(Business.name).all()
        if b.id in admin_ids]
    member_rows = db.query(Membership).filter(
        Membership.business_id.in_(admin_ids)).all()
    users: dict[str, dict] = {}
    for m in member_rows:
        u = db.get(User, m.user_id)
        if not u or not u.is_active:
            continue
        entry = users.setdefault(u.id, {"id": u.id, "name": u.name,
                                        "email": u.email, "memberships": []})
        entry["memberships"].append({"business_id": m.business_id, "role": m.role})
    system = next((i for i in identities if i.is_system), None)
    return {"connections": [connection_dict(c) for c in connections],
            "identities": [identity_dict(db, i, admin_ids) for i in identities],
            "assignments": [assignment_dict(db, a) for a in assignments],
            "businesses": [{"id": b.id, "name": b.name, "slug": b.slug}
                           for b in businesses],
            "users": sorted(users.values(), key=lambda x: x["name"]),
            "system_identity_id": system.id if system else None}


# ---------------- identities (before /{id} routes) ----------------
@router.post("/api/v1/email-connections/identities", status_code=201)
def create_identity(body: IdentityIn, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    conn = get_connection(db, body.connection_id, admin_ids)
    if connection_locked(db, conn, admin_ids):
        raise HTTPException(403, "Connection is assigned to a business you do not admin")
    ident = EmailIdentity(
        connection_id=conn.id, name=body.name, from_name=body.from_name,
        from_email=str(body.from_email).lower(),
        reply_to=str(body.reply_to).lower() if body.reply_to else None,
        signature=body.signature, daily_limit=body.daily_limit,
        warmup_enabled=body.warmup_enabled, warmup_start_cap=body.warmup_start_cap,
        warmup_daily_increment=body.warmup_daily_increment,
        warmup_started_at=now() if body.warmup_enabled else None,
        is_active=body.is_active, health_status=conn.health_status)
    db.add(ident); db.flush()
    if body.is_system:
        _set_system(db, ident, user)
    audit(db, actor_id=user.id, action="email.identity_created",
          entity_type="email_identity", entity_id=ident.id,
          details={"from_email": ident.from_email, "connection_id": conn.id,
                   "is_system": ident.is_system})
    db.commit()
    return identity_dict(db, ident, admin_ids)


@router.patch("/api/v1/email-connections/identities/{identity_id}")
def patch_identity(identity_id: str, body: IdentityPatch,
                   user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    ident = get_identity(db, identity_id, admin_ids)
    if identity_locked(db, ident, admin_ids):
        raise HTTPException(403, "Identity is assigned to a business you do not admin")
    data = body.model_dump(exclude_unset=True)
    if data.get("connection_id"):
        conn = get_connection(db, data["connection_id"], admin_ids)
        if connection_locked(db, conn, admin_ids):
            raise HTTPException(403, "Connection is assigned to a business you do not admin")
    make_system = data.pop("is_system", None)
    for key, value in data.items():
        if key in {"from_email", "reply_to"} and value:
            value = str(value).lower()
        setattr(ident, key, value)
    if ident.warmup_enabled and not ident.warmup_started_at:
        ident.warmup_started_at = now()
    if make_system is True and not ident.is_system:
        _set_system(db, ident, user)
    elif make_system is False and ident.is_system:
        ident.is_system = False
        audit(db, actor_id=user.id, action="email.system_identity_cleared",
              entity_type="email_identity", entity_id=ident.id)
    audit(db, actor_id=user.id, action="email.identity_updated",
          entity_type="email_identity", entity_id=ident.id,
          details={"fields": sorted(data.keys())})
    db.flush()
    sync_identity_shadows(db, ident)
    db.commit()
    return identity_dict(db, ident, admin_ids)


@router.delete("/api/v1/email-connections/identities/{identity_id}")
def delete_identity(identity_id: str, user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    ident = get_identity(db, identity_id, admin_ids)
    if identity_locked(db, ident, admin_ids):
        raise HTTPException(403, "Identity is assigned to a business you do not admin")
    ident.deleted_at = now()
    ident.is_active = False
    ident.is_system = False
    audit(db, actor_id=user.id, action="email.identity_deleted",
          entity_type="email_identity", entity_id=ident.id)
    db.flush()
    sync_identity_shadows(db, ident)  # deactivates shadows, keeps history
    db.commit()
    return {"deleted": True}


@router.put("/api/v1/email-connections/identities/{identity_id}/assignments")
def put_assignments(identity_id: str, body: AssignmentsIn,
                    user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    ident = get_identity(db, identity_id, admin_ids)
    # Validate everything before mutating.
    seen: set[tuple] = set()
    defaults = {"campaign": set(), "transactional": set(), "inbox": set()}
    for row in body.assignments:
        if row.business_id not in admin_ids:
            raise HTTPException(403, "You can only assign businesses you admin")
        key = (row.business_id, row.user_id)
        if key in seen:
            raise HTTPException(422, "Duplicate assignment for business/user")
        seen.add(key)
        if not (row.can_campaign or row.can_inbox or row.can_transactional):
            raise HTTPException(422, "Assignment must allow at least one purpose")
        if ident.is_system and row.can_campaign:
            raise HTTPException(422, "The system identity cannot have campaign assignments")
        if row.can_inbox and not row.user_id:
            raise HTTPException(422, "Inbox assignments require a user_id")
        if row.user_id:
            member = db.query(Membership).filter_by(
                business_id=row.business_id, user_id=row.user_id).first()
            if not member:
                raise HTTPException(422, "User is not a member of that business")
        for purpose, flag, can in (
                ("campaign", row.is_default_campaign, row.can_campaign),
                ("transactional", row.is_default_transactional, row.can_transactional),
                ("inbox", row.is_default_inbox, row.can_inbox)):
            if flag and not can:
                raise HTTPException(422, f"Default {purpose} requires can_{purpose}")
            if flag:
                scope = (row.business_id, row.user_id) if purpose == "inbox" \
                    else (row.business_id,)
                if scope in defaults[purpose]:
                    raise HTTPException(422, f"Multiple default {purpose} assignments")
                defaults[purpose].add(scope)
    # Replace assignments inside admin scope; preserve foreign businesses.
    for old in assignments_of(db, ident.id):
        if old.business_id in admin_ids:
            db.delete(old)
    db.flush()
    for row in body.assignments:
        db.add(EmailIdentityAssignment(identity_id=ident.id, **row.model_dump()))
    db.flush()
    # Defaults are unique per business/purpose: clear other identities'.
    for row in body.assignments:
        for purpose, flag in (("campaign", "is_default_campaign"),
                              ("transactional", "is_default_transactional"),
                              ("inbox", "is_default_inbox")):
            if not getattr(row, f"is_default_{purpose}"):
                continue
            others = db.query(EmailIdentityAssignment).filter(
                EmailIdentityAssignment.business_id == row.business_id,
                EmailIdentityAssignment.identity_id != ident.id,
                getattr(EmailIdentityAssignment, flag).is_(True)).all()
            for other in others:
                if purpose == "inbox" and other.user_id != row.user_id:
                    continue
                setattr(other, flag, False)
    audit(db, actor_id=user.id, action="email.identity_assignments_updated",
          entity_type="email_identity", entity_id=ident.id,
          details={"assignments": [r.model_dump() for r in body.assignments]})
    db.flush()
    sync_identity_shadows(db, ident)
    db.commit()
    return identity_dict(db, ident, admin_ids)


@router.post("/api/v1/email-connections/identities/{identity_id}/dns-check")
def identity_dns_check(identity_id: str, body: DnsCheckIn | None = None,
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    ident = get_identity(db, identity_id, admin_ids)
    return dns_check(ident, body.selector if body else None)


# ---------------- connections CRUD ----------------
@router.post("/api/v1/email-connections", status_code=201)
def create_connection(body: ConnectionIn, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    require_admin(db, user)
    if not body.name:
        raise HTTPException(422, "name is required")
    conn = EmailConnection(name=body.name)
    _apply_connection(conn, body, creating=True)
    db.add(conn); db.flush()
    audit(db, actor_id=user.id, action="email.connection_created",
          entity_type="email_connection", entity_id=conn.id,
          details={"name": conn.name, "provider": conn.provider, "host": conn.host})
    db.commit()
    return connection_dict(conn)


@router.patch("/api/v1/email-connections/{connection_id}")
def patch_connection(connection_id: str, body: ConnectionIn,
                     user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    conn = get_connection(db, connection_id, admin_ids)
    if connection_locked(db, conn, admin_ids):
        raise HTTPException(403, "Connection is assigned to a business you do not admin")
    _apply_connection(conn, body, creating=False)
    audit(db, actor_id=user.id, action="email.connection_updated",
          entity_type="email_connection", entity_id=conn.id,
          details={"name": conn.name, "provider": conn.provider, "host": conn.host,
                   "secrets_changed": bool(body.password or body.access_key_id
                                           or body.secret_access_key
                                           or body.imap_password)})
    db.flush()
    sync_connection_shadows(db, conn)  # propagates credentials to shadows
    db.commit()
    return connection_dict(conn)


@router.delete("/api/v1/email-connections/{connection_id}")
def delete_connection(connection_id: str, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    conn = get_connection(db, connection_id, admin_ids)
    if connection_locked(db, conn, admin_ids):
        raise HTTPException(403, "Connection is assigned to a business you do not admin")
    conn.deleted_at = now()
    conn.is_active = False
    for ident in db.query(EmailIdentity).filter_by(connection_id=conn.id).all():
        ident.is_active = False
        if ident.is_system:
            ident.is_system = False
    audit(db, actor_id=user.id, action="email.connection_deleted",
          entity_type="email_connection", entity_id=conn.id)
    db.flush()
    sync_connection_shadows(db, conn)
    db.commit()
    return {"deleted": True}


@router.post("/api/v1/email-connections/{connection_id}/test-connection")
def test_connection_endpoint(connection_id: str, body: TestConnectionIn | None = None,
                             user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    conn = get_connection(db, connection_id, admin_ids)
    ident = None
    if body and body.identity_id:
        ident = get_identity(db, body.identity_id, admin_ids)
        if ident.connection_id != conn.id:
            raise HTTPException(422, "Identity does not belong to this connection")
    try:
        test_connection(conn, ident)
        conn.health_status, conn.health_message = "ok", "Connection OK"
        ok, message = True, "Connection OK"
    except Exception as exc:
        conn.health_status = "error"
        conn.health_message = str(exc)[:500]
        ok, message = False, str(exc)[:500]
        log_system_event(db, level="error", source="email",
                         message=f"Email connection test failed "
                                 f"({conn.provider}): {exc}",
                         exc=exc, user_id=user.id,
                         context={"connection_id": conn.id,
                                  "provider": conn.provider,
                                  "host": conn.host,
                                  "imap_host": conn.imap_host})
    conn.last_checked_at = now()
    for row in db.query(EmailIdentity).filter_by(connection_id=conn.id).all():
        row.health_status = conn.health_status
    audit(db, actor_id=user.id, action="email.connection_tested",
          entity_type="email_connection", entity_id=conn.id, details={"ok": ok})
    db.flush()
    sync_connection_shadows(db, conn)
    db.commit()
    return {"ok": ok, "message": message, "health_status": conn.health_status}


@router.post("/api/v1/email-connections/{connection_id}/test-send")
def test_send_endpoint(connection_id: str, body: TestSendIn,
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    admin_ids = require_admin(db, user)
    conn = get_connection(db, connection_id, admin_ids)
    ident = get_identity(db, body.identity_id, admin_ids)
    if ident.connection_id != conn.id:
        raise HTTPException(422, "Identity does not belong to this connection")
    try:
        send_via_identity(db, ident, str(body.to_email),
                          "Test email from Agency CRM",
                          "This is a test email from your email connection.")
        ok, message = True, f"Test email sent to {body.to_email}"
        conn.health_status, conn.health_message = "ok", "Test send OK"
    except Exception as exc:
        ok, message = False, str(exc)[:500]
        conn.health_status, conn.health_message = "error", message
        log_system_event(db, level="error", source="email",
                         message=f"Email connection test send failed "
                                 f"({conn.provider}): {exc}",
                         exc=exc, user_id=user.id,
                         context={"connection_id": conn.id,
                                  "identity_id": ident.id,
                                  "provider": conn.provider})
    conn.last_checked_at = now()
    audit(db, actor_id=user.id, action="email.connection_test_send",
          entity_type="email_connection", entity_id=conn.id,
          details={"ok": ok, "to": str(body.to_email), "identity_id": ident.id})
    db.commit()
    return {"ok": ok, "message": message}


# ---------------- available identities ----------------
@router.get("/api/v1/email-identities/available")
def available_identities(business_id: str, purpose: str = Query(default="campaign"),
                         user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    if purpose not in {"campaign", "inbox", "transactional"}:
        raise HTTPException(422, "purpose must be campaign, inbox or transactional")
    member = get_membership(db, user, business_id)
    needed = {"campaign": "email.send", "inbox": "inbox.view",
              "transactional": "email.send"}[purpose]
    if not has_permission(member.role, needed) and not (
            purpose == "transactional" and has_permission(member.role, "inbox.send")):
        raise HTTPException(403, f"Missing permission: {needed}")
    admin = member.role in {"owner", "admin"}
    flag = {"campaign": "can_campaign", "inbox": "can_inbox",
            "transactional": "can_transactional"}[purpose]
    default_flag = f"is_default_{purpose}"
    items = []
    rows = db.query(EmailIdentityAssignment).filter_by(business_id=business_id).all()
    for a in rows:
        if not getattr(a, flag):
            continue
        if purpose == "inbox":
            if not admin and a.user_id != user.id and not (a.user_id is None and a.is_legacy):
                continue
        elif a.user_id not in (None, user.id):
            continue
        ident = db.get(EmailIdentity, a.identity_id)
        if not ident or ident.deleted_at or not ident.is_active or ident.is_system:
            continue
        conn = db.get(EmailConnection, ident.connection_id)
        if not conn or conn.deleted_at or not conn.is_active:
            continue
        account = db.query(SendingAccount).filter_by(
            business_id=business_id, email_identity_id=ident.id, is_active=True).filter(
            SendingAccount.deleted_at.is_(None)).first()
        mailbox = None
        if purpose == "inbox":
            boxes = db.query(Mailbox).filter_by(
                business_id=business_id, email_identity_id=ident.id,
                is_active=True).filter(Mailbox.deleted_at.is_(None)).all()
            mailbox = next((b for b in boxes
                            if can_access_mailbox(db, user, b)
                            and (admin or b.assignment_user_id in (None, user.id))), None)
            if mailbox is None and not admin:
                continue
        items.append({"identity_id": ident.id,
                      "sending_account_id": account.id if account else None,
                      "mailbox_id": mailbox.id if mailbox else None,
                      "name": ident.name, "from_name": ident.from_name,
                      "from_email": ident.from_email, "reply_to": ident.reply_to,
                      "signature": ident.signature, "business_id": business_id,
                      "purpose": purpose,
                      "is_default": bool(getattr(a, default_flag)),
                      "health_status": ident.health_status})
    # Dedupe (business-wide + user-specific rows for same identity).
    deduped: dict[str, dict] = {}
    for item in items:
        existing = deduped.get(item["identity_id"])
        if existing is None or item["is_default"]:
            deduped[item["identity_id"]] = item
    return {"items": sorted(deduped.values(),
                            key=lambda x: (not x["is_default"], x["name"]))}


# ---------------- SES / SNS webhook ----------------
@router.post("/api/v1/public/email/ses-webhook")
async def ses_webhook(request: Request,
                      x_webhook_secret: str | None = Header(default=None),
                      db: Session = Depends(get_db)):
    """Amazon SES notifications via SNS. Authenticated by real SNS signature
    validation (cert from sns.*.amazonaws.com) and optional topic allowlist
    (SES_SNS_TOPIC_ARNS); X-Webhook-Secret == EMAIL_WEBHOOK_SECRET is an
    accepted alternative for manual/testing setups."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(422, "Invalid JSON body")
    if not isinstance(body, dict):
        raise HTTPException(422, "Invalid SNS payload")
    settings = get_settings()
    secret_ok = bool(settings.email_webhook_secret and x_webhook_secret
                     and hmac.compare_digest(x_webhook_secret,
                                             settings.email_webhook_secret))
    if not secret_ok and not verify_sns_signature(body):
        raise HTTPException(401, "Invalid SNS signature")
    allowed_topics = {t.strip() for t in settings.ses_sns_topic_arns.split(",") if t.strip()}
    if allowed_topics and body.get("TopicArn") not in allowed_topics:
        raise HTTPException(403, "SNS topic not allowed")
    msg_type = body.get("Type")
    if msg_type == "SubscriptionConfirmation":
        confirmed = confirm_sns_subscription(body)
        return {"ok": confirmed, "type": "subscription_confirmation"}
    if msg_type != "Notification":
        return {"ok": True, "ignored": msg_type}
    raw_message = body.get("Message") or "{}"
    try:
        message = json.loads(raw_message) if isinstance(raw_message, str) else raw_message
    except Exception:
        raise HTTPException(422, "Invalid SES notification message")
    result = process_ses_notification(db, message)
    db.commit()
    return result
