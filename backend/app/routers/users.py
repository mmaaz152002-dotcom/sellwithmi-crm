"""Users + User Roles admin API (All Businesses -> Settings).

Admin only: caller needs users.manage (roles endpoints roles.manage) via
their global role. Every mutation is audit-logged.
"""
import json
import secrets
import string
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user
from ..models import ActionToken, Business, Membership, RefreshToken, User, UserRole, now
from ..permissions import (ALL_PERMISSIONS, CRITICAL_ADMIN_PERMISSIONS,
                           PERMISSION_GROUPS, has_permission,
                           invalidate_role_cache)
from ..security import hash_password, hash_token, new_opaque_token
from ..users_service import (active_admin_count, effective_access,
                             ensure_default_roles, role_dict,
                             set_business_access, slugify_role_key,
                             sync_memberships, user_dict, user_has_permission)

router = APIRouter(prefix="/api/v1/admin", tags=["users"])
settings = get_settings()


def require_users_admin(user: User = Depends(current_user),
                        db: Session = Depends(get_db)) -> User:
    ensure_default_roles(db)
    if not user_has_permission(db, user, "users.manage"):
        raise HTTPException(403, "Users management is admin only")
    return user


def require_roles_admin(user: User = Depends(current_user),
                        db: Session = Depends(get_db)) -> User:
    ensure_default_roles(db)
    if not user_has_permission(db, user, "roles.manage"):
        raise HTTPException(403, "User roles management is admin only")
    return user


class UserCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    role_key: str = "viewer"
    business_access_all: bool = True
    business_ids: list[str] = []
    mode: str = Field(default="invite", pattern="^(invite|password)$")
    password: str | None = Field(default=None, min_length=8, max_length=200)


class UserPatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    email: EmailStr | None = None
    role_key: str | None = None
    business_access_all: bool | None = None
    business_ids: list[str] | None = None
    is_active: bool | None = None


class TempPasswordIn(BaseModel):
    password: str | None = Field(default=None, min_length=8, max_length=200)


class RoleIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    permissions: list[str] = []
    clone_from: str | None = None


class RolePatchIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    permissions: list[str] | None = None


def _valid_business_ids(db, ids):
    valid = {b.id for b in db.query(Business)
             .filter(Business.deleted_at.is_(None)).all()}
    bad = set(ids or []) - valid
    if bad:
        raise HTTPException(422, "Unknown business id")
    return list(ids or [])


def _role_or_422(db, key):
    role = db.query(UserRole).filter_by(key=key).first()
    if not role:
        raise HTTPException(422, f"Unknown role: {key}")
    return role


def _guard_not_last_admin(db, target: User, *, demoting=False, deactivating=False):
    if (demoting or deactivating) and target.is_active \
            and has_permission(target.role_key, "users.manage") \
            and active_admin_count(db, exclude_user_id=target.id) == 0:
        raise HTTPException(400, "Cannot remove the last admin")


def _send_invite(db, email, role_key, access_all, business_ids, actor_id):
    token = new_opaque_token()
    db.add(ActionToken(
        kind="invite", email=email, token_hash=hash_token(token),
        business_id=(business_ids[0] if business_ids else None),
        role=role_key, invited_by=actor_id,
        data=json.dumps({"business_access_all": access_all,
                         "business_ids": business_ids}),
        expires_at=datetime.now(timezone.utc) + timedelta(days=7)))
    db.flush()
    from ..email_connections_service import send_system_email
    send_system_email(db, email, "You are invited to SellWithMI CRM",
                      f"Accept your invite (valid 7 days): "
                      f"{settings.frontend_url}/accept-invite?token={token}")
    return token


# ---------------- users ----------------
@router.get("/users")
def list_users(q: str = "", admin: User = Depends(require_users_admin),
               db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.name).all()
    if q:
        ql = q.lower()
        users = [u for u in users if ql in u.name.lower() or ql in u.email.lower()]
    invites = [t for t in db.query(ActionToken)
               .filter_by(kind="invite", used_at=None)
               .order_by(ActionToken.created_at.desc()).all()
               if t.expires_at.replace(tzinfo=timezone.utc) > datetime.now(timezone.utc)]
    return {"users": [user_dict(db, u) for u in users],
            "pending_invites": [
                {"id": t.id, "email": t.email, "role_key": t.role,
                 "expires_at": t.expires_at.isoformat(),
                 "created_at": t.created_at.isoformat()} for t in invites],
            "businesses": [{"id": b.id, "name": b.name} for b in
                           db.query(Business).filter(Business.deleted_at.is_(None))
                           .order_by(Business.name).all()]}


@router.post("/users", status_code=201)
def create_user(body: UserCreateIn, admin: User = Depends(require_users_admin),
                db: Session = Depends(get_db)):
    email = body.email.lower()
    _role_or_422(db, body.role_key)
    business_ids = _valid_business_ids(db, body.business_ids)
    existing = db.query(User).filter_by(email=email).first()
    if existing:
        raise HTTPException(409, "A user with this email already exists")
    if body.mode == "invite":
        _send_invite(db, email, body.role_key, body.business_access_all,
                     business_ids, admin.id)
        audit(db, actor_id=admin.id, action="user.invite", entity_type="user",
              details={"email": email, "role": body.role_key})
        db.commit()
        return {"ok": True, "invited": True}
    password = body.password or _gen_password()
    user = User(name=body.name, email=email,
                password_hash=hash_password(password), role_key=body.role_key,
                must_change_password=True)
    db.add(user); db.flush()
    set_business_access(db, user, body.business_access_all, business_ids)
    audit(db, actor_id=admin.id, action="user.create", entity_type="user",
          entity_id=user.id, details={"email": email, "role": body.role_key})
    db.commit()
    return {"ok": True, "user": user_dict(db, user),
            "temporary_password": None if body.password else password}


def _gen_password():
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(14))


@router.patch("/users/{user_id}")
def patch_user(user_id: str, body: UserPatchIn,
               admin: User = Depends(require_users_admin),
               db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    changes = {}
    if body.role_key and body.role_key != user.role_key:
        _role_or_422(db, body.role_key)
        if not has_permission(body.role_key, "users.manage"):
            _guard_not_last_admin(db, user, demoting=True)
            if user.id == admin.id:
                raise HTTPException(400, "You cannot demote yourself")
        changes["role"] = [user.role_key, body.role_key]
        user.role_key = body.role_key
    if body.is_active is not None and body.is_active != user.is_active:
        if not body.is_active:
            _guard_not_last_admin(db, user, deactivating=True)
            if user.id == admin.id:
                raise HTTPException(400, "You cannot deactivate yourself")
            db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None) \
                .update({"revoked_at": now()})
        changes["is_active"] = body.is_active
        user.is_active = body.is_active
    if body.name:
        user.name = body.name; changes["name"] = body.name
    if body.email and body.email.lower() != user.email:
        if db.query(User).filter_by(email=body.email.lower()).first():
            raise HTTPException(409, "A user with this email already exists")
        user.email = body.email.lower(); changes["email"] = user.email
    if body.business_access_all is not None or body.business_ids is not None:
        access_all = body.business_access_all if body.business_access_all is not None \
            else user.business_access_all
        ids = _valid_business_ids(db, body.business_ids) \
            if body.business_ids is not None else None
        if ids is None and not access_all:
            ids = [m.business_id for m in
                   db.query(Membership).filter_by(user_id=user.id).all()]
        set_business_access(db, user, access_all, ids)
        changes["business_access"] = {"all": access_all, "ids": ids}
    else:
        sync_memberships(db, user)
    audit(db, actor_id=admin.id, action="user.update", entity_type="user",
          entity_id=user.id, details=changes)
    db.commit()
    return user_dict(db, user)


@router.get("/users/{user_id}/effective-access")
def get_effective_access(user_id: str, admin: User = Depends(require_users_admin),
                         db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    return effective_access(db, user)


@router.post("/users/{user_id}/temporary-password")
def set_temporary_password(user_id: str, body: TempPasswordIn,
                           admin: User = Depends(require_users_admin),
                           db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    password = body.password or _gen_password()
    user.password_hash = hash_password(password)
    user.must_change_password = True
    db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None) \
        .update({"revoked_at": now()})
    audit(db, actor_id=admin.id, action="user.temporary_password",
          entity_type="user", entity_id=user.id)
    db.commit()
    return {"ok": True, "temporary_password": None if body.password else password}


@router.post("/users/{user_id}/send-password-recovery")
def send_password_recovery(user_id: str, admin: User = Depends(require_users_admin),
                           db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    token = new_opaque_token()
    db.add(ActionToken(kind="password_reset", email=user.email,
                       token_hash=hash_token(token),
                       expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
    audit(db, actor_id=admin.id, action="user.password_recovery_sent",
          entity_type="user", entity_id=user.id)
    db.commit()
    from ..email_connections_service import send_system_email
    send_system_email(db, user.email, "Reset your SellWithMI CRM password",
                      f"Reset link (valid 1 hour): "
                      f"{settings.frontend_url}/reset-password?token={token}")
    return {"ok": True}


@router.post("/users/{user_id}/2fa/reset")
def reset_2fa(user_id: str, admin: User = Depends(require_users_admin),
              db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    user.totp_enabled = False
    user.totp_secret_encrypted = None
    user.totp_recovery_hashes = None
    audit(db, actor_id=admin.id, action="user.2fa_reset", entity_type="user",
          entity_id=user.id)
    db.commit()
    return {"ok": True, "totp_enabled": False}


@router.post("/users/{user_id}/revoke-sessions")
def revoke_sessions(user_id: str, admin: User = Depends(require_users_admin),
                    db: Session = Depends(get_db)):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    n = db.query(RefreshToken).filter_by(user_id=user.id, revoked_at=None) \
        .update({"revoked_at": now()})
    audit(db, actor_id=admin.id, action="user.sessions_revoked",
          entity_type="user", entity_id=user.id, details={"count": n})
    db.commit()
    return {"ok": True, "revoked": n}


@router.post("/invites/{invite_id}/resend")
def resend_invite(invite_id: str, admin: User = Depends(require_users_admin),
                  db: Session = Depends(get_db)):
    old = db.get(ActionToken, invite_id)
    if not old or old.kind != "invite" or old.used_at:
        raise HTTPException(404, "Invite not found")
    data = json.loads(old.data or "{}")
    old.used_at = now()  # supersede old token
    _send_invite(db, old.email, old.role or "viewer",
                 bool(data.get("business_access_all", True)),
                 data.get("business_ids") or
                 ([old.business_id] if old.business_id else []), admin.id)
    audit(db, actor_id=admin.id, action="user.invite_resend",
          entity_type="invite", entity_id=old.id, details={"email": old.email})
    db.commit()
    return {"ok": True}


@router.delete("/invites/{invite_id}")
def revoke_invite(invite_id: str, admin: User = Depends(require_users_admin),
                  db: Session = Depends(get_db)):
    old = db.get(ActionToken, invite_id)
    if not old or old.kind != "invite" or old.used_at:
        raise HTTPException(404, "Invite not found")
    old.used_at = now()
    audit(db, actor_id=admin.id, action="user.invite_revoke",
          entity_type="invite", entity_id=old.id, details={"email": old.email})
    db.commit()
    return {"ok": True}


# ---------------- roles ----------------
@router.get("/roles")
def list_roles(admin: User = Depends(require_roles_admin),
               db: Session = Depends(get_db)):
    roles = db.query(UserRole).order_by(UserRole.sort_order, UserRole.name).all()
    return {"roles": [role_dict(db, r) for r in roles],
            "permission_groups": [
                {"group": g, "permissions": [
                    {"key": k, "label": label, "level": level}
                    for k, label, level in items]}
                for g, items in PERMISSION_GROUPS]}


def _clean_permissions(perms):
    bad = set(perms) - set(ALL_PERMISSIONS)
    if bad:
        raise HTTPException(422, f"Unknown permissions: {sorted(bad)}")
    return sorted(set(perms))


@router.post("/roles", status_code=201)
def create_role(body: RoleIn, admin: User = Depends(require_roles_admin),
                db: Session = Depends(get_db)):
    perms = body.permissions
    if body.clone_from:
        src = _role_or_422(db, body.clone_from)
        if not perms:
            perms = json.loads(src.permissions or "[]")
    key = slugify_role_key(body.name)
    base, n = key, 2
    while db.query(UserRole).filter_by(key=key).first():
        key = f"{base}_{n}"; n += 1
    role = UserRole(key=key, name=body.name, description=body.description,
                    permissions=json.dumps(_clean_permissions(perms)),
                    is_system=False, sort_order=50)
    db.add(role); db.flush()
    audit(db, actor_id=admin.id, action="role.create", entity_type="role",
          entity_id=role.id, details={"key": key})
    db.commit(); invalidate_role_cache()
    return role_dict(db, role)


@router.patch("/roles/{role_id}")
def patch_role(role_id: str, body: RolePatchIn,
               admin: User = Depends(require_roles_admin),
               db: Session = Depends(get_db)):
    role = db.get(UserRole, role_id) or \
        db.query(UserRole).filter_by(key=role_id).first()
    if not role:
        raise HTTPException(404, "Role not found")
    if body.name:
        role.name = body.name
    if body.description is not None:
        role.description = body.description
    if body.permissions is not None:
        perms = _clean_permissions(body.permissions)
        if role.key in ("admin", "owner") and \
                not CRITICAL_ADMIN_PERMISSIONS.issubset(perms):
            raise HTTPException(
                400, "Admin must keep Users and User Roles permissions")
        # Removing users.manage from a role whose users are the only admins
        if "users.manage" not in perms and \
                has_permission(role.key, "users.manage"):
            others = [u for u in db.query(User).filter_by(is_active=True).all()
                      if u.role_key != role.key
                      and has_permission(u.role_key, "users.manage")]
            if not others and db.query(User).filter_by(
                    role_key=role.key, is_active=True).count():
                raise HTTPException(400, "Cannot remove admin access from the last admin role")
        role.permissions = json.dumps(perms)
    audit(db, actor_id=admin.id, action="role.update", entity_type="role",
          entity_id=role.id, details={"key": role.key})
    db.commit(); invalidate_role_cache()
    return role_dict(db, role)


@router.delete("/roles/{role_id}")
def delete_role(role_id: str, admin: User = Depends(require_roles_admin),
                db: Session = Depends(get_db)):
    role = db.get(UserRole, role_id) or \
        db.query(UserRole).filter_by(key=role_id).first()
    if not role:
        raise HTTPException(404, "Role not found")
    if role.is_system:
        raise HTTPException(400, "System roles cannot be deleted")
    if db.query(User).filter_by(role_key=role.key).count():
        raise HTTPException(409, "Role is in use; reassign its users first")
    audit(db, actor_id=admin.id, action="role.delete", entity_type="role",
          entity_id=role.id, details={"key": role.key})
    db.delete(role); db.commit(); invalidate_role_cache()
    return {"ok": True}
