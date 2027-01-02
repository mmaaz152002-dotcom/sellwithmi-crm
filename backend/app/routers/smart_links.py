"""Smart Links API + public click endpoint.

Permissions: smart links are email/marketing assets, so reads/stats use
email.view and create/update/delete/signed-url use email.edit (the
closest existing permissions; there is no marketing.* permission).
Business isolation: every CRUD/stats query is scoped to the path
business; a link id from another business is a 404, never a leak.

Public GET /s/{slug}?t=<signed token> always redirects to the stored
destination (never a query param). Valid token + human UA runs actions;
invalid/tampered token or bot/scanner UA redirects with no actions and
no attribution. Unknown/inactive slug, or a tokenless slug that exists
in more than one business (ambiguous), is a 404.
"""
import json, time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_permission
from ..models import ContactBusiness, Membership, SmartLink, User
from ..pagination import envelope, page_params, paginate_query
from ..smart_link_service import (SOURCE_TYPES, SmartLinkError, link_stats,
                                  normalize_actions, parse_actions,
                                  parse_token, placeholder, public_url,
                                  record_click, signed_url, stats_summary,
                                  validate_destination_url, validate_slug)
from ..system_log_service import log_system_event

router = APIRouter()


class SmartLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=1, max_length=120)
    destination_url: str = Field(min_length=1, max_length=2000)
    actions: list[dict] = Field(default_factory=list, max_length=20)
    is_active: bool = True


class SmartLinkPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=200)
    slug: str | None = Field(default=None, min_length=1, max_length=120)
    destination_url: str | None = Field(default=None, min_length=1,
                                        max_length=2000)
    actions: list[dict] | None = Field(default=None, max_length=20)
    is_active: bool | None = None


class SignedUrlIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    contact_business_id: str
    source_type: str | None = Field(default="manual", max_length=30)
    source_id: str | None = Field(default=None, max_length=36)
    expires_days: float | None = Field(default=None, gt=0, le=3650)


def _masked_actions(link: SmartLink) -> list[dict]:
    """Webhook secrets are write-only: never returned by any API."""
    actions = parse_actions(link)
    for action in actions:
        cfg = action.get("config") or {}
        if action.get("type") == "webhook" and cfg.get("secret"):
            cfg["secret"] = "***"
            cfg["has_secret"] = True
    return actions


def serialize(link: SmartLink, stats: dict | None = None) -> dict:
    return {
        "id": link.id, "business_id": link.business_id, "name": link.name,
        "slug": link.slug, "destination_url": link.destination_url,
        "actions": _masked_actions(link), "is_active": link.is_active,
        "created_by_user_id": link.created_by_user_id,
        "created_at": link.created_at.isoformat() if link.created_at else None,
        "updated_at": link.updated_at.isoformat() if link.updated_at else None,
        "public_url": public_url(link), "placeholder": placeholder(link),
        "stats": stats or {"total_clicks": 0, "human_clicks": 0,
                           "unique_clicks": 0, "last_clicked_at": None},
    }


def _get_link(db: Session, business_id: str, link_id: str) -> SmartLink:
    link = db.query(SmartLink).filter(
        SmartLink.id == link_id, SmartLink.business_id == business_id,
        SmartLink.deleted_at.is_(None)).first()
    if not link:
        raise HTTPException(404, "Smart link not found")
    return link


def _validate(db, business_id, *, slug, destination_url, actions,
              exclude_id=None):
    try:
        slug = validate_slug(slug)
        destination_url = validate_destination_url(destination_url)
        actions = normalize_actions(db, business_id, actions)
    except SmartLinkError as exc:
        raise HTTPException(422, str(exc))
    clash = db.query(SmartLink).filter(
        SmartLink.business_id == business_id, SmartLink.slug == slug)
    if exclude_id:
        clash = clash.filter(SmartLink.id != exclude_id)
    if clash.first():
        raise HTTPException(
            409, f"Slug '{slug}' is already used in this business")
    return slug, destination_url, actions


@router.get("/api/v1/businesses/{business_id}/smart-links")
def list_smart_links(business_id: str, search: str | None = None,
                     is_active: bool | None = None,
                     paging: tuple[int, int] = Depends(page_params),
                     m: Membership = Depends(require_permission("email.view")),
                     db: Session = Depends(get_db)):
    page, page_size = paging
    q = db.query(SmartLink).filter(
        SmartLink.business_id == business_id,
        SmartLink.deleted_at.is_(None))
    if is_active is not None:
        q = q.filter(SmartLink.is_active.is_(is_active))
    if search:
        like = f"%{search.strip().lower()}%"
        from sqlalchemy import func, or_
        q = q.filter(or_(func.lower(SmartLink.name).like(like),
                         func.lower(SmartLink.slug).like(like),
                         func.lower(SmartLink.destination_url).like(like)))
    rows, total = paginate_query(
        q.order_by(SmartLink.created_at.desc(), SmartLink.id.desc()),
        page, page_size)
    stats = stats_summary(db, [r.id for r in rows])
    return envelope([serialize(r, stats.get(r.id)) for r in rows],
                    total, page, page_size)


@router.post("/api/v1/businesses/{business_id}/smart-links", status_code=201)
def create_smart_link(business_id: str, body: SmartLinkIn,
                      user: User = Depends(current_user),
                      m: Membership = Depends(require_permission("email.edit")),
                      db: Session = Depends(get_db)):
    slug, destination_url, actions = _validate(
        db, business_id, slug=body.slug,
        destination_url=body.destination_url, actions=body.actions)
    link = SmartLink(business_id=business_id, name=body.name.strip(),
                     slug=slug, destination_url=destination_url,
                     actions=json.dumps(actions), is_active=body.is_active,
                     created_by_user_id=user.id)
    db.add(link)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"Slug '{slug}' is already used in this business")
    audit(db, business_id=business_id, actor_id=user.id,
          action="smart_link.created", entity_type="smart_link",
          entity_id=link.id, details={"slug": slug, "name": link.name})
    db.commit()
    db.refresh(link)
    return serialize(link)


@router.get("/api/v1/businesses/{business_id}/smart-links/{link_id}")
def get_smart_link(business_id: str, link_id: str,
                   m: Membership = Depends(require_permission("email.view")),
                   db: Session = Depends(get_db)):
    link = _get_link(db, business_id, link_id)
    return serialize(link, stats_summary(db, [link.id]).get(link.id))


@router.patch("/api/v1/businesses/{business_id}/smart-links/{link_id}")
def update_smart_link(business_id: str, link_id: str, body: SmartLinkPatch,
                      user: User = Depends(current_user),
                      m: Membership = Depends(require_permission("email.edit")),
                      db: Session = Depends(get_db)):
    link = _get_link(db, business_id, link_id)
    if body.actions is not None:
        existing = parse_actions(link)
        for i, action in enumerate(body.actions):
            cfg = action.get("config") or {}
            if action.get("type") == "webhook" \
                    and cfg.get("secret") == "***" and i < len(existing) \
                    and existing[i].get("type") == "webhook":
                cfg["secret"] = (existing[i].get("config") or {}).get("secret")
            cfg.pop("has_secret", None)
    slug, destination_url, actions = _validate(
        db, business_id,
        slug=body.slug if body.slug is not None else link.slug,
        destination_url=(body.destination_url
                         if body.destination_url is not None
                         else link.destination_url),
        actions=body.actions if body.actions is not None
        else parse_actions(link),
        exclude_id=link.id)
    if body.name is not None:
        link.name = body.name.strip()
    link.slug, link.destination_url = slug, destination_url
    link.actions = json.dumps(actions)
    if body.is_active is not None:
        link.is_active = body.is_active
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"Slug '{slug}' is already used in this business")
    audit(db, business_id=business_id, actor_id=user.id,
          action="smart_link.updated", entity_type="smart_link",
          entity_id=link.id, details={"slug": slug})
    db.commit()
    db.refresh(link)
    return serialize(link, stats_summary(db, [link.id]).get(link.id))


@router.delete("/api/v1/businesses/{business_id}/smart-links/{link_id}")
def delete_smart_link(business_id: str, link_id: str,
                      user: User = Depends(current_user),
                      m: Membership = Depends(require_permission("email.edit")),
                      db: Session = Depends(get_db)):
    from ..models import now
    link = _get_link(db, business_id, link_id)
    link.deleted_at = now()
    link.is_active = False
    audit(db, business_id=business_id, actor_id=user.id,
          action="smart_link.deleted", entity_type="smart_link",
          entity_id=link.id, details={"slug": link.slug})
    db.commit()
    return {"deleted": True, "id": link.id}


@router.get("/api/v1/businesses/{business_id}/smart-links/{link_id}/stats")
def smart_link_stats(business_id: str, link_id: str,
                     recent_limit: int = Query(default=50, ge=1, le=200),
                     m: Membership = Depends(require_permission("email.view")),
                     db: Session = Depends(get_db)):
    link = _get_link(db, business_id, link_id)
    return {**link_stats(db, link, recent_limit=recent_limit),
            "slug": link.slug, "name": link.name}


@router.post("/api/v1/businesses/{business_id}/smart-links/{link_id}/signed-url")
def mint_signed_url(business_id: str, link_id: str, body: SignedUrlIn,
                    m: Membership = Depends(require_permission("email.edit")),
                    db: Session = Depends(get_db)):
    link = _get_link(db, business_id, link_id)
    if not link.is_active:
        raise HTTPException(409, "Smart link is inactive")
    if body.source_type and body.source_type not in SOURCE_TYPES:
        raise HTTPException(
            422, f"source_type must be one of {sorted(SOURCE_TYPES)}")
    cb = db.query(ContactBusiness).filter(
        ContactBusiness.id == body.contact_business_id,
        ContactBusiness.business_id == business_id,
        ContactBusiness.deleted_at.is_(None)).first()
    if not cb:
        raise HTTPException(404, "Contact not found in this business")
    return {"url": signed_url(link, cb, source_type=body.source_type,
                              source_id=body.source_id,
                              expires_days=body.expires_days),
            "smart_link_id": link.id, "contact_business_id": cb.id,
            "source_type": body.source_type, "source_id": body.source_id}


# ------------------------------------------------------------- public click
_click_hits: dict[str, deque] = defaultdict(deque)


def _click_rate_limited(request: Request, slug: str) -> bool:
    """60 recorded clicks/min per IP+slug (per process, like main.py
    limits). Excess clicks still redirect; they just record/run nothing,
    so a flood cannot spam timelines or actions."""
    ip = request.client.host if request.client else "unknown"
    q = _click_hits[f"{ip}:{slug}"]
    now_ts = time.time()
    while q and q[0] < now_ts - 60:
        q.popleft()
    if len(q) >= 60:
        return True
    q.append(now_ts)
    return False

_NOT_FOUND = HTMLResponse(
    "<!DOCTYPE html><html><head><title>Link not found</title></head>"
    "<body><h1>Link not found</h1><p>This link is no longer available.</p>"
    "</body></html>", status_code=404)


@router.get("/s/{slug}")
def smart_link_click(slug: str, request: Request, t: str | None = None,
                     db: Session = Depends(get_db)):
    slug = (slug or "").strip().lower()
    payload = parse_token(t)
    link, cb, token_valid = None, None, False
    source_type = source_id = email_send_id = None
    if payload is not None:
        # A correctly-signed token names the exact link+business; if that
        # link is gone/inactive/renamed, 404 rather than guessing another
        # business's same-slug link.
        link = db.query(SmartLink).filter(
            SmartLink.id == payload.get("l"),
            SmartLink.business_id == payload.get("b"),
            SmartLink.slug == slug, SmartLink.is_active.is_(True),
            SmartLink.deleted_at.is_(None)).first()
        if not link:
            return _NOT_FOUND
        cb = db.query(ContactBusiness).filter(
            ContactBusiness.id == payload.get("cb"),
            ContactBusiness.business_id == link.business_id,
            ContactBusiness.deleted_at.is_(None)).first()
        if cb and payload.get("c") in (None, cb.contact_id):
            token_valid = True
            source_type = payload.get("st") \
                if payload.get("st") in SOURCE_TYPES else None
            source_id = payload.get("si")
            email_send_id = payload.get("send")
        else:
            cb = None
    else:
        # No/invalid token: redirect without actions/attribution only when
        # the slug resolves to exactly one active link across businesses.
        matches = db.query(SmartLink).filter(
            SmartLink.slug == slug, SmartLink.is_active.is_(True),
            SmartLink.deleted_at.is_(None)).limit(2).all()
        if len(matches) != 1:
            return _NOT_FOUND
        link = matches[0]
    if _click_rate_limited(request, slug):
        return Response(status_code=302, headers={
            "Location": link.destination_url, "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer"})
    try:
        record_click(
            db, link, cb=cb, token_valid=token_valid,
            source_type=source_type, source_id=source_id,
            email_send_id=email_send_id,
            user_agent=request.headers.get("user-agent"),
            headers=dict(request.headers),
            ip=request.client.host if request.client else None,
            method=request.method)
        db.commit()
    except Exception as exc:  # the redirect must survive a logging failure
        db.rollback()
        log_system_event(db, level="error", source="smart_links",
                         message=f"Smart link click failed: {exc}", exc=exc,
                         business_id=link.business_id,
                         context={"smart_link_id": link.id, "slug": slug})
    return Response(status_code=302, headers={
        "Location": link.destination_url, "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer"})
