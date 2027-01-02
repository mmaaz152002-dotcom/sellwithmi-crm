"""Users + User Roles module service.

Model: one global role per user (users.role_key -> user_roles), business
access per user (business_access_all, else Membership rows are the allowed
set). Membership.role is synced to the global role so all existing
permission checks (REST + MCP) enforce the configured matrix.
"""
import json
import re

from sqlalchemy.orm import Session

from .models import Business, Membership, User, UserRole
from .permissions import (ALL_PERMISSIONS, PERMISSIONS, ROLE_META,
                          has_permission, invalidate_role_cache)


def ensure_default_roles(db: Session) -> None:
    for key, (name, desc, sort) in ROLE_META.items():
        if not db.query(UserRole).filter_by(key=key).first():
            perms = ALL_PERMISSIONS if "*" in PERMISSIONS[key] else sorted(PERMISSIONS[key])
            db.add(UserRole(key=key, name=name, description=desc,
                            permissions=json.dumps(perms), is_system=True,
                            sort_order=sort))
    db.flush()
    invalidate_role_cache()


def all_business_ids(db: Session) -> list[str]:
    return [b.id for b in db.query(Business)
            .filter(Business.deleted_at.is_(None)).all()]


def sync_memberships(db: Session, user: User) -> None:
    """Membership rows = allowed businesses, role = global role."""
    wanted = set(all_business_ids(db)) if user.business_access_all else {
        m.business_id for m in db.query(Membership).filter_by(user_id=user.id).all()}
    existing = {m.business_id: m for m in
                db.query(Membership).filter_by(user_id=user.id).all()}
    for bid, m in existing.items():
        if bid not in wanted:
            db.delete(m)
        else:
            m.role = user.role_key
    for bid in wanted - set(existing):
        db.add(Membership(user_id=user.id, business_id=bid, role=user.role_key))
    db.flush()


def set_business_access(db: Session, user: User, access_all: bool,
                        business_ids: list[str] | None) -> None:
    user.business_access_all = access_all
    if not access_all:
        wanted = set(business_ids or [])
        existing = {m.business_id: m for m in
                    db.query(Membership).filter_by(user_id=user.id).all()}
        for bid, m in existing.items():
            if bid not in wanted:
                db.delete(m)
        for bid in wanted - set(existing):
            db.add(Membership(user_id=user.id, business_id=bid, role=user.role_key))
        db.flush()
    sync_memberships(db, user)


def is_admin_user(user: User) -> bool:
    return bool(user.is_active and has_permission(user.role_key, "users.manage"))


def active_admin_count(db: Session, exclude_user_id: str | None = None) -> int:
    n = 0
    for u in db.query(User).filter_by(is_active=True).all():
        if u.id != exclude_user_id and has_permission(u.role_key, "users.manage"):
            n += 1
    return n


def role_dict(db: Session, role: UserRole) -> dict:
    return {"id": role.id, "key": role.key, "name": role.name,
            "description": role.description,
            "permissions": json.loads(role.permissions or "[]"),
            "is_system": role.is_system, "sort_order": role.sort_order,
            "user_count": db.query(User).filter_by(role_key=role.key).count()}


def user_dict(db: Session, user: User) -> dict:
    businesses = {b.id: b for b in db.query(Business)
                  .filter(Business.deleted_at.is_(None)).all()}
    member_ids = [m.business_id for m in
                  db.query(Membership).filter_by(user_id=user.id).all()
                  if m.business_id in businesses]
    role = db.query(UserRole).filter_by(key=user.role_key).first()
    return {
        "id": user.id, "name": user.name, "email": user.email,
        "is_active": user.is_active, "role_key": user.role_key,
        "role_name": role.name if role else user.role_key,
        "business_access_all": user.business_access_all,
        "business_ids": sorted(businesses) if user.business_access_all else member_ids,
        "businesses": [{"id": bid, "name": businesses[bid].name}
                       for bid in (sorted(businesses, key=lambda i: businesses[i].name)
                                   if user.business_access_all else member_ids)
                       if bid in businesses],
        "totp_enabled": bool(user.totp_enabled),
        "must_change_password": bool(user.must_change_password),
        "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def effective_access(db: Session, user: User) -> dict:
    from .permissions import PERMISSION_GROUPS, expand, role_permissions
    perms = set(expand(role_permissions(user.role_key)))
    groups = []
    for group, items in PERMISSION_GROUPS:
        rows = [{"key": k, "label": label, "level": level, "granted": k in perms}
                for k, label, level in items]
        groups.append({"group": group, "permissions": rows})
    d = user_dict(db, user)
    return {"user": d, "permissions": sorted(perms), "groups": groups}


def slugify_role_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:50] or "role"


def user_has_permission(db: Session, user: User, permission: str) -> bool:
    """Global role, with legacy membership-role fallback (pre-0027 rows /
    directly-created users whose role_key was never derived)."""
    if has_permission(user.role_key, permission):
        return True
    return any(has_permission(m.role, permission)
               for m in db.query(Membership).filter_by(user_id=user.id).all())
