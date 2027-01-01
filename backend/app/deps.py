from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from .db import get_db
from .models import Business, Membership, User
from .permissions import has_permission
from .security import decode_access_token

def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get("access_token") or ""
    if request.headers.get("authorization","").lower().startswith("bearer "):
        token = request.headers["authorization"][7:]
    uid = decode_access_token(token) if token else None
    user = db.get(User, uid) if uid else None
    if not user or not user.is_active:
        raise HTTPException(401, "Not authenticated")
    return user

def get_membership(db: Session, user: User, business_id: str) -> Membership:
    m = db.query(Membership).filter_by(user_id=user.id, business_id=business_id).first()
    business = db.get(Business, business_id)
    if not m or not business or business.deleted_at:
        raise HTTPException(404, "Business not found")
    return m

def require_permission(permission: str):
    def dep(business_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Membership:
        m = get_membership(db, user, business_id)
        if not has_permission(m.role, permission):
            raise HTTPException(403, f"Missing permission: {permission}")
        return m
    return dep
