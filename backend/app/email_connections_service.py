"""Email connections: global Connection -> Identity -> Assignments.

Owner/admin (of at least one business) manage connections in All-Businesses
settings. Assignments are only manageable for businesses the admin belongs
to as owner/admin; assignments for other businesses are preserved and the
identity/connection is hidden from / locked for that admin.

Shadows: each identity+business gets a SendingAccount shadow and each
inbox assignment (user+business) a Mailbox shadow, so the Phase 7/8
campaign/inbox engine, caps, warmup and suppression keep working unchanged.
Unassigning/deleting deactivates shadows; historical sends are untouched.

Legacy: pre-0014 SendingAccount/Mailbox rows are migrated (migration 0014 /
backfill_legacy_email) to connection+identity+assignment. Legacy inbox
assignments have user_id=null + is_legacy=True and stay visible to inbox
members until an admin saves dedicated per-user assignments.
"""
import base64, hashlib, json, re
from datetime import datetime, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from sqlalchemy.orm import Session

from .audit import audit
from .config import get_settings
from .email_service import (build_message, decrypt_secret, encrypt_secret, now,
                            send_smtp, suppress, test_smtp_connection,
                            validate_email_host)
from .models import (Business, ContactBusiness, EmailConnection, EmailIdentity,
                     EmailIdentityAssignment, EmailSend, Mailbox, Membership,
                     SendingAccount, User)
from .permissions import has_permission

ADMIN_ROLES = {"owner", "admin"}
PROVIDERS = {"smtp", "ses_smtp", "ses_api"}
REGION_RE = re.compile(r"^[a-z]{2}(-gov)?-[a-z]+-\d$")
DNS_RESOLVER = None  # tests inject callable(name, rdtype) -> list[str]
SNS_CERT_FETCHER = None  # tests inject callable(url) -> pem bytes
SNS_SUBSCRIBE_FETCHER = None  # tests inject callable(url) -> None


def iso(v):
    if not v:
        return None
    return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat()


# ---------- admin scope ----------
def admin_business_ids(db: Session, user: User) -> set[str]:
    from .permissions import has_permission
    return {m.business_id for m in db.query(Membership).filter_by(user_id=user.id).all()
            if (has_permission(m.role, "email.accounts.manage")
                or has_permission(user.role_key, "email.accounts.manage"))
            and (b := db.get(Business, m.business_id)) and not b.deleted_at}


def membership(db: Session, user_id: str, business_id: str) -> Membership | None:
    return db.query(Membership).filter_by(user_id=user_id, business_id=business_id).first()


def is_admin_of(db: Session, user_id: str, business_id: str) -> bool:
    m = membership(db, user_id, business_id)
    if not m:
        return False
    from .permissions import has_permission
    u = db.get(User, user_id)
    return has_permission(m.role, "email.accounts.manage") or \
        bool(u and has_permission(u.role_key, "email.accounts.manage"))


def assignments_of(db: Session, identity_id: str) -> list[EmailIdentityAssignment]:
    return db.query(EmailIdentityAssignment).filter_by(identity_id=identity_id).all()


def identity_business_ids(db: Session, identity_id: str) -> set[str]:
    return {a.business_id for a in assignments_of(db, identity_id)}


def identity_visible(db: Session, ident: EmailIdentity, admin_ids: set[str]) -> bool:
    """Visible to an admin if system, unassigned, or assigned to at least
    one business they admin. Fully foreign identities stay hidden."""
    if ident.deleted_at:
        return False
    bids = identity_business_ids(db, ident.id)
    return ident.is_system or not bids or bool(bids & admin_ids)


def identity_locked(db: Session, ident: EmailIdentity, admin_ids: set[str]) -> bool:
    """Locked (no edit/delete/credential change) when assigned to a business
    the admin does not admin — protecting that business's sending."""
    return bool(identity_business_ids(db, ident.id) - admin_ids)


def connection_identities(db: Session, connection_id: str) -> list[EmailIdentity]:
    return db.query(EmailIdentity).filter_by(connection_id=connection_id).filter(
        EmailIdentity.deleted_at.is_(None)).all()


def connection_visible(db: Session, conn: EmailConnection, admin_ids: set[str]) -> bool:
    if conn.deleted_at:
        return False
    idents = connection_identities(db, conn.id)
    return not idents or any(identity_visible(db, i, admin_ids) for i in idents)


def connection_locked(db: Session, conn: EmailConnection, admin_ids: set[str]) -> bool:
    return any(identity_locked(db, i, admin_ids)
               for i in connection_identities(db, conn.id))


# ---------- serializers (never secrets) ----------
def connection_dict(c: EmailConnection) -> dict:
    return {"id": c.id, "name": c.name, "provider": c.provider, "host": c.host,
            "port": c.port, "username": c.username, "use_tls": c.use_tls,
            "use_ssl": c.use_ssl, "region": c.region,
            "configuration_set": c.configuration_set,
            "has_password": bool(c.password_encrypted),
            "has_access_key": bool(c.access_key_encrypted),
            "has_secret_key": bool(c.secret_key_encrypted),
            "health_status": c.health_status, "health_message": c.health_message,
            "last_checked_at": iso(c.last_checked_at), "is_active": c.is_active,
            "imap_host": c.imap_host, "imap_port": c.imap_port,
            "imap_username": c.imap_username, "imap_use_ssl": c.imap_use_ssl,
            "imap_folder": c.imap_folder,
            "has_imap_password": bool(c.imap_password_encrypted),
            "created_at": iso(c.created_at), "updated_at": iso(c.updated_at)}


def assignment_dict(db: Session, a: EmailIdentityAssignment) -> dict:
    biz = db.get(Business, a.business_id)
    user = db.get(User, a.user_id) if a.user_id else None
    return {"id": a.id, "identity_id": a.identity_id, "business_id": a.business_id,
            "business_name": biz.name if biz else None,
            "user_id": a.user_id, "user_name": user.name if user else None,
            "user_email": user.email if user else None,
            "can_campaign": a.can_campaign, "can_inbox": a.can_inbox,
            "can_transactional": a.can_transactional,
            "is_default_campaign": a.is_default_campaign,
            "is_default_inbox": a.is_default_inbox,
            "is_default_transactional": a.is_default_transactional,
            "is_legacy": a.is_legacy}


def identity_dict(db: Session, i: EmailIdentity,
                  admin_ids: set[str] | None = None) -> dict:
    rows = assignments_of(db, i.id)
    if admin_ids is not None:
        rows = [a for a in rows if a.business_id in admin_ids]
    return {"id": i.id, "connection_id": i.connection_id, "name": i.name,
            "from_name": i.from_name, "from_email": i.from_email,
            "reply_to": i.reply_to, "signature": i.signature,
            "daily_limit": i.daily_limit, "warmup_enabled": i.warmup_enabled,
            "warmup_start_cap": i.warmup_start_cap,
            "warmup_daily_increment": i.warmup_daily_increment,
            "is_active": i.is_active, "is_system": i.is_system,
            "health_status": i.health_status,
            "assignments": [assignment_dict(db, a) for a in rows],
            "created_at": iso(i.created_at), "updated_at": iso(i.updated_at)}


# ---------- provider normalization / validation ----------
def normalize_connection(conn: EmailConnection) -> None:
    """SES host auto-fill + validation. Raises ValueError with safe message."""
    if conn.provider not in PROVIDERS:
        raise ValueError("provider must be smtp, ses_smtp or ses_api")
    if conn.provider in {"ses_smtp", "ses_api"}:
        region = (conn.region or "").strip().lower()
        if not REGION_RE.match(region):
            raise ValueError("A valid AWS region is required for SES (e.g. eu-west-1)")
        conn.region = region
        if conn.provider == "ses_smtp":
            if not conn.host or conn.host in {"localhost", "mailpit"}:
                conn.host = f"email-smtp.{region}.amazonaws.com"
                conn.port = 587
                conn.use_tls = True
                conn.use_ssl = False
        else:
            conn.host = f"email.{region}.amazonaws.com"
            conn.port = 443
            conn.use_tls = True
            conn.use_ssl = False
    conn.host = validate_email_host(conn.host)
    if conn.imap_host:
        conn.imap_host = validate_email_host(conn.imap_host)
    if conn.use_tls and conn.use_ssl:
        raise ValueError("use_tls and use_ssl cannot both be true")
    if not (1 <= int(conn.port) <= 65535) or not (1 <= int(conn.imap_port) <= 65535):
        raise ValueError("Invalid port")


# ---------- shadow sync ----------
def _shadow_account(db: Session, ident: EmailIdentity, conn: EmailConnection,
                    business_id: str) -> SendingAccount:
    acc = db.query(SendingAccount).filter_by(
        business_id=business_id, email_identity_id=ident.id).first()
    if acc is None:
        acc = SendingAccount(business_id=business_id, source="email_connection")
        db.add(acc)
    acc.email_connection_id = conn.id
    acc.email_identity_id = ident.id
    acc.name = ident.name
    acc.provider = conn.provider
    acc.host, acc.port, acc.username = conn.host, conn.port, conn.username
    acc.password_encrypted = conn.password_encrypted
    acc.use_tls, acc.use_ssl = conn.use_tls, conn.use_ssl
    acc.from_name, acc.from_email, acc.reply_to = ident.from_name, ident.from_email, ident.reply_to
    acc.signature = ident.signature
    acc.daily_limit = ident.daily_limit
    acc.warmup_enabled = ident.warmup_enabled
    acc.warmup_start_cap = ident.warmup_start_cap
    acc.warmup_daily_increment = ident.warmup_daily_increment
    acc.warmup_started_at = ident.warmup_started_at
    acc.region, acc.configuration_set = conn.region, conn.configuration_set
    acc.ses_access_key_encrypted = conn.access_key_encrypted
    acc.ses_secret_key_encrypted = conn.secret_key_encrypted
    acc.health_status = conn.health_status
    acc.health_message = conn.health_message
    acc.last_checked_at = conn.last_checked_at
    acc.is_active = bool(conn.is_active and ident.is_active and not ident.deleted_at
                         and not conn.deleted_at)
    if acc.deleted_at and acc.is_active:
        acc.deleted_at = None
    db.flush()
    return acc


def sync_identity_shadows(db: Session, ident: EmailIdentity) -> None:
    """Create/update/deactivate per-business SendingAccount + per-user
    Mailbox shadows from current assignments. Caller commits."""
    conn = db.get(EmailConnection, ident.connection_id)
    if conn is None:
        return
    rows = assignments_of(db, ident.id)
    live = bool(conn.is_active and ident.is_active and not ident.deleted_at
                and not conn.deleted_at)
    desired_businesses = {a.business_id for a in rows
                          if a.can_campaign or a.can_inbox or a.can_transactional}
    accounts: dict[str, SendingAccount] = {}
    for bid in desired_businesses:
        accounts[bid] = _shadow_account(db, ident, conn, bid)
    # Deactivate account shadows for businesses no longer assigned.
    for acc in db.query(SendingAccount).filter_by(email_identity_id=ident.id).all():
        if acc.business_id not in desired_businesses or not live:
            acc.is_active = False
    # Mailbox shadow: ONE shared mailbox per business+identity (omni inbox).
    # Every assigned user sees the same threads; per-user read state and
    # assignee prevent double replies. assignment_user_id stays null.
    desired_boxes = {a.business_id for a in rows if a.can_inbox}
    for bid in desired_boxes:
        user_id = None
        boxes = db.query(Mailbox).filter_by(
            business_id=bid, email_identity_id=ident.id).order_by(
            Mailbox.created_at).all()
        box = boxes[0] if boxes else None
        for dup in boxes[1:]:  # merge legacy per-user shadows
            from .models import Conversation, InboxMessage
            db.query(Conversation).filter_by(mailbox_id=dup.id).update(
                {"mailbox_id": box.id}, synchronize_session=False)
            db.query(InboxMessage).filter_by(mailbox_id=dup.id).update(
                {"mailbox_id": box.id}, synchronize_session=False)
            dup.is_active = False
            dup.deleted_at = dup.deleted_at or box.created_at
        if box is None:
            box = Mailbox(business_id=bid, source="email_connection")
            db.add(box)
        box.email_connection_id = conn.id
        box.email_identity_id = ident.id
        box.assignment_user_id = user_id
        box.name = ident.name
        box.email_address = ident.from_email
        box.imap_host = conn.imap_host or "localhost"
        box.imap_port = conn.imap_port
        box.imap_username = conn.imap_username
        box.password_encrypted = conn.imap_password_encrypted
        box.use_ssl = conn.imap_use_ssl
        box.folder = conn.imap_folder or "INBOX"
        box.sending_account_id = accounts[bid].id if bid in accounts else None
        box.color = ident.color
        box.is_active = live
        if box.deleted_at and live:
            box.deleted_at = None
        db.flush()
    for box in db.query(Mailbox).filter_by(email_identity_id=ident.id).all():
        if box.business_id not in desired_boxes or not live:
            box.is_active = False
    db.flush()


def sync_connection_shadows(db: Session, conn: EmailConnection) -> None:
    for ident in connection_identities(db, conn.id):
        sync_identity_shadows(db, ident)
    # Also deactivate shadows of soft-deleted identities on this connection.
    for ident in db.query(EmailIdentity).filter_by(connection_id=conn.id).all():
        if ident.deleted_at:
            sync_identity_shadows(db, ident)


# ---------- eligibility ----------
def _assignment_allows(db: Session, identity_id: str, business_id: str,
                       user_id: str | None, purpose: str) -> bool:
    flag = {"campaign": "can_campaign", "inbox": "can_inbox",
            "transactional": "can_transactional"}[purpose]
    for a in assignments_of(db, identity_id):
        if a.business_id != business_id or not getattr(a, flag):
            continue
        if a.user_id is None or a.user_id == user_id:
            return True
    return False


def campaign_account_error(db: Session, business_id: str, user_id: str,
                           account: SendingAccount) -> str | None:
    """None if the user may run campaigns/sequences with this account."""
    if account.business_id != business_id:
        return "Sending account not found in this business"
    if not account.email_identity_id:
        return None  # unmigrated legacy/seed account: preserved behavior
    ident = db.get(EmailIdentity, account.email_identity_id)
    if ident is None or ident.deleted_at:
        return "Sending identity no longer exists"
    if ident.is_system:
        return "The system identity cannot be used for campaigns or sequences"
    if not ident.is_active:
        return "Sending identity is inactive"
    if not _assignment_allows(db, ident.id, business_id, user_id, "campaign"):
        return "This identity is not assigned for campaigns to this business/user"
    return None


def inbox_account_error(db: Session, business_id: str, user: User,
                        account: SendingAccount) -> str | None:
    """Compose/reply eligibility. Legacy campaign-only accounts keep working;
    once an identity has inbox assignments for the business, only the
    assigned user (or owner/admin) may send from it in the inbox."""
    if account.business_id != business_id:
        return "Sending account not found in this business"
    if not account.email_identity_id:
        return None
    ident = db.get(EmailIdentity, account.email_identity_id)
    if ident is None or ident.deleted_at:
        return "Sending identity no longer exists"
    if ident.is_system:
        return "The system identity cannot be used from the inbox"
    if is_admin_of(db, user.id, business_id):
        return None
    rows = [a for a in assignments_of(db, ident.id)
            if a.business_id == business_id and a.can_inbox]
    if not rows:
        # No inbox assignment: campaign/transactional-eligible users may
        # still compose (pre-connections behavior), others may not.
        if _assignment_allows(db, ident.id, business_id, user.id, "campaign") or \
                _assignment_allows(db, ident.id, business_id, user.id, "transactional"):
            return None
        return "This identity is not assigned to you for this business"
    if _assignment_allows(db, ident.id, business_id, user.id, "inbox"):
        return None
    return "This inbox identity is assigned to another user"


def can_access_mailbox(db: Session, user: User, mailbox: Mailbox | None) -> bool:
    if mailbox is None or not mailbox.email_identity_id:
        return True  # unmigrated/sample mailbox
    if is_admin_of(db, user.id, mailbox.business_id):
        return True
    for a in assignments_of(db, mailbox.email_identity_id):
        if a.business_id != mailbox.business_id or not a.can_inbox:
            continue
        if a.user_id == user.id:
            return True
        if a.user_id is None and a.is_legacy:
            return True  # migrated mailbox: members keep access until reassigned
    return False


def can_access_conversation(db: Session, user: User, conv) -> bool:
    if not conv.mailbox_id:
        return True
    return can_access_mailbox(db, user, db.get(Mailbox, conv.mailbox_id))


# ---------- transport helpers ----------
def transient_account(conn: EmailConnection, ident: EmailIdentity) -> SendingAccount:
    """Unsaved SendingAccount view of connection+identity for test/system
    sends through the existing transport (SMTP/SES SMTP/SES API)."""
    acc = SendingAccount(business_id="", name=ident.name, provider=conn.provider,
                         host=conn.host, port=conn.port, username=conn.username,
                         password_encrypted=conn.password_encrypted,
                         use_tls=conn.use_tls, use_ssl=conn.use_ssl,
                         from_name=ident.from_name, from_email=ident.from_email,
                         reply_to=ident.reply_to, signature=ident.signature,
                         region=conn.region, configuration_set=conn.configuration_set,
                         ses_access_key_encrypted=conn.access_key_encrypted,
                         ses_secret_key_encrypted=conn.secret_key_encrypted)
    acc.email_connection_id = conn.id
    acc.email_identity_id = ident.id
    return acc


def test_connection(conn: EmailConnection, ident: EmailIdentity | None = None) -> None:
    """Raises ValueError/exception with safe message on failure. Also checks
    IMAP login when IMAP is configured."""
    probe_ident = ident or EmailIdentity(name=conn.name, from_email="probe@localhost")
    test_smtp_connection(transient_account(conn, probe_ident))
    if conn.imap_host:
        _test_imap_connection(conn)


def _test_imap_connection(conn: EmailConnection) -> None:
    if True:
        validate_email_host(conn.imap_host)
        from .email_service import _assert_host_resolves_public
        _assert_host_resolves_public(conn.imap_host.lower())
        import imaplib
        client = (imaplib.IMAP4_SSL(conn.imap_host, conn.imap_port, timeout=15)
                  if conn.imap_use_ssl else
                  imaplib.IMAP4(conn.imap_host, conn.imap_port, timeout=15))
        try:
            if conn.imap_username:
                client.login(conn.imap_username,
                             decrypt_secret(conn.imap_password_encrypted) or "")
        finally:
            try:
                client.logout()
            except Exception:
                pass


def send_via_identity(db: Session, ident: EmailIdentity, to_email: str,
                      subject: str, body_text: str, body_html: str = "") -> str:
    conn = db.get(EmailConnection, ident.connection_id)
    if conn is None or conn.deleted_at or not conn.is_active:
        raise ValueError("Email connection is inactive")
    acc = transient_account(conn, ident)
    signature = (ident.signature or "").strip()
    if signature and signature not in body_text:
        body_text = f"{body_text}\n\n{signature}"
    msg = build_message(acc, to_email, subject, body_html, body_text)
    return send_smtp(acc, msg)


def system_identity(db: Session) -> EmailIdentity | None:
    return db.query(EmailIdentity).filter_by(is_system=True, is_active=True).filter(
        EmailIdentity.deleted_at.is_(None)).first()


def send_system_email(db: Session, to_email: str, subject: str, body: str) -> bool:
    """Password reset / invites / system mail: system identity if configured,
    else env SMTP fallback (security.send_email). Returns True if the system
    identity was used. Never raises for the fallback path's dev logging."""
    ident = system_identity(db)
    if ident is not None:
        try:
            send_via_identity(db, ident, to_email, subject, body)
            return True
        except Exception as exc:
            from .system_log_service import log_system_event
            log_system_event(db, level="error", source="email",
                             message=f"System identity send failed, falling "
                                     f"back to env SMTP: {exc}",
                             exc=exc,
                             context={"identity_id": ident.id,
                                      "from_email": ident.from_email})
            # fall back to env SMTP below; reset/invite must still go out
    from .security import send_email as env_send_email
    env_send_email(to_email, subject, body)
    return False


# ---------- DNS check ----------
def _dns_records(name: str, rdtype: str) -> list[str]:
    if DNS_RESOLVER is not None:
        return DNS_RESOLVER(name, rdtype)
    try:
        import dns.resolver
        answers = dns.resolver.resolve(name, rdtype, lifetime=5)
        out = []
        for r in answers:
            if rdtype == "TXT":
                out.append("".join(part.decode() if isinstance(part, bytes) else str(part)
                                   for part in r.strings))
            else:
                out.append(str(r.target).rstrip("."))
        return out
    except Exception:
        return []


DKIM_SELECTORS = ["default", "google", "selector1", "selector2", "ses", "mail"]


def dns_check(ident: EmailIdentity, selector: str | None = None) -> dict:
    domain = ident.from_email.split("@")[-1].lower()
    spf = [r for r in _dns_records(domain, "TXT") if r.lower().startswith("v=spf1")]
    spf_status = "missing"
    if len(spf) == 1:
        spf_status = "warning" if "+all" in spf[0].lower() else "ok"
    elif len(spf) > 1:
        spf_status = "warning"
    selectors = [selector] if selector else DKIM_SELECTORS
    dkim_records, used_selector = [], None
    for sel in selectors:
        if not sel or not re.match(r"^[a-zA-Z0-9._-]+$", sel):
            continue
        txt = [r for r in _dns_records(f"{sel}._domainkey.{domain}", "TXT")
               if "v=dkim1" in r.lower() or "p=" in r.lower()]
        cname = _dns_records(f"{sel}._domainkey.{domain}", "CNAME")
        if txt or cname:
            dkim_records = txt + [f"CNAME {c}" for c in cname]
            used_selector = sel
            break
    dmarc = [r for r in _dns_records(f"_dmarc.{domain}", "TXT")
             if r.lower().startswith("v=dmarc1")]
    dmarc_status = "missing"
    if dmarc:
        policy = re.search(r"\bp\s*=\s*(none|quarantine|reject)\b", dmarc[0].lower())
        dmarc_status = "ok" if policy and policy.group(1) in {"quarantine", "reject"} else "warning"
    parts = [f"SPF {spf_status}", f"DKIM {'ok' if dkim_records else 'missing'}",
             f"DMARC {dmarc_status}"]
    return {"domain": domain,
            "spf": {"status": spf_status, "records": spf},
            "dkim": {"status": "ok" if dkim_records else "missing",
                     "records": dkim_records, "selector": used_selector},
            "dmarc": {"status": dmarc_status, "records": dmarc},
            "checked_at": iso(now()),
            "message": "; ".join(parts) + f" for {domain}"}


# ---------- legacy backfill (migration 0014 + old-endpoint linking) ----------
def _legacy_connection_for_account(db: Session, acc: SendingAccount) -> EmailConnection:
    legacy_id = f"sending_account:{acc.id}"
    conn = db.query(EmailConnection).filter_by(legacy_source_id=legacy_id).first()
    if conn is None:
        conn = EmailConnection(
            name=acc.name, provider=acc.provider if acc.provider in PROVIDERS else "smtp",
            host=acc.host, port=acc.port, username=acc.username,
            password_encrypted=acc.password_encrypted, use_tls=acc.use_tls,
            use_ssl=acc.use_ssl, region=acc.region,
            configuration_set=acc.configuration_set,
            access_key_encrypted=acc.ses_access_key_encrypted,
            secret_key_encrypted=acc.ses_secret_key_encrypted,
            health_status=acc.health_status, health_message=acc.health_message,
            last_checked_at=acc.last_checked_at, is_active=acc.is_active,
            legacy_source_id=legacy_id, source="legacy_migration")
        db.add(conn); db.flush()
    return conn


def ensure_identity_for_account(db: Session, acc: SendingAccount) -> EmailIdentity:
    """Link a (legacy or old-endpoint-created) SendingAccount to a
    connection+identity+assignment. Idempotent. Caller commits."""
    if acc.email_identity_id:
        ident = db.get(EmailIdentity, acc.email_identity_id)
        if ident:
            return ident
    conn = _legacy_connection_for_account(db, acc)
    legacy_id = f"sending_account:{acc.id}"
    ident = db.query(EmailIdentity).filter_by(legacy_source_id=legacy_id).first()
    if ident is None:
        ident = EmailIdentity(
            connection_id=conn.id, name=acc.name, from_name=acc.from_name,
            from_email=acc.from_email, reply_to=acc.reply_to,
            signature=acc.signature, daily_limit=acc.daily_limit,
            warmup_enabled=acc.warmup_enabled, warmup_start_cap=acc.warmup_start_cap,
            warmup_daily_increment=acc.warmup_daily_increment,
            warmup_started_at=acc.warmup_started_at, is_active=acc.is_active,
            legacy_source_id=legacy_id, source="legacy_migration")
        db.add(ident); db.flush()
    acc.email_connection_id = conn.id
    acc.email_identity_id = ident.id
    exists = db.query(EmailIdentityAssignment).filter_by(
        identity_id=ident.id, business_id=acc.business_id, user_id=None).first()
    if exists is None:
        db.add(EmailIdentityAssignment(
            identity_id=ident.id, business_id=acc.business_id, user_id=None,
            can_campaign=True, can_transactional=True, is_legacy=True))
        db.flush()
    return ident


def ensure_identity_for_mailbox(db: Session, box: Mailbox) -> EmailIdentity:
    """Link a legacy Mailbox: merge into its sending account's identity when
    linked, else its own connection+identity. Inbox assignment is legacy
    (user_id null) so current inbox members keep access. Idempotent."""
    if box.email_identity_id:
        ident = db.get(EmailIdentity, box.email_identity_id)
        if ident:
            return ident
    ident = None
    if box.sending_account_id:
        acc = db.get(SendingAccount, box.sending_account_id)
        if acc and acc.business_id == box.business_id:
            ident = ensure_identity_for_account(db, acc)
    if ident is None:
        legacy_id = f"mailbox:{box.id}"
        conn = db.query(EmailConnection).filter_by(legacy_source_id=legacy_id).first()
        if conn is None:
            conn = EmailConnection(
                name=box.name, provider="smtp", host="localhost", port=1025,
                is_active=box.is_active, legacy_source_id=legacy_id,
                source="legacy_migration")
            db.add(conn); db.flush()
        ident = db.query(EmailIdentity).filter_by(legacy_source_id=legacy_id).first()
        if ident is None:
            ident = EmailIdentity(connection_id=conn.id, name=box.name,
                                  from_name="", from_email=box.email_address,
                                  is_active=box.is_active,
                                  legacy_source_id=legacy_id, source="legacy_migration")
            db.add(ident); db.flush()
    conn = db.get(EmailConnection, ident.connection_id)
    if conn is not None and not conn.imap_host:
        conn.imap_host, conn.imap_port = box.imap_host, box.imap_port
        conn.imap_username = box.imap_username
        conn.imap_password_encrypted = box.password_encrypted
        conn.imap_use_ssl, conn.imap_folder = box.use_ssl, box.folder
    box.email_connection_id = ident.connection_id
    box.email_identity_id = ident.id
    # assignment_user_id stays null: legacy business-wide inbox access.
    row = db.query(EmailIdentityAssignment).filter_by(
        identity_id=ident.id, business_id=box.business_id, user_id=None).first()
    if row is None:
        db.add(EmailIdentityAssignment(
            identity_id=ident.id, business_id=box.business_id, user_id=None,
            can_inbox=True, is_legacy=True))
    elif not row.can_inbox:
        row.can_inbox = True
    db.flush()
    return ident


def backfill_legacy_email(db: Session) -> dict:
    """Idempotent backfill for every pre-existing account/mailbox."""
    accounts = mailboxes = 0
    for acc in db.query(SendingAccount).all():
        if not acc.email_identity_id:
            ensure_identity_for_account(db, acc); accounts += 1
    for box in db.query(Mailbox).all():
        if not box.email_identity_id:
            ensure_identity_for_mailbox(db, box); mailboxes += 1
    db.flush()
    return {"accounts": accounts, "mailboxes": mailboxes}


# ---------- SES / SNS webhook ----------
def _sns_canonical(body: dict) -> bytes | None:
    fields = {
        "Notification": ["Message", "MessageId", "Subject", "Timestamp", "TopicArn", "Type"],
        "SubscriptionConfirmation": ["Message", "MessageId", "SubscribeURL", "Timestamp",
                                     "Token", "TopicArn", "Type"],
        "UnsubscribeConfirmation": ["Message", "MessageId", "SubscribeURL", "Timestamp",
                                    "Token", "TopicArn", "Type"],
    }.get(body.get("Type", ""))
    if not fields:
        return None
    out = ""
    for field in fields:
        if field == "Subject" and field not in body:
            continue
        if field not in body:
            return None
        out += f"{field}\n{body[field]}\n"
    return out.encode()


def verify_sns_signature(body: dict) -> bool:
    """Real SNS signature validation: cert URL must be an Amazon SNS HTTPS
    PEM, signature verified with the cert public key (SHA1 for v1, SHA256
    for v2). No fake validation: any failure returns False."""
    cert_url = str(body.get("SigningCertURL") or "")
    if not re.match(r"^https://sns\.[a-z0-9-]+\.amazonaws\.com(/.*)?\.pem$", cert_url):
        return False
    canonical = _sns_canonical(body)
    if canonical is None or not body.get("Signature"):
        return False
    try:
        if SNS_CERT_FETCHER is not None:
            pem = SNS_CERT_FETCHER(cert_url)
        else:
            import urllib.request
            with urllib.request.urlopen(cert_url, timeout=10) as resp:
                pem = resp.read()
        cert = x509.load_pem_x509_certificate(pem)
        algorithm = hashes.SHA256() if str(body.get("SignatureVersion")) == "2" else hashes.SHA1()
        cert.public_key().verify(base64.b64decode(body["Signature"]), canonical,
                                 padding.PKCS1v15(), algorithm)
        return True
    except Exception:
        return False


def confirm_sns_subscription(body: dict) -> bool:
    url = str(body.get("SubscribeURL") or "")
    if not re.match(r"^https://sns\.[a-z0-9-]+\.amazonaws\.com/", url):
        return False
    try:
        if SNS_SUBSCRIBE_FETCHER is not None:
            SNS_SUBSCRIBE_FETCHER(url)
        else:
            import urllib.request
            with urllib.request.urlopen(url, timeout=10) as resp:
                resp.read()
        return True
    except Exception:
        return False


def _ses_target_businesses(db: Session, mail: dict) -> set[str]:
    tags = mail.get("tags") or {}
    business_ids: set[str] = set()
    tag_business = tags.get("business_id")
    if isinstance(tag_business, list) and tag_business:
        tag_business = tag_business[0]
    if tag_business and db.get(Business, str(tag_business)):
        return {str(tag_business)}  # explicit tag wins over source matching
    tag_identity = tags.get("identity_id")
    if isinstance(tag_identity, list) and tag_identity:
        tag_identity = tag_identity[0]
    source = str(mail.get("source") or "").lower()
    idents = []
    if tag_identity:
        ident = db.get(EmailIdentity, str(tag_identity))
        if ident:
            return identity_business_ids(db, ident.id)
    if source:
        idents += db.query(EmailIdentity).filter_by(from_email=source).all()
    for ident in idents:
        business_ids |= identity_business_ids(db, ident.id)
    if not business_ids and mail.get("messageId"):
        send = db.query(EmailSend).filter_by(message_id=mail["messageId"]).first()
        if send:
            business_ids.add(send.business_id)
    return business_ids


def process_ses_notification(db: Session, message: dict) -> dict:
    """Bounce/complaint -> per-business suppression (+ send status, sequence
    stop via suppress). Delivery -> mark delivered. Caller commits."""
    kind = str(message.get("notificationType") or message.get("eventType") or "")
    mail = message.get("mail") or {}
    business_ids = _ses_target_businesses(db, mail)
    suppressed = 0
    if kind == "Bounce":
        bounce = message.get("bounce") or {}
        recipients = [r.get("emailAddress", "").lower()
                      for r in bounce.get("bouncedRecipients", [])]
        reason, status = "bounce", "bounced"
        details = str(bounce.get("bounceType") or "")[:200]
    elif kind == "Complaint":
        complaint = message.get("complaint") or {}
        recipients = [r.get("emailAddress", "").lower()
                      for r in complaint.get("complainedRecipients", [])]
        reason, status, details = "complaint", "complained", None
    elif kind == "Delivery":
        recipients = [r.lower() for r in (message.get("delivery") or {}).get("recipients", [])]
        reason, status, details = None, "delivered", None
    else:
        return {"ok": True, "ignored": kind or "unknown", "suppressed": 0}
    for business_id in business_ids:
        for email in recipients:
            if not email:
                continue
            send = db.query(EmailSend).filter_by(
                business_id=business_id, to_email=email).order_by(
                EmailSend.created_at.desc()).first()
            if send and status in {"bounced", "complained"}:
                send.status = status
            elif send and status == "delivered" and send.status == "sent":
                send.status = "delivered"
            if reason:
                cb = None
                if send and send.contact_business_id:
                    cb = db.get(ContactBusiness, send.contact_business_id)
                    if cb and cb.business_id != business_id:
                        cb = None
                suppress(db, business_id, email, reason, cb, details)
                suppressed += 1
    if reason and suppressed:
        from .system_log_service import log_warning
        for business_id in business_ids:
            log_warning(db, source="email",
                        message=f"SES {kind.lower()} received "
                                f"({suppressed} suppressed)",
                        business_id=business_id,
                        context={"kind": kind.lower(), "details": details,
                                 "suppressed": suppressed})
    audit(db, action=f"email.ses_{kind.lower()}", entity_type="email_webhook",
          details={"businesses": sorted(business_ids), "suppressed": suppressed})
    return {"ok": True, "type": kind.lower(), "suppressed": suppressed,
            "businesses": sorted(business_ids)}


def route_inbound_by_to(db: Session, to_emails: list[str]):
    """Inbound webhook routing: find the inbox identity/mailbox whose
    from_email matches a To address. Returns (business_id, mailbox) or None."""
    for to in to_emails or []:
        ident = db.query(EmailIdentity).filter_by(
            from_email=str(to).lower(), is_active=True).filter(
            EmailIdentity.deleted_at.is_(None)).first()
        if not ident:
            continue
        for a in assignments_of(db, ident.id):
            if not a.can_inbox:
                continue
            box = db.query(Mailbox).filter_by(
                business_id=a.business_id, email_identity_id=ident.id,
                assignment_user_id=a.user_id, is_active=True).filter(
                Mailbox.deleted_at.is_(None)).first()
            if box:
                return a.business_id, box
    return None
