import re
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import json
from sqlalchemy.orm import Session
from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user
from ..models import ActionToken, Business, Membership, RefreshToken, User, now
from ..schemas import InviteAcceptIn, LoginIn, MeOut, MembershipOut, RegisterIn, ResetIn, ResetRequestIn, UserOut
from ..security import (create_2fa_challenge, create_access_token, decode_2fa_challenge,
    hash_password, hash_token, new_opaque_token, new_recovery_codes, new_totp_secret,
    send_email, verify_password, verify_totp)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
settings = get_settings()
SLUG = lambda n: re.sub(r"[^a-z0-9]+","-",n.lower()).strip("-") or "business"

def set_cookies(resp: Response, db: Session, user: User, request: Request | None = None):
    access = create_access_token(user.id)
    refresh = new_opaque_token()
    db.add(RefreshToken(user_id=user.id, token_hash=hash_token(refresh),
        user_agent=(request.headers.get("user-agent","")[:300] if request else None),
        ip_address=(request.client.host if request and request.client else None),
        expires_at=datetime.now(timezone.utc)+timedelta(days=settings.refresh_token_days)))
    kw = dict(httponly=True, samesite="lax", secure=settings.cookie_secure, path="/")
    resp.set_cookie("access_token", access, max_age=settings.access_token_minutes*60, **kw)
    resp.set_cookie("refresh_token", refresh, max_age=settings.refresh_token_days*86400, **kw)

def me_payload(db, user):
    from ..permissions import expand, role_permissions
    from ..users_service import ensure_default_roles, sync_memberships
    ensure_default_roles(db)
    if user.business_access_all:
        sync_memberships(db, user); db.commit()
    rows = db.query(Membership, Business).join(Business).filter(Membership.user_id==user.id, Business.deleted_at.is_(None)).all()
    uo = UserOut.model_validate(user)
    uo.permissions = expand(role_permissions(user.role_key))
    return MeOut(user=uo, memberships=[
        MembershipOut(business_id=b.id, business_name=b.name, business_slug=b.slug, role=m.role, color=b.color, currency=b.currency, permissions=uo.permissions)
        for m,b in rows])

@router.post("/register", response_model=MeOut, status_code=201)
def register(body: RegisterIn, resp: Response, db: Session = Depends(get_db)):
    """First-owner registration only; later users join via invite."""
    if db.query(User).first():
        raise HTTPException(403, "Registration closed; ask an admin for an invite")
    user = User(name=body.name, email=body.email.lower(), password_hash=hash_password(body.password), role_key="admin", business_access_all=True)
    db.add(user); db.flush()
    for name in ["Khutbif AI", "Sellwithmi", "Agency Services"]:
        b = Business(name=name, slug=SLUG(name)); db.add(b); db.flush()
        db.add(Membership(user_id=user.id, business_id=b.id, role="admin"))
    audit(db, actor_id=user.id, action="auth.register_owner", entity_type="user", entity_id=user.id)
    set_cookies(resp, db, user); db.commit(); db.refresh(user)
    return me_payload(db, user)

def _check_2fa(db, user, code) -> bool:
    if not code: return False
    from ..email_service import decrypt_secret
    secret = decrypt_secret(user.totp_secret_encrypted)
    if secret and verify_totp(secret, code): return True
    hashes = json.loads(user.totp_recovery_hashes or "[]")
    h = hash_token(code.strip().lower())
    if h in hashes:
        hashes.remove(h); user.totp_recovery_hashes = json.dumps(hashes); return True
    return False

@router.post("/login")
def login(body: LoginIn, resp: Response, request: Request, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=body.email.lower()).first()
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Invalid email or password")
    if user.totp_enabled and not _check_2fa(db, user, body.totp_code):
        if body.totp_code: raise HTTPException(401, "Invalid two-factor code")
        return JSONResponse({"requires_2fa": True, "challenge_token": create_2fa_challenge(user.id)})
    user.last_login_at = now()
    audit(db, actor_id=user.id, action="auth.login", entity_type="user", entity_id=user.id)
    set_cookies(resp, db, user, request); db.commit()
    return me_payload(db, user)

class TwoFAVerifyIn(BaseModel):
    challenge_token: str; code: str
@router.post("/2fa/verify", response_model=MeOut)
def twofa_verify(body: TwoFAVerifyIn, resp: Response, request: Request, db: Session = Depends(get_db)):
    uid = decode_2fa_challenge(body.challenge_token)
    user = db.get(User, uid) if uid else None
    if not user or not user.is_active or not user.totp_enabled or not _check_2fa(db, user, body.code):
        raise HTTPException(401, "Invalid or expired two-factor challenge")
    user.last_login_at = now()
    audit(db, actor_id=user.id, action="auth.login_2fa", entity_type="user", entity_id=user.id)
    set_cookies(resp, db, user, request); db.commit()
    return me_payload(db, user)

class PasswordIn(BaseModel):
    password: str; code: str | None = None
@router.get("/2fa/status")
def twofa_status(user: User = Depends(current_user)):
    remaining = len(json.loads(user.totp_recovery_hashes or "[]")) if user.totp_enabled else 0
    return {"enabled": bool(user.totp_enabled), "recovery_codes_remaining": remaining}
@router.post("/2fa/setup")
def twofa_setup(body: PasswordIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not verify_password(body.password, user.password_hash): raise HTTPException(401, "Invalid password")
    if user.totp_enabled: raise HTTPException(409, "Two-factor is already enabled; disable it first")
    from ..email_service import encrypt_secret
    secret = new_totp_secret()
    user.totp_secret_encrypted = encrypt_secret(secret); db.commit()
    return {"secret": secret, "otpauth_uri": f"otpauth://totp/SellWithMI%20CRM:{user.email}?secret={secret}&issuer=SellWithMI%20CRM"}
@router.post("/2fa/enable")
def twofa_enable(body: PasswordIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not verify_password(body.password, user.password_hash): raise HTTPException(401, "Invalid password")
    from ..email_service import decrypt_secret
    secret = decrypt_secret(user.totp_secret_encrypted)
    if not secret: raise HTTPException(400, "Run 2FA setup first")
    if not verify_totp(secret, body.code or ""): raise HTTPException(401, "Invalid two-factor code")
    codes = new_recovery_codes()
    user.totp_enabled = True
    user.totp_recovery_hashes = json.dumps([hash_token(c) for c in codes])
    audit(db, actor_id=user.id, action="auth.2fa_enabled", entity_type="user", entity_id=user.id)
    db.commit()
    return {"enabled": True, "recovery_codes": codes}
@router.post("/2fa/disable")
def twofa_disable(body: PasswordIn, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not verify_password(body.password, user.password_hash): raise HTTPException(401, "Invalid password")
    if user.totp_enabled and not _check_2fa(db, user, body.code):
        raise HTTPException(401, "A valid two-factor or recovery code is required")
    user.totp_enabled = False; user.totp_secret_encrypted = None; user.totp_recovery_hashes = None
    audit(db, actor_id=user.id, action="auth.2fa_disabled", entity_type="user", entity_id=user.id)
    db.commit(); return {"enabled": False}

@router.get("/sessions")
def sessions(db: Session = Depends(get_db), user: User = Depends(current_user),
             refresh_token: str | None = Cookie(default=None)):
    cur = hash_token(refresh_token) if refresh_token else None
    rows = db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None).order_by(RefreshToken.created_at.desc()).all()
    return [{"id": r.id, "created_at": r.created_at.isoformat(), "expires_at": r.expires_at.isoformat(),
             "user_agent": r.user_agent, "ip_address": r.ip_address,
             "last_used_at": r.last_used_at.isoformat() if r.last_used_at else None,
             "current": r.token_hash == cur} for r in rows]
@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    rec = db.query(RefreshToken).filter_by(id=session_id, user_id=user.id, revoked_at=None).first()
    if not rec: raise HTTPException(404, "Session not found")
    rec.revoked_at = now()
    audit(db, actor_id=user.id, action="auth.session_revoked", entity_type="session", entity_id=rec.id)
    db.commit(); return {"ok": True}
@router.post("/sessions/revoke-others")
def revoke_others(db: Session = Depends(get_db), user: User = Depends(current_user),
                  refresh_token: str | None = Cookie(default=None)):
    cur = hash_token(refresh_token) if refresh_token else None
    n = 0
    for r in db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None).all():
        if r.token_hash != cur: r.revoked_at = now(); n += 1
    audit(db, actor_id=user.id, action="auth.sessions_revoked_others", entity_type="user", entity_id=user.id)
    db.commit(); return {"ok": True, "revoked": n}

def _aware(dt: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes for DateTime(timezone=True); the app
    only ever writes UTC, so re-attach it (same as the expiry checks)."""
    return dt.replace(tzinfo=timezone.utc) if dt and dt.tzinfo is None else dt

# A rotation writes the successor in the same transaction that revokes the
# predecessor, so the successor's created_at lands within moments of the
# predecessor's revoked_at. This window is how a successor is recognised
# without a family/replaced-by column (no schema change).
_SUCCESSOR_WINDOW = timedelta(seconds=5)

def _successor(db: Session, rec: RefreshToken) -> RefreshToken | None:
    revoked_at = _aware(rec.revoked_at)
    rows = (db.query(RefreshToken)
            .filter(RefreshToken.user_id == rec.user_id, RefreshToken.id != rec.id)
            .order_by(RefreshToken.created_at).all())
    for row in rows:
        created = _aware(row.created_at)
        if created and revoked_at - _SUCCESSOR_WINDOW <= created <= revoked_at + _SUCCESSOR_WINDOW:
            return row
    return None

def _rotation_consumed(rec: RefreshToken) -> bool:
    """True only if this token was revoked by being used to refresh.
    Rotation stamps last_used_at == revoked_at; logout / revoke-session /
    password-reset revoke without touching last_used_at, so their tokens
    never qualify for grace or reuse handling."""
    if not rec.revoked_at or not rec.last_used_at:
        return False
    return abs((_aware(rec.last_used_at) - _aware(rec.revoked_at)).total_seconds()) <= 5

@router.post("/refresh", response_model=MeOut)
def refresh(resp: Response, request: Request, db: Session = Depends(get_db),
            refresh_token: str | None = Cookie(default=None)):
    if not refresh_token: raise HTTPException(401, "No refresh token")
    rec = db.query(RefreshToken).filter_by(token_hash=hash_token(refresh_token)).first()
    current = datetime.now(timezone.utc)
    if not rec or _aware(rec.expires_at) < current:
        raise HTTPException(401, "Invalid or expired refresh token")
    user = db.get(User, rec.user_id)
    if not user or not user.is_active: raise HTTPException(401, "Invalid refresh token")

    if rec.revoked_at is None:
        # Normal rotation. Claim the token atomically so two in-flight
        # requests presenting it cannot both rotate: the loser falls
        # through to the grace path below instead of minting a second
        # successor chain.
        claimed = (db.query(RefreshToken)
                   .filter_by(id=rec.id, revoked_at=None)
                   .update({"revoked_at": current, "last_used_at": current},
                           synchronize_session=False))
        if claimed:
            set_cookies(resp, db, user, request); db.commit()
            return me_payload(db, user)
        db.rollback(); db.expire_all()
        rec = db.get(RefreshToken, rec.id)
        current = datetime.now(timezone.utc)

    if not _rotation_consumed(rec):
        # Revoked deliberately (logout, session revoke, password reset).
        raise HTTPException(401, "Invalid or expired refresh token")

    # Walk the successor chain (A -> B -> C ...): alive only if it ends at
    # a still-active token. A chain ending in logout / revoke / reset is
    # dead — grace must not resurrect it and a stale replay must not nuke
    # a later fresh login.
    chain_alive = False
    node = rec
    for _ in range(10):
        nxt = _successor(db, node)
        if nxt is None:
            break
        if nxt.revoked_at is None:
            chain_alive = _aware(nxt.expires_at) >= current
            break
        if not _rotation_consumed(nxt):
            break
        node = nxt

    within_grace = current - _aware(rec.revoked_at) <= timedelta(
        seconds=settings.refresh_reuse_grace_seconds)
    if within_grace:
        # Concurrent-tab race: another request already rotated this token
        # and its successor session is still alive. Issue this caller its
        # own pair (the successor's plaintext is unknowable — only its hash
        # is stored); the shared cookie jar keeps whichever lands last and
        # the unused sibling simply expires / can be revoked in Sessions.
        if chain_alive:
            audit(db, actor_id=user.id, action="auth.refresh_grace_reuse",
                  entity_type="session", entity_id=rec.id)
            set_cookies(resp, db, user, request); db.commit()
            return me_payload(db, user)
        raise HTTPException(401, "Invalid or expired refresh token")

    # Reuse of a rotated token after the grace window: treat as theft.
    # Revoke every live refresh token for the user (there is no family id,
    # so the family is approximated by all of the user's sessions).
    if chain_alive:
        db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None).update(
            {"revoked_at": current}, synchronize_session=False)
        audit(db, actor_id=user.id, action="auth.refresh_reuse_detected",
              entity_type="session", entity_id=rec.id)
        db.commit()
    raise HTTPException(401, "Invalid or expired refresh token")

@router.post("/logout")
def logout(resp: Response, db: Session = Depends(get_db), user: User = Depends(current_user)):
    from fastapi import Request
    db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None).update({"revoked_at": now()})
    audit(db, actor_id=user.id, action="auth.logout", entity_type="user", entity_id=user.id)
    db.commit()
    resp.delete_cookie("access_token", path="/"); resp.delete_cookie("refresh_token", path="/")
    return {"ok": True}

@router.get("/me", response_model=MeOut)
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return me_payload(db, user)

class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=200)
@router.post("/change-password")
def change_password(body: ChangePasswordIn, db: Session = Depends(get_db),
                    user: User = Depends(current_user)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(401, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    user.must_change_password = False
    audit(db, actor_id=user.id, action="auth.password_changed", entity_type="user", entity_id=user.id)
    db.commit(); return {"ok": True}

@router.post("/password-reset/request")
def reset_request(body: ResetRequestIn, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=body.email.lower()).first()
    if user:
        token = new_opaque_token()
        db.add(ActionToken(kind="password_reset", email=user.email, token_hash=hash_token(token),
            expires_at=datetime.now(timezone.utc)+timedelta(hours=1)))
        db.commit()
        from ..email_connections_service import send_system_email
        send_system_email(db, user.email, "Reset your Agency CRM password",
            f"Reset link (valid 1 hour): {settings.frontend_url}/reset-password?token={token}")
    return {"ok": True, "message": "If that email exists, a reset link was sent."}

@router.post("/password-reset/confirm")
def reset_confirm(body: ResetIn, db: Session = Depends(get_db)):
    rec = db.query(ActionToken).filter_by(kind="password_reset", token_hash=hash_token(body.token), used_at=None).first()
    if not rec or rec.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
        raise HTTPException(400, "Invalid or expired reset token")
    user = db.query(User).filter_by(email=rec.email).first()
    if not user: raise HTTPException(400, "Invalid or expired reset token")
    user.password_hash = hash_password(body.password); user.must_change_password = False; rec.used_at = now()
    db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None).update({"revoked_at": now()})
    audit(db, actor_id=user.id, action="auth.password_reset", entity_type="user", entity_id=user.id)
    db.commit(); return {"ok": True}

@router.post("/invite/accept", response_model=MeOut)
def invite_accept(body: InviteAcceptIn, resp: Response, db: Session = Depends(get_db)):
    rec = db.query(ActionToken).filter_by(kind="invite", token_hash=hash_token(body.token), used_at=None).first()
    if not rec or rec.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
        raise HTTPException(400, "Invalid or expired invite")
    user = db.query(User).filter_by(email=rec.email).first()
    if user:
        raise HTTPException(409, "Account already exists; log in and ask an admin to add you")
    data = json.loads(rec.data or "{}")
    user = User(name=body.name, email=rec.email, password_hash=hash_password(body.password),
                role_key=rec.role or "viewer",
                business_access_all=bool(data.get("business_access_all", False)))
    db.add(user); db.flush()
    from ..users_service import set_business_access
    ids = data.get("business_ids") or ([rec.business_id] if rec.business_id else [])
    set_business_access(db, user, user.business_access_all, ids)
    rec.used_at = now()
    audit(db, business_id=rec.business_id, actor_id=user.id, action="invite.accept", entity_type="user", entity_id=user.id)
    set_cookies(resp, db, user); db.commit(); db.refresh(user)
    return me_payload(db, user)
