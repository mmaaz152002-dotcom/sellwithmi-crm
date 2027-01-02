import re
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..models import ActionToken, AuditLog, Business, Membership, User, now
from datetime import datetime, timedelta, timezone
from ..permissions import PERMISSIONS, ROLES, expand, has_permission, role_permissions
from ..schemas import AuditOut, BusinessIn, BusinessOut, BusinessPatch, InviteIn, MemberOut, RolePatch
from ..security import hash_token, new_opaque_token, send_email

router = APIRouter(prefix="/api/v1", tags=["businesses"])
settings = get_settings()
def out(b, role): return BusinessOut(id=b.id,name=b.name,slug=b.slug,color=b.color,currency=b.currency,timezone=b.timezone,status=b.status,role=role)

@router.get("/businesses", response_model=list[BusinessOut])
def list_businesses(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.business_access_all:
        from ..users_service import sync_memberships
        sync_memberships(db, user); db.commit()
    rows = db.query(Membership, Business).join(Business).filter(Membership.user_id==user.id, Business.deleted_at.is_(None)).order_by(Business.name).all()
    return [out(b,m.role) for m,b in rows]

@router.post("/businesses", response_model=BusinessOut, status_code=201)
def create_business(body: BusinessIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not has_permission(user.role_key, "business.manage"):
        raise HTTPException(403, "Missing permission: business.manage")
    slug = body.slug or re.sub(r"[^a-z0-9]+","-",body.name.lower()).strip("-")
    if db.query(Business).filter_by(slug=slug).first():
        raise HTTPException(409, "Business slug already exists")
    b = Business(name=body.name, slug=slug, color=body.color, currency=body.currency.upper(), timezone=body.timezone)
    db.add(b); db.flush()
    db.add(Membership(user_id=user.id, business_id=b.id, role=user.role_key))
    audit(db, business_id=b.id, actor_id=user.id, action="business.create", entity_type="business", entity_id=b.id)
    db.commit(); db.refresh(b)
    return out(b, user.role_key)

@router.get("/businesses/{business_id}", response_model=BusinessOut)
def get_business(business_id: str, m: Membership = Depends(require_permission("business.view")), db: Session = Depends(get_db)):
    return out(db.get(Business, business_id), m.role)

@router.patch("/businesses/{business_id}", response_model=BusinessOut)
def patch_business(business_id: str, body: BusinessPatch, m: Membership = Depends(require_permission("settings.edit")), db: Session = Depends(get_db)):
    b = db.get(Business, business_id)
    for k,v in body.model_dump(exclude_unset=True).items():
        setattr(b, k, v.upper() if k=="currency" and v else v)
    audit(db, business_id=b.id, actor_id=m.user_id, action="business.update", entity_type="business", entity_id=b.id)
    db.commit(); db.refresh(b)
    return out(b, m.role)

@router.delete("/businesses/{business_id}")
def delete_business(business_id: str, m: Membership = Depends(require_permission("settings.edit")), db: Session = Depends(get_db)):
    if not has_permission(m.role, "business.manage"): raise HTTPException(403, "Missing permission: business.manage")
    b = db.get(Business, business_id); b.deleted_at = now(); b.status = "archived"
    audit(db, business_id=b.id, actor_id=m.user_id, action="business.delete", entity_type="business", entity_id=b.id)
    db.commit(); return {"ok": True}

@router.get("/businesses/{business_id}/members", response_model=list[MemberOut])
def members(business_id: str, m: Membership = Depends(require_permission("business.view")), db: Session = Depends(get_db)):
    rows = db.query(Membership, User).join(User).filter(Membership.business_id==business_id).all()
    return [MemberOut(membership_id=mm.id,user_id=u.id,name=u.name,email=u.email,role=mm.role) for mm,u in rows]

@router.post("/businesses/{business_id}/invites", status_code=201)
def invite(business_id: str, body: InviteIn, m: Membership = Depends(require_permission("users.manage")), db: Session = Depends(get_db)):
    email = body.email.lower()
    existing = db.query(User).filter_by(email=email).first()
    if existing:
        if db.query(Membership).filter_by(user_id=existing.id, business_id=business_id).first():
            raise HTTPException(409, "User is already a member")
        existing.role_key = body.role
        if not existing.business_access_all:
            db.add(Membership(user_id=existing.id, business_id=business_id, role=body.role))
        from ..users_service import sync_memberships
        db.flush(); sync_memberships(db, existing)
        audit(db, business_id=business_id, actor_id=m.user_id, action="member.add_existing", entity_type="user", entity_id=existing.id, details={"role":body.role})
        db.commit(); return {"ok": True, "added_existing_user": True}
    token = new_opaque_token()
    import json as _json
    db.add(ActionToken(kind="invite", email=email, token_hash=hash_token(token), business_id=business_id,
        role=body.role, invited_by=m.user_id,
        data=_json.dumps({"business_access_all": False, "business_ids": [business_id]}),
        expires_at=datetime.now(timezone.utc)+timedelta(days=7)))
    audit(db, business_id=business_id, actor_id=m.user_id, action="member.invite", entity_type="invite", details={"email":email,"role":body.role})
    db.commit()
    from ..email_connections_service import send_system_email
    send_system_email(db, email, "You are invited to Agency CRM",
        f"Accept your invite (valid 7 days): {settings.frontend_url}/accept-invite?token={token}")
    return {"ok": True, "added_existing_user": False}

@router.patch("/businesses/{business_id}/members/{membership_id}", response_model=MemberOut)
def patch_member(business_id: str, membership_id: str, body: RolePatch, m: Membership = Depends(require_permission("users.manage")), db: Session = Depends(get_db)):
    target = db.query(Membership).filter_by(id=membership_id, business_id=business_id).first()
    if not target: raise HTTPException(404, "Member not found")
    from ..users_service import active_admin_count, sync_memberships
    tu = db.get(User, target.user_id)
    if tu and has_permission(tu.role_key, "users.manage") and \
            not has_permission(body.role, "users.manage") and \
            active_admin_count(db, exclude_user_id=tu.id) == 0:
        raise HTTPException(400, "Cannot demote the last admin")
    if tu:
        tu.role_key = body.role; db.flush(); sync_memberships(db, tu)
    target.role = body.role
    audit(db, business_id=business_id, actor_id=m.user_id, action="member.role_change", entity_type="membership", entity_id=target.id, details={"role":body.role})
    db.commit()
    u = db.get(User, target.user_id)
    return MemberOut(membership_id=target.id,user_id=u.id,name=u.name,email=u.email,role=target.role)

@router.delete("/businesses/{business_id}/members/{membership_id}")
def remove_member(business_id: str, membership_id: str, m: Membership = Depends(require_permission("users.manage")), db: Session = Depends(get_db)):
    target = db.query(Membership).filter_by(id=membership_id, business_id=business_id).first()
    if not target: raise HTTPException(404, "Member not found")
    tu = db.get(User, target.user_id)
    if tu and tu.business_access_all:
        raise HTTPException(400, "User has access to all businesses; change it in Settings -> Users")
    audit(db, business_id=business_id, actor_id=m.user_id, action="member.remove", entity_type="membership", entity_id=target.id)
    db.delete(target); db.commit(); return {"ok": True}

@router.get("/businesses/{business_id}/audit-logs", response_model=list[AuditOut])
def audit_logs(business_id: str, m: Membership = Depends(require_permission("audit.view")), db: Session = Depends(get_db)):
    rows = db.query(AuditLog).filter_by(business_id=business_id).order_by(AuditLog.created_at.desc()).limit(100).all()
    return [AuditOut(id=r.id,business_id=r.business_id,actor_user_id=r.actor_user_id,action=r.action,
        entity_type=r.entity_type,entity_id=r.entity_id,details=r.details,created_at=r.created_at.isoformat()) for r in rows]

@router.get("/roles")
def roles(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from ..users_service import ensure_default_roles, role_dict
    from ..models import UserRole
    ensure_default_roles(db)
    roles = db.query(UserRole).order_by(UserRole.sort_order).all()
    return {"roles": [r.key for r in roles],
            "permissions": {r.key: expand(role_permissions(r.key)) for r in roles}}
