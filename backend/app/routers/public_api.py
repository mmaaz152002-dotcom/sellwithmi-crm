"""Phase 12: per-business API management + public API + outgoing webhooks.

Management endpoints (cookie auth, api_keys.manage):
  /api/v1/businesses/{id}/api-keys, /webhooks, /api-usage
Public endpoints (API key auth; key determines business):
  /api/public/v1/contacts|companies|deals|events|subscriptions|sync/...
"""
import base64, hashlib, json
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..api_service import (API_SCOPES, WEBHOOK_EVENTS, attempt_delivery,
                           audit_api, authenticate_api_key, aware,
                           generate_api_key, generate_webhook_secret,
                           queue_webhook_event, serialize_api_key,
                           serialize_delivery, serialize_webhook,
                           expand_scopes, validate_ip_allowlist, validate_scopes,
                           validate_webhook_events, validate_webhook_url)
from ..audit import audit
from ..automation_service import emit_event
from ..db import get_db
from ..deps import require_permission
from ..models import (ApiIdempotencyRecord, ApiKey, Company, Contact,
                      ContactBusiness, ContactList, ContactListMember,
                      ContactTag, Deal, Membership, Pipeline, PipelineStage,
                      Subscription, Tag, TimelineEvent, WebhookDelivery,
                      WebhookSubscription)
from .contacts import (CB_FIELDS, PERSON_FIELDS, check_company, check_owner,
                       create_cb, event as timeline_event, get_cb, lists_of,
                       serialize_cb, serialize_cbs, serialize_company, set_custom,
                       set_tags_lists, tags_of, validate_cb_values)
from .deals import (DealIn, ExitIn, LineItemIn, apply_exit, apply_won,
                    build_line_items, get_deal, get_pipeline, get_stage,
                    record_history, serialize_deal, serialize_deals, set_deal_tags)
from .finance import serialize_subscription
from ..deal_payments import reverse_deal_payment

router = APIRouter(tags=["public-api"])


def now():
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ schemas
class ApiKeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    scopes: list[str] = Field(min_length=1, max_length=80)
    ip_allowlist: list[str] = Field(default_factory=list, max_length=50)
    rate_limit_per_minute: int = Field(default=300, ge=1, le=100000)
    expires_at: datetime | None = None


class WebhookIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    url: str = Field(min_length=1, max_length=1000)
    events: list[str] = Field(min_length=1, max_length=30)
    is_active: bool = True


class WebhookPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    url: str | None = Field(default=None, min_length=1, max_length=1000)
    events: list[str] | None = Field(default=None, min_length=1, max_length=30)
    is_active: bool | None = None


class ContactApiIn(BaseModel):
    first_name: str = Field(default="", max_length=120)
    last_name: str = Field(default="", max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=50)
    whatsapp: str | None = Field(default=None, max_length=50)
    job_title: str | None = Field(default=None, max_length=160)
    address: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    language: str | None = Field(default=None, max_length=40)
    timezone: str | None = Field(default=None, max_length=64)
    website: str | None = Field(default=None, max_length=300)
    linkedin: str | None = Field(default=None, max_length=300)
    avatar_url: str | None = Field(default=None, max_length=500)
    company_id: str | None = None
    company_name: str | None = Field(default=None, max_length=240)
    company_domain: str | None = Field(default=None, max_length=240)
    company_external_id: str | None = Field(default=None, max_length=160)
    company_role: str | None = Field(default=None, max_length=80)
    lifecycle_stage: str = "lead"
    lead_score: int = Field(default=0, ge=0, le=1000)
    email_status: str = "subscribed"
    consent_status: str = "unknown"
    consent_source: str | None = Field(default=None, max_length=160)
    owner_user_id: str | None = None
    source: str | None = Field(default=None, max_length=120)
    external_id: str | None = Field(default=None, max_length=160)
    external_source: str | None = Field(default=None, max_length=80)
    tag_ids: list[str] = Field(default_factory=list, max_length=100)
    list_ids: list[str] = Field(default_factory=list, max_length=100)
    tag_names: list[str] = Field(default_factory=list, max_length=100)
    list_names: list[str] = Field(default_factory=list, max_length=100)
    custom_fields: dict[str, Any] = {}
    client_updated_at: datetime | None = None


class ContactApiPatch(BaseModel):
    first_name: str | None = Field(default=None, max_length=120)
    last_name: str | None = Field(default=None, max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=50)
    whatsapp: str | None = Field(default=None, max_length=50)
    job_title: str | None = Field(default=None, max_length=160)
    address: str | None = Field(default=None, max_length=300)
    city: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    language: str | None = Field(default=None, max_length=40)
    timezone: str | None = Field(default=None, max_length=64)
    website: str | None = Field(default=None, max_length=300)
    linkedin: str | None = Field(default=None, max_length=300)
    avatar_url: str | None = Field(default=None, max_length=500)
    company_id: str | None = None
    company_name: str | None = Field(default=None, max_length=240)
    company_domain: str | None = Field(default=None, max_length=240)
    company_external_id: str | None = Field(default=None, max_length=160)
    company_role: str | None = Field(default=None, max_length=80)
    lifecycle_stage: str | None = None
    lead_score: int | None = Field(default=None, ge=0, le=1000)
    email_status: str | None = None
    consent_status: str | None = None
    consent_source: str | None = Field(default=None, max_length=160)
    owner_user_id: str | None = None
    source: str | None = Field(default=None, max_length=120)
    external_id: str | None = Field(default=None, max_length=160)
    external_source: str | None = Field(default=None, max_length=80)
    tag_ids: list[str] | None = Field(default=None, max_length=100)
    list_ids: list[str] | None = Field(default=None, max_length=100)
    tag_names: list[str] | None = Field(default=None, max_length=100)
    list_names: list[str] | None = Field(default=None, max_length=100)
    custom_fields: dict[str, Any] | None = None
    client_updated_at: datetime | None = None


class BulkUpsertIn(BaseModel):
    contacts: list[ContactApiIn] = Field(min_length=1, max_length=500)
    conflict_policy: str = Field(default="last_write", pattern=r"^(last_write|skip_older)$")


class CompanyApiIn(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    domain: str | None = Field(default=None, max_length=240)
    industry: str | None = Field(default=None, max_length=160)
    size: str | None = Field(default=None, max_length=60)
    country: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=300)
    website: str | None = Field(default=None, max_length=300)
    vat_id: str | None = Field(default=None, max_length=80)
    billing_name: str | None = Field(default=None, max_length=240)
    billing_email: EmailStr | None = None
    billing_address: str | None = Field(default=None, max_length=300)
    owner_user_id: str | None = None
    external_id: str | None = Field(default=None, max_length=160)
    external_source: str | None = Field(default=None, max_length=80)
    client_updated_at: datetime | None = None


class CompanyApiPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=240)
    domain: str | None = Field(default=None, max_length=240)
    industry: str | None = Field(default=None, max_length=160)
    size: str | None = Field(default=None, max_length=60)
    country: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=300)
    website: str | None = Field(default=None, max_length=300)
    vat_id: str | None = Field(default=None, max_length=80)
    billing_name: str | None = Field(default=None, max_length=240)
    billing_email: EmailStr | None = None
    billing_address: str | None = Field(default=None, max_length=300)
    owner_user_id: str | None = None
    external_id: str | None = Field(default=None, max_length=160)
    external_source: str | None = Field(default=None, max_length=80)


class TagAttachIn(BaseModel):
    tag_id: str | None = None
    name: str | None = Field(default=None, max_length=120)


class ListAttachIn(BaseModel):
    list_id: str | None = None
    name: str | None = Field(default=None, max_length=160)


class DealApiIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=10000)
    pipeline_id: str | None = None
    pipeline_name: str | None = Field(default=None, max_length=200)
    stage_id: str | None = None
    stage_name: str | None = Field(default=None, max_length=160)
    contact_business_id: str | None = None
    contact_external_id: str | None = Field(default=None, max_length=160)
    contact_external_source: str | None = Field(default=None, max_length=80)
    contact_email: EmailStr | None = None
    company_id: str | None = None
    owner_user_id: str | None = None
    currency: str = Field(default="EUR", min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    probability: int | None = Field(default=None, ge=0, le=100)
    expected_close_date: datetime | None = None
    source: str | None = Field(default=None, max_length=120)
    next_action: str | None = Field(default=None, max_length=300)
    next_action_date: datetime | None = None
    tag_ids: list[str] = Field(default_factory=list, max_length=100)
    line_items: list[LineItemIn] = Field(default_factory=list, max_length=100)


class DealMoveApiIn(BaseModel):
    stage_id: str | None = None
    stage_name: str | None = Field(default=None, max_length=160)
    exit: ExitIn | None = None
    won_reason: str | None = Field(default=None, max_length=500)


class EventTrackIn(BaseModel):
    event_name: str = Field(min_length=1, max_length=120, pattern=r"^[a-zA-Z0-9_.\-]+$")
    contact_business_id: str | None = None
    contact_external_id: str | None = Field(default=None, max_length=160)
    contact_external_source: str | None = Field(default=None, max_length=80)
    contact_email: EmailStr | None = None
    deal_id: str | None = None
    properties: dict[str, Any] = {}
    occurred_at: datetime | None = None


# ------------------------------------------------------------------ helpers
def _cursor_encode(updated_at, row_id):
    raw = json.dumps({"u": aware(updated_at).isoformat(), "id": row_id})
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _cursor_decode(cursor):
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        return datetime.fromisoformat(data["u"]), data["id"]
    except Exception:
        raise HTTPException(422, "Invalid cursor")


def _paginate(rows, limit, serializer):
    page = rows[:limit]
    next_cursor = None
    if len(rows) > limit and page:
        last = page[-1]
        next_cursor = _cursor_encode(last.updated_at, last.id)
    data = serializer(page) if getattr(serializer, "batch", False) else [serializer(r) for r in page]
    return {"data": data, "next_cursor": next_cursor,
            "has_more": next_cursor is not None}


def _apply_cursor(q, model, cursor):
    if not cursor:
        return q
    updated_at, row_id = _cursor_decode(cursor)
    return q.filter(or_(model.updated_at > updated_at,
                        (model.updated_at == updated_at) & (model.id > row_id)))


def _idem_lookup(db, key, request, payload: dict):
    """Return stored JSONResponse on replay, raise on payload mismatch."""
    idem = request.headers.get("idempotency-key")
    if not idem:
        return None, None
    if len(idem) > 200:
        raise HTTPException(422, "Idempotency-Key too long")
    request_hash = hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    record = db.query(ApiIdempotencyRecord).filter_by(
        business_id=key.business_id, api_key_id=key.id, idempotency_key=idem,
        method=request.method, path=request.url.path).first()
    if record:
        if record.request_hash != request_hash:
            raise HTTPException(409, "Idempotency-Key already used with a different payload")
        return JSONResponse(json.loads(record.response_body),
                            status_code=record.response_status), (idem, request_hash)
    return None, (idem, request_hash)


def _idem_store(db, key, request, token, status, body: dict):
    if not token:
        return
    idem, request_hash = token
    db.add(ApiIdempotencyRecord(
        business_id=key.business_id, api_key_id=key.id, idempotency_key=idem,
        method=request.method, path=request.url.path, request_hash=request_hash,
        response_status=status, response_body=json.dumps(body, default=str)))


def _resolve_company(db, business_id, data: dict, create=True):
    if data.get("company_id"):
        return check_company(db, business_id, data["company_id"])
    comp = None
    if data.get("company_external_id"):
        comp = db.query(Company).filter_by(
            business_id=business_id, external_id=data["company_external_id"])
        if data.get("external_source"):
            comp = comp.filter_by(external_source=data["external_source"])
        comp = comp.filter(Company.deleted_at.is_(None)).first()
    if not comp and data.get("company_domain"):
        comp = db.query(Company).filter_by(
            business_id=business_id, domain=data["company_domain"].lower()
        ).filter(Company.deleted_at.is_(None)).first()
    if not comp and data.get("company_name"):
        comp = db.query(Company).filter_by(
            business_id=business_id, name=data["company_name"]
        ).filter(Company.deleted_at.is_(None)).first()
    if not comp and create and (data.get("company_name") or data.get("company_domain")):
        comp = Company(business_id=business_id,
                       name=data.get("company_name") or data["company_domain"],
                       domain=(data.get("company_domain") or "").lower() or None,
                       external_id=data.get("company_external_id"),
                       external_source=data.get("external_source"))
        db.add(comp); db.flush()
    return comp


def _tag_ids_by_names(db, business_id, names, create=True):
    ids = []
    for name in names or []:
        tag = db.query(Tag).filter_by(business_id=business_id, name=name).first()
        if not tag and create:
            tag = Tag(business_id=business_id, name=name)
            db.add(tag); db.flush()
        if tag:
            ids.append(tag.id)
    return ids


def _list_ids_by_names(db, business_id, names, create=True):
    ids = []
    for name in names or []:
        lst = db.query(ContactList).filter_by(business_id=business_id, name=name).first()
        if not lst and create:
            lst = ContactList(business_id=business_id, name=name)
            db.add(lst); db.flush()
        if lst:
            ids.append(lst.id)
    return ids


def find_contact_cb(db, business_id, data: dict):
    """Locate existing contact-business by external id, then email."""
    if data.get("external_id"):
        q = db.query(ContactBusiness).filter_by(
            business_id=business_id, external_id=data["external_id"])
        if data.get("external_source"):
            q = q.filter_by(external_source=data["external_source"])
        cb = q.first()
        if cb:
            return cb
    if data.get("email"):
        return (db.query(ContactBusiness)
                .join(Contact, Contact.id == ContactBusiness.contact_id)
                .filter(ContactBusiness.business_id == business_id,
                        func.lower(Contact.email) == data["email"].lower()).first())
    return None


def apply_contact_update(db, business_id, cb, data: dict):
    """Apply provided fields to an existing contact. Caller commits."""
    validate_cb_values(data)
    check_owner(db, business_id, data.get("owner_user_id"))
    old_lifecycle = cb.lifecycle_stage
    person = cb.contact
    if data.get("email"):
        clash = db.query(Contact).filter(
            func.lower(Contact.email) == data["email"].lower(),
            Contact.id != person.id).first()
        if clash:
            raise HTTPException(409, "Another person already uses this email")
        data = {**data, "email": data["email"].lower()}
    comp = _resolve_company(db, business_id, data)
    if comp is not None:
        data = {**data, "company_id": comp.id}
    elif "company_id" in data:
        check_company(db, business_id, data["company_id"])
    for k in PERSON_FIELDS:
        if k in data and data[k] is not None:
            setattr(person, k, data[k])
    for k in CB_FIELDS:
        if k in data and data[k] is not None:
            setattr(cb, k, data[k])
    if data.get("consent_status") == "granted":
        cb.consent_at = now()
    cb.deleted_at = None
    db.flush()
    tag_ids = data.get("tag_ids")
    if data.get("tag_names"):
        tag_ids = sorted(set(tag_ids or []) |
                         set(_tag_ids_by_names(db, business_id, data["tag_names"])))
    list_ids = data.get("list_ids")
    if data.get("list_names"):
        list_ids = sorted(set(list_ids or []) |
                          set(_list_ids_by_names(db, business_id, data["list_names"])))
    if tag_ids is not None or list_ids is not None:
        # Merge with existing memberships on sync (never silently drop tags).
        if tag_ids is not None:
            tag_ids = sorted(set(tag_ids) | {t.id for t in tags_of(db, cb.id)})
        if list_ids is not None:
            list_ids = sorted(set(list_ids) | {l.id for l in lists_of(db, cb.id)})
        set_tags_lists(db, business_id, cb, tag_ids, list_ids)
    if data.get("custom_fields"):
        set_custom(db, business_id, cb, data["custom_fields"])
    timeline_event(db, business_id, cb.id, None, "contact_updated",
                   "Contact updated via API", {"fields": sorted(data.keys())})
    if cb.lifecycle_stage != old_lifecycle:
        emit_event(db, business_id, "lifecycle_changed",
                   {"contact_business_id": cb.id, "lifecycle_stage": cb.lifecycle_stage},
                   event_key=f"lifecycle:{cb.id}:{old_lifecycle}->{cb.lifecycle_stage}:{now().isoformat()}")
    queue_webhook_event(db, business_id, "contact.updated",
                        {"contact_business_id": cb.id, "email": person.email,
                         "external_id": cb.external_id,
                         "external_source": cb.external_source},
                        event_id=f"contact.updated:{cb.id}:{now().isoformat()}")
    return cb


def upsert_contact(db, business_id, data: dict, conflict_policy="last_write"):
    """Returns (cb, action) where action in created|updated|skipped."""
    existing = find_contact_cb(db, business_id, data)
    if existing:
        client_updated = aware(data.get("client_updated_at"))
        if (conflict_policy == "skip_older" and client_updated
                and aware(existing.updated_at) and aware(existing.updated_at) > client_updated):
            return existing, "skipped"
        return apply_contact_update(db, business_id, existing, data), "updated"
    comp = _resolve_company(db, business_id, data)
    create_data = {k: v for k, v in data.items()
                   if k not in ("company_name", "company_domain",
                                "company_external_id", "tag_names", "list_names",
                                "client_updated_at")}
    if comp is not None:
        create_data["company_id"] = comp.id
    create_data["tag_ids"] = sorted(set(create_data.get("tag_ids") or []) |
                                    set(_tag_ids_by_names(db, business_id, data.get("tag_names"))))
    create_data["list_ids"] = sorted(set(create_data.get("list_ids") or []) |
                                     set(_list_ids_by_names(db, business_id, data.get("list_names"))))
    cb = create_cb(db, business_id, None, create_data)
    emit_event(db, business_id, "contact_created",
               {"contact_business_id": cb.id, "lifecycle_stage": cb.lifecycle_stage,
                "external_id": cb.external_id, "source": cb.source},
               event_key=f"contact_created:{cb.id}")
    return cb, "created"


# ------------------------------------------------------------------ management: API keys
def _get_key(db, business_id, key_id):
    key = db.query(ApiKey).filter_by(id=key_id, business_id=business_id).first()
    if not key:
        raise HTTPException(404, "API key not found")
    return key


@router.get("/api/v1/businesses/{business_id}/api-keys")
def list_api_keys(business_id: str,
                  m: Membership = Depends(require_permission("api_keys.manage")),
                  db: Session = Depends(get_db)):
    rows = db.query(ApiKey).filter_by(business_id=business_id) \
        .order_by(ApiKey.created_at.desc()).all()
    return {"data": [serialize_api_key(k) for k in rows],
            "available_scopes": sorted(API_SCOPES)}


@router.post("/api/v1/businesses/{business_id}/api-keys", status_code=201)
def create_api_key(business_id: str, body: ApiKeyIn,
                   m: Membership = Depends(require_permission("api_keys.manage")),
                   db: Session = Depends(get_db)):
    full, prefix, key_hash = generate_api_key()
    key = ApiKey(business_id=business_id, name=body.name, prefix=prefix,
                 key_hash=key_hash, scopes=json.dumps(expand_scopes(body.scopes, m.role)),
                 ip_allowlist=json.dumps(validate_ip_allowlist(body.ip_allowlist)),
                 rate_limit_per_minute=body.rate_limit_per_minute,
                 expires_at=aware(body.expires_at), created_by_user_id=m.user_id)
    db.add(key); db.flush()
    audit(db, business_id=business_id, actor_id=m.user_id, action="api_key.create",
          entity_type="api_key", entity_id=key.id,
          details={"name": key.name, "prefix": prefix, "scopes": json.loads(key.scopes)})
    db.commit(); db.refresh(key)
    return {**serialize_api_key(key), "api_key": full,
            "warning": "Copy this key now - it will not be shown again."}


@router.post("/api/v1/businesses/{business_id}/api-keys/{key_id}/revoke")
def revoke_api_key(business_id: str, key_id: str,
                   m: Membership = Depends(require_permission("api_keys.manage")),
                   db: Session = Depends(get_db)):
    key = _get_key(db, business_id, key_id)
    if not key.revoked_at:
        key.revoked_at = now()
    audit(db, business_id=business_id, actor_id=m.user_id, action="api_key.revoke",
          entity_type="api_key", entity_id=key.id, details={"prefix": key.prefix})
    db.commit()
    return serialize_api_key(key)


@router.post("/api/v1/businesses/{business_id}/api-keys/{key_id}/rotate", status_code=201)
def rotate_api_key(business_id: str, key_id: str,
                   m: Membership = Depends(require_permission("api_keys.manage")),
                   db: Session = Depends(get_db)):
    old = _get_key(db, business_id, key_id)
    full, prefix, key_hash = generate_api_key()
    key = ApiKey(business_id=business_id, name=old.name, prefix=prefix,
                 key_hash=key_hash, scopes=old.scopes, ip_allowlist=old.ip_allowlist,
                 rate_limit_per_minute=old.rate_limit_per_minute,
                 expires_at=old.expires_at, created_by_user_id=m.user_id)
    old.revoked_at = now()
    db.add(key); db.flush()
    audit(db, business_id=business_id, actor_id=m.user_id, action="api_key.rotate",
          entity_type="api_key", entity_id=key.id,
          details={"old_prefix": old.prefix, "new_prefix": prefix})
    db.commit(); db.refresh(key)
    return {**serialize_api_key(key), "api_key": full,
            "warning": "Copy this key now - it will not be shown again. The old key is revoked."}


# ------------------------------------------------------------------ management: webhooks
def _get_webhook(db, business_id, webhook_id):
    sub = db.query(WebhookSubscription).filter_by(
        id=webhook_id, business_id=business_id).filter(
        WebhookSubscription.deleted_at.is_(None)).first()
    if not sub:
        raise HTTPException(404, "Webhook not found")
    return sub


@router.get("/api/v1/businesses/{business_id}/webhooks")
def list_webhooks(business_id: str,
                  m: Membership = Depends(require_permission("api_keys.manage")),
                  db: Session = Depends(get_db)):
    rows = db.query(WebhookSubscription).filter_by(business_id=business_id) \
        .filter(WebhookSubscription.deleted_at.is_(None)) \
        .order_by(WebhookSubscription.created_at.desc()).all()
    return {"data": [serialize_webhook(s) for s in rows],
            "available_events": sorted(WEBHOOK_EVENTS)}


@router.post("/api/v1/businesses/{business_id}/webhooks", status_code=201)
def create_webhook(business_id: str, body: WebhookIn,
                   m: Membership = Depends(require_permission("api_keys.manage")),
                   db: Session = Depends(get_db)):
    secret, secret_prefix, encrypted = generate_webhook_secret()
    sub = WebhookSubscription(
        business_id=business_id, name=body.name,
        url=validate_webhook_url(body.url),
        events=json.dumps(validate_webhook_events(body.events)),
        secret_encrypted=encrypted, secret_prefix=secret_prefix,
        is_active=body.is_active, created_by_user_id=m.user_id)
    db.add(sub); db.flush()
    audit(db, business_id=business_id, actor_id=m.user_id, action="webhook.create",
          entity_type="webhook", entity_id=sub.id,
          details={"name": sub.name, "url": sub.url, "events": body.events})
    db.commit(); db.refresh(sub)
    return {**serialize_webhook(sub), "secret": secret,
            "warning": "Copy this secret now - it will not be shown again. "
                       "Verify X-CRM-Signature = sha256=HMAC_SHA256(secret, timestamp + '.' + body)."}


@router.patch("/api/v1/businesses/{business_id}/webhooks/{webhook_id}")
def patch_webhook(business_id: str, webhook_id: str, body: WebhookPatch,
                  m: Membership = Depends(require_permission("api_keys.manage")),
                  db: Session = Depends(get_db)):
    sub = _get_webhook(db, business_id, webhook_id)
    data = body.model_dump(exclude_unset=True)
    if "url" in data:
        data["url"] = validate_webhook_url(data["url"])
    if "events" in data:
        data["events"] = json.dumps(validate_webhook_events(data["events"]))
    for k, v in data.items():
        setattr(sub, k, v)
    if data.get("is_active"):
        sub.disabled_at = None
        sub.disabled_reason = None
        sub.consecutive_failures = 0
    audit(db, business_id=business_id, actor_id=m.user_id, action="webhook.update",
          entity_type="webhook", entity_id=sub.id, details={"fields": sorted(data)})
    db.commit(); db.refresh(sub)
    return serialize_webhook(sub)


@router.delete("/api/v1/businesses/{business_id}/webhooks/{webhook_id}")
def delete_webhook(business_id: str, webhook_id: str,
                   m: Membership = Depends(require_permission("api_keys.manage")),
                   db: Session = Depends(get_db)):
    sub = _get_webhook(db, business_id, webhook_id)
    sub.deleted_at = now(); sub.is_active = False
    audit(db, business_id=business_id, actor_id=m.user_id, action="webhook.delete",
          entity_type="webhook", entity_id=sub.id)
    db.commit()
    return {"ok": True}


@router.post("/api/v1/businesses/{business_id}/webhooks/{webhook_id}/rotate-secret")
def rotate_webhook_secret(business_id: str, webhook_id: str,
                          m: Membership = Depends(require_permission("api_keys.manage")),
                          db: Session = Depends(get_db)):
    sub = _get_webhook(db, business_id, webhook_id)
    secret, secret_prefix, encrypted = generate_webhook_secret()
    sub.secret_encrypted = encrypted; sub.secret_prefix = secret_prefix
    audit(db, business_id=business_id, actor_id=m.user_id,
          action="webhook.rotate_secret", entity_type="webhook", entity_id=sub.id)
    db.commit(); db.refresh(sub)
    return {**serialize_webhook(sub), "secret": secret,
            "warning": "Copy this secret now - it will not be shown again."}


@router.post("/api/v1/businesses/{business_id}/webhooks/{webhook_id}/test")
def test_webhook(business_id: str, webhook_id: str,
                 m: Membership = Depends(require_permission("api_keys.manage")),
                 db: Session = Depends(get_db)):
    sub = _get_webhook(db, business_id, webhook_id)
    if not sub.is_active:
        raise HTTPException(422, "Webhook is inactive; activate it before testing")
    event_id = f"test:{sub.id}:{now().isoformat()}"
    envelope = {"id": event_id, "type": "contact.created", "business_id": business_id,
                "created_at": now().isoformat(),
                "data": {"test": True, "message": "Test ping from Agency CRM"}}
    delivery = WebhookDelivery(business_id=business_id, subscription_id=sub.id,
                               event_type="contact.created", event_id=event_id,
                               payload=json.dumps(envelope), status="pending",
                               next_attempt_at=now())
    db.add(delivery); db.flush()
    attempt_delivery(db, delivery)
    audit(db, business_id=business_id, actor_id=m.user_id, action="webhook.test",
          entity_type="webhook", entity_id=sub.id,
          details={"delivery_id": delivery.id, "status": delivery.status})
    db.commit(); db.refresh(delivery)
    return serialize_delivery(delivery)


@router.get("/api/v1/businesses/{business_id}/webhooks/{webhook_id}/deliveries")
def list_deliveries(business_id: str, webhook_id: str,
                    limit: int = Query(default=50, ge=1, le=200),
                    m: Membership = Depends(require_permission("api_keys.manage")),
                    db: Session = Depends(get_db)):
    sub = _get_webhook(db, business_id, webhook_id)
    rows = db.query(WebhookDelivery).filter_by(
        business_id=business_id, subscription_id=sub.id) \
        .order_by(WebhookDelivery.created_at.desc()).limit(limit).all()
    return {"data": [serialize_delivery(d) for d in rows]}


@router.post("/api/v1/businesses/{business_id}/webhooks/{webhook_id}/deliveries/{delivery_id}/retry")
def retry_delivery(business_id: str, webhook_id: str, delivery_id: str,
                   m: Membership = Depends(require_permission("api_keys.manage")),
                   db: Session = Depends(get_db)):
    sub = _get_webhook(db, business_id, webhook_id)
    delivery = db.query(WebhookDelivery).filter_by(
        id=delivery_id, business_id=business_id, subscription_id=sub.id).first()
    if not delivery:
        raise HTTPException(404, "Delivery not found")
    if delivery.status == "succeeded":
        raise HTTPException(422, "Delivery already succeeded")
    if not sub.is_active:
        raise HTTPException(422, "Webhook is inactive; activate it before retrying")
    delivery.status = "pending"
    attempt_delivery(db, delivery)
    db.commit(); db.refresh(delivery)
    return serialize_delivery(delivery)


@router.get("/api/v1/businesses/{business_id}/api-usage")
def api_usage(business_id: str,
              m: Membership = Depends(require_permission("api_keys.manage")),
              db: Session = Depends(get_db)):
    keys = db.query(ApiKey).filter_by(business_id=business_id).all()
    subs = db.query(WebhookSubscription).filter_by(business_id=business_id) \
        .filter(WebhookSubscription.deleted_at.is_(None)).all()
    deliveries = db.query(WebhookDelivery).filter_by(business_id=business_id).all()
    return {
        "business_id": business_id,
        "api_keys": {"total": len(keys),
                     "active": sum(1 for k in keys if not k.revoked_at),
                     "total_requests": sum(k.usage_count or 0 for k in keys)},
        "webhooks": {"total": len(subs),
                     "active": sum(1 for s in subs if s.is_active),
                     "deliveries": len(deliveries),
                     "succeeded": sum(1 for d in deliveries if d.status == "succeeded"),
                     "failed": sum(1 for d in deliveries if d.status in ("failed", "dead")),
                     "pending": sum(1 for d in deliveries if d.status == "pending")},
    }


# ------------------------------------------------------------------ public API
@router.get("/api/public/v1/me", tags=["public-api"])
def public_me(request: Request, db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, scope=None)
    db.commit()
    return {"business_id": key.business_id, "api_key_prefix": key.prefix,
            "scopes": json.loads(key.scopes or "[]")}


@router.get("/api/public/v1/contacts", tags=["public-api"])
def public_list_contacts(request: Request, limit: int = Query(default=50, ge=1, le=200),
                         cursor: str | None = None, updated_since: datetime | None = None,
                         search: str | None = None, lifecycle_stage: str | None = None,
                         external_id: str | None = None, email: str | None = None,
                         db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:read")
    q = (db.query(ContactBusiness)
         .join(Contact, Contact.id == ContactBusiness.contact_id)
         .filter(ContactBusiness.business_id == key.business_id,
                 ContactBusiness.deleted_at.is_(None)))
    if updated_since:
        q = q.filter(ContactBusiness.updated_at >= aware(updated_since))
    if lifecycle_stage:
        q = q.filter(ContactBusiness.lifecycle_stage == lifecycle_stage)
    if external_id:
        q = q.filter(ContactBusiness.external_id == external_id)
    if email:
        q = q.filter(func.lower(Contact.email) == email.lower())
    if search:
        like = f"%{search.lower()}%"
        q = q.filter(or_(func.lower(Contact.first_name).like(like),
                         func.lower(Contact.last_name).like(like),
                         func.lower(Contact.email).like(like)))
    q = _apply_cursor(q, ContactBusiness, cursor)
    rows = q.order_by(ContactBusiness.updated_at.asc(), ContactBusiness.id.asc()) \
        .limit(limit + 1).all()
    db.commit()
    batch = lambda page: serialize_cbs(db, page); batch.batch = True
    return _paginate(rows, limit, batch)


@router.get("/api/public/v1/contacts/{cb_id}", tags=["public-api"])
def public_get_contact(cb_id: str, request: Request, db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:read")
    cb = get_cb(db, key.business_id, cb_id)
    db.commit()
    return serialize_cb(db, cb)


@router.post("/api/public/v1/contacts", status_code=201, tags=["public-api"])
def public_create_contact(body: ContactApiIn, request: Request,
                          db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    data = body.model_dump()
    replay, token = _idem_lookup(db, key, request, data)
    if replay:
        db.commit(); return replay
    if find_contact_cb(db, key.business_id, data):
        raise HTTPException(409, "Contact already exists in this business; use /contacts/upsert")
    cb, _ = upsert_contact(db, key.business_id, data)
    audit_api(db, key, "api.contact.create", "contact", cb.id)
    out = serialize_cb(db, cb)
    _idem_store(db, key, request, token, 201, out)
    db.commit()
    return JSONResponse(out, status_code=201)


@router.post("/api/public/v1/contacts/upsert", tags=["public-api"])
def public_upsert_contact(body: ContactApiIn, request: Request,
                          conflict_policy: str = Query(default="last_write",
                                                       pattern=r"^(last_write|skip_older)$"),
                          db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    data = body.model_dump()
    replay, token = _idem_lookup(db, key, request, {**data, "_policy": conflict_policy})
    if replay:
        db.commit(); return replay
    cb, action = upsert_contact(db, key.business_id, data, conflict_policy)
    audit_api(db, key, f"api.contact.{action}", "contact", cb.id)
    out = {**serialize_cb(db, cb), "_action": action}
    _idem_store(db, key, request, token, 200, out)
    db.commit()
    return out


@router.post("/api/public/v1/contacts/bulk-upsert", tags=["public-api"])
def public_bulk_upsert(body: BulkUpsertIn, request: Request,
                       db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    payload = body.model_dump()
    replay, token = _idem_lookup(db, key, request, payload)
    if replay:
        db.commit(); return replay
    results = []
    counts = {"created": 0, "updated": 0, "skipped": 0, "errors": 0}
    for index, item in enumerate(body.contacts):
        data = item.model_dump()
        try:
            with db.begin_nested():
                cb, action = upsert_contact(db, key.business_id, data, body.conflict_policy)
                result = {"index": index, "id": cb.id, "action": action,
                          "external_id": cb.external_id,
                          "email": cb.contact.email if cb.contact else None}
            counts[action] += 1
            results.append(result)
        except HTTPException as exc:
            counts["errors"] += 1
            results.append({"index": index, "action": "error",
                            "external_id": data.get("external_id"),
                            "email": data.get("email"), "error": str(exc.detail)})
        except Exception as exc:  # per-row isolation; never fail whole batch
            counts["errors"] += 1
            results.append({"index": index, "action": "error",
                            "external_id": data.get("external_id"),
                            "email": data.get("email"), "error": str(exc)[:300]})
    audit_api(db, key, "api.contacts.bulk_upsert", "contact", None, counts)
    out = {"results": results, "counts": counts}
    _idem_store(db, key, request, token, 200, out)
    db.commit()
    return out


@router.patch("/api/public/v1/contacts/{cb_id}", tags=["public-api"])
def public_patch_contact(cb_id: str, body: ContactApiPatch, request: Request,
                         db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    cb = get_cb(db, key.business_id, cb_id)
    apply_contact_update(db, key.business_id, cb, body.model_dump(exclude_unset=True))
    audit_api(db, key, "api.contact.update", "contact", cb.id)
    db.commit(); db.refresh(cb)
    return serialize_cb(db, cb)


@router.delete("/api/public/v1/contacts/{cb_id}", tags=["public-api"])
def public_delete_contact(cb_id: str, request: Request, db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    cb = get_cb(db, key.business_id, cb_id)
    cb.deleted_at = now()
    timeline_event(db, key.business_id, cb.id, None, "contact_deleted",
                   "Contact deleted via API")
    queue_webhook_event(db, key.business_id, "contact.deleted",
                        {"contact_business_id": cb.id, "external_id": cb.external_id},
                        event_id=f"contact.deleted:{cb.id}:{cb.deleted_at.isoformat()}")
    audit_api(db, key, "api.contact.delete", "contact", cb.id)
    db.commit()
    return {"ok": True, "id": cb.id, "deleted_at": cb.deleted_at.isoformat()}


@router.post("/api/public/v1/contacts/{cb_id}/tags", tags=["public-api"])
def public_attach_tag(cb_id: str, body: TagAttachIn, request: Request,
                      db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    cb = get_cb(db, key.business_id, cb_id)
    if body.tag_id:
        tag = db.query(Tag).filter_by(id=body.tag_id, business_id=key.business_id).first()
        if not tag:
            raise HTTPException(422, "Tag not found in this business")
    elif body.name:
        tag = db.query(Tag).filter_by(business_id=key.business_id, name=body.name).first()
        if not tag:
            tag = Tag(business_id=key.business_id, name=body.name)
            db.add(tag); db.flush()
    else:
        raise HTTPException(422, "Provide tag_id or name")
    if not db.query(ContactTag).filter_by(contact_business_id=cb.id, tag_id=tag.id).first():
        db.add(ContactTag(business_id=key.business_id, contact_business_id=cb.id, tag_id=tag.id))
        db.flush()
        emit_event(db, key.business_id, "tag_added",
                   {"contact_business_id": cb.id, "tag_id": tag.id, "tag_name": tag.name},
                   event_key=f"tag_added:{cb.id}:{tag.id}:{now().isoformat()}")
    audit_api(db, key, "api.contact.tag_attach", "contact", cb.id, {"tag_id": tag.id})
    db.commit(); db.refresh(cb)
    return serialize_cb(db, cb)


@router.delete("/api/public/v1/contacts/{cb_id}/tags/{tag_id}", tags=["public-api"])
def public_detach_tag(cb_id: str, tag_id: str, request: Request,
                      db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    cb = get_cb(db, key.business_id, cb_id)
    db.query(ContactTag).filter_by(contact_business_id=cb.id, tag_id=tag_id).delete()
    audit_api(db, key, "api.contact.tag_detach", "contact", cb.id, {"tag_id": tag_id})
    db.commit(); db.refresh(cb)
    return serialize_cb(db, cb)


@router.post("/api/public/v1/contacts/{cb_id}/lists", tags=["public-api"])
def public_attach_list(cb_id: str, body: ListAttachIn, request: Request,
                       db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    cb = get_cb(db, key.business_id, cb_id)
    if body.list_id:
        lst = db.query(ContactList).filter_by(id=body.list_id, business_id=key.business_id).first()
        if not lst:
            raise HTTPException(422, "List not found in this business")
    elif body.name:
        lst = db.query(ContactList).filter_by(business_id=key.business_id, name=body.name).first()
        if not lst:
            lst = ContactList(business_id=key.business_id, name=body.name)
            db.add(lst); db.flush()
    else:
        raise HTTPException(422, "Provide list_id or name")
    if not db.query(ContactListMember).filter_by(contact_business_id=cb.id, list_id=lst.id).first():
        db.add(ContactListMember(business_id=key.business_id, contact_business_id=cb.id, list_id=lst.id))
        db.flush()
        emit_event(db, key.business_id, "list_added",
                   {"contact_business_id": cb.id, "list_id": lst.id},
                   event_key=f"list_added:{cb.id}:{lst.id}:{now().isoformat()}")
    audit_api(db, key, "api.contact.list_attach", "contact", cb.id, {"list_id": lst.id})
    db.commit(); db.refresh(cb)
    return serialize_cb(db, cb)


@router.delete("/api/public/v1/contacts/{cb_id}/lists/{list_id}", tags=["public-api"])
def public_detach_list(cb_id: str, list_id: str, request: Request,
                       db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "contacts:write")
    cb = get_cb(db, key.business_id, cb_id)
    db.query(ContactListMember).filter_by(contact_business_id=cb.id, list_id=list_id).delete()
    audit_api(db, key, "api.contact.list_detach", "contact", cb.id, {"list_id": list_id})
    db.commit(); db.refresh(cb)
    return serialize_cb(db, cb)


def _company_out(db, comp):
    return {**serialize_company(db, comp),
            "updated_at": aware(comp.updated_at).isoformat(),
            "deleted_at": aware(comp.deleted_at).isoformat() if comp.deleted_at else None}


def _get_company(db, business_id, company_id):
    comp = db.query(Company).filter_by(id=company_id, business_id=business_id) \
        .filter(Company.deleted_at.is_(None)).first()
    if not comp:
        raise HTTPException(404, "Company not found")
    return comp


def _find_company(db, business_id, data):
    if data.get("external_id"):
        q = db.query(Company).filter_by(business_id=business_id,
                                        external_id=data["external_id"])
        if data.get("external_source"):
            q = q.filter_by(external_source=data["external_source"])
        comp = q.first()
        if comp:
            return comp
    if data.get("domain"):
        return db.query(Company).filter_by(
            business_id=business_id, domain=data["domain"].lower()).first()
    return None


def _apply_company(db, comp, data):
    check_owner(db, comp.business_id, data.get("owner_user_id"))
    for k, v in data.items():
        if k in ("client_updated_at",) or v is None:
            continue
        setattr(comp, k, v.lower() if k == "domain" and isinstance(v, str) else v)
    comp.deleted_at = None
    db.flush()
    return comp


@router.get("/api/public/v1/companies", tags=["public-api"])
def public_list_companies(request: Request, limit: int = Query(default=50, ge=1, le=200),
                          cursor: str | None = None, updated_since: datetime | None = None,
                          search: str | None = None, external_id: str | None = None,
                          db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "companies:read")
    q = db.query(Company).filter_by(business_id=key.business_id) \
        .filter(Company.deleted_at.is_(None))
    if updated_since:
        q = q.filter(Company.updated_at >= aware(updated_since))
    if external_id:
        q = q.filter(Company.external_id == external_id)
    if search:
        q = q.filter(or_(Company.name.ilike(f"%{search}%"),
                         Company.domain.ilike(f"%{search}%")))
    q = _apply_cursor(q, Company, cursor)
    rows = q.order_by(Company.updated_at.asc(), Company.id.asc()).limit(limit + 1).all()
    db.commit()
    return _paginate(rows, limit, lambda c: _company_out(db, c))


@router.get("/api/public/v1/companies/{company_id}", tags=["public-api"])
def public_get_company(company_id: str, request: Request, db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "companies:read")
    comp = _get_company(db, key.business_id, company_id)
    db.commit()
    return _company_out(db, comp)


@router.post("/api/public/v1/companies", status_code=201, tags=["public-api"])
def public_create_company(body: CompanyApiIn, request: Request,
                          db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "companies:write")
    data = body.model_dump()
    if _find_company(db, key.business_id, data):
        raise HTTPException(409, "Company already exists; use /companies/upsert")
    check_owner(db, key.business_id, data.get("owner_user_id"))
    comp = Company(business_id=key.business_id,
                   **{k: (v.lower() if k == "domain" and v else v)
                      for k, v in data.items() if k != "client_updated_at"})
    db.add(comp); db.flush()
    audit_api(db, key, "api.company.create", "company", comp.id)
    db.commit(); db.refresh(comp)
    return JSONResponse(_company_out(db, comp), status_code=201)


@router.post("/api/public/v1/companies/upsert", tags=["public-api"])
def public_upsert_company(body: CompanyApiIn, request: Request,
                          conflict_policy: str = Query(default="last_write",
                                                       pattern=r"^(last_write|skip_older)$"),
                          db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "companies:write")
    data = body.model_dump()
    replay, token = _idem_lookup(db, key, request, {**data, "_policy": conflict_policy})
    if replay:
        db.commit(); return replay
    comp = _find_company(db, key.business_id, data)
    if comp:
        client_updated = aware(data.get("client_updated_at"))
        if (conflict_policy == "skip_older" and client_updated
                and aware(comp.updated_at) > client_updated):
            action = "skipped"
        else:
            _apply_company(db, comp, data)
            action = "updated"
    else:
        check_owner(db, key.business_id, data.get("owner_user_id"))
        comp = Company(business_id=key.business_id,
                       **{k: (v.lower() if k == "domain" and v else v)
                          for k, v in data.items() if k != "client_updated_at"})
        db.add(comp); db.flush()
        action = "created"
    audit_api(db, key, f"api.company.{action}", "company", comp.id)
    out = {**_company_out(db, comp), "_action": action}
    _idem_store(db, key, request, token, 200, out)
    db.commit()
    return out


@router.patch("/api/public/v1/companies/{company_id}", tags=["public-api"])
def public_patch_company(company_id: str, body: CompanyApiPatch, request: Request,
                         db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "companies:write")
    comp = _get_company(db, key.business_id, company_id)
    _apply_company(db, comp, body.model_dump(exclude_unset=True))
    audit_api(db, key, "api.company.update", "company", comp.id)
    db.commit(); db.refresh(comp)
    return _company_out(db, comp)


@router.delete("/api/public/v1/companies/{company_id}", tags=["public-api"])
def public_delete_company(company_id: str, request: Request, db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "companies:write")
    comp = _get_company(db, key.business_id, company_id)
    comp.deleted_at = now()
    audit_api(db, key, "api.company.delete", "company", comp.id)
    db.commit()
    return {"ok": True, "id": comp.id, "deleted_at": comp.deleted_at.isoformat()}


def _resolve_contact_ref(db, business_id, cb_id=None, external_id=None,
                         external_source=None, email=None):
    if cb_id:
        return get_cb(db, business_id, cb_id)
    data = {"external_id": external_id, "external_source": external_source,
            "email": email}
    if external_id or email:
        cb = find_contact_cb(db, business_id, data)
        if not cb or cb.deleted_at:
            raise HTTPException(422, "Contact not found in this business")
        return cb
    return None


@router.get("/api/public/v1/deals", tags=["public-api"])
def public_list_deals(request: Request, limit: int = Query(default=50, ge=1, le=200),
                      cursor: str | None = None, updated_since: datetime | None = None,
                      status: str | None = None, pipeline_id: str | None = None,
                      stage_id: str | None = None, search: str | None = None,
                      db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "deals:read")
    q = db.query(Deal).filter_by(business_id=key.business_id) \
        .filter(Deal.deleted_at.is_(None))
    if updated_since:
        q = q.filter(Deal.updated_at >= aware(updated_since))
    if status:
        q = q.filter(Deal.status == status)
    if pipeline_id:
        q = q.filter(Deal.pipeline_id == pipeline_id)
    if stage_id:
        q = q.filter(Deal.stage_id == stage_id)
    if search:
        q = q.filter(or_(Deal.title.ilike(f"%{search}%"),
                             Deal.description.ilike(f"%{search}%")))
    q = _apply_cursor(q, Deal, cursor)
    rows = q.order_by(Deal.updated_at.asc(), Deal.id.asc()).limit(limit + 1).all()
    db.commit()
    batch = lambda page: serialize_deals(db, page); batch.batch = True
    return _paginate(rows, limit, batch)


@router.get("/api/public/v1/deals/{deal_id}", tags=["public-api"])
def public_get_deal(deal_id: str, request: Request, db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "deals:read")
    deal = get_deal(db, key.business_id, deal_id)
    db.commit()
    return serialize_deal(db, deal, detail=True)


@router.post("/api/public/v1/deals", status_code=201, tags=["public-api"])
def public_create_deal(body: DealApiIn, request: Request, db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "deals:write")
    business_id = key.business_id
    payload = body.model_dump()
    replay, token = _idem_lookup(db, key, request, payload)
    if replay:
        db.commit(); return replay
    if body.pipeline_id:
        pipeline = get_pipeline(db, business_id, body.pipeline_id)
    elif body.pipeline_name:
        pipeline = db.query(Pipeline).filter_by(
            business_id=business_id, name=body.pipeline_name) \
            .filter(Pipeline.deleted_at.is_(None)).first()
        if not pipeline:
            raise HTTPException(422, "Pipeline not found in this business")
    else:
        pipeline = db.query(Pipeline).filter_by(
            business_id=business_id, is_default=True) \
            .filter(Pipeline.deleted_at.is_(None)).first() or \
            db.query(Pipeline).filter_by(business_id=business_id) \
            .filter(Pipeline.deleted_at.is_(None)) \
            .order_by(Pipeline.sort_order).first()
        if not pipeline:
            raise HTTPException(422, "No pipeline exists in this business")
    if not pipeline.stages:
        raise HTTPException(422, "Pipeline has no stages")
    if body.stage_id:
        stage = get_stage(db, business_id, pipeline.id, body.stage_id)
    elif body.stage_name:
        stage = next((s for s in pipeline.stages if s.name == body.stage_name), None)
        if not stage:
            raise HTTPException(422, "Stage not found in this pipeline")
    else:
        stage = pipeline.stages[0]
    if stage.is_lost:
        raise HTTPException(422, "Create the deal in an open stage, then move it to Lost with an exit reason")
    cb = _resolve_contact_ref(db, business_id, body.contact_business_id,
                              body.contact_external_id,
                              body.contact_external_source, body.contact_email)
    check_company(db, business_id, body.company_id)
    check_owner(db, business_id, body.owner_user_id)
    deal = Deal(business_id=business_id, pipeline_id=pipeline.id, stage_id=stage.id,
                contact_business_id=cb.id if cb else None,
                company_id=body.company_id or (cb.company_id if cb else None),
                owner_user_id=body.owner_user_id, title=body.title,
                description=(body.description.strip() or None) if body.description else None,
                currency=body.currency,
                probability=body.probability if body.probability is not None else stage.probability,
                expected_close_date=aware(body.expected_close_date),
                source=body.source or "api", next_action=body.next_action,
                next_action_date=aware(body.next_action_date),
                stage_entered_at=now())
    deal.line_items = build_line_items(db, business_id, body.currency, body.line_items)
    db.add(deal); db.flush()
    if body.tag_ids:
        set_deal_tags(db, business_id, deal, body.tag_ids)
    record_history(db, deal, None, stage, None, note="Deal created via API")
    if cb:
        timeline_event(db, business_id, cb.id, None, "deal_created",
                       f"Deal created via API: {deal.title} ({stage.name})",
                       company_id=deal.company_id)
    emit_event(db, business_id, "deal_created",
               {"contact_business_id": deal.contact_business_id, "deal_id": deal.id,
                "pipeline_id": pipeline.id, "stage_id": stage.id,
                "stage_name": stage.name},
               event_key=f"deal_created:{deal.id}")
    if stage.is_won:
        apply_won(db, deal, None)
    audit_api(db, key, "api.deal.create", "deal", deal.id)
    out = serialize_deal(db, deal, detail=True)
    _idem_store(db, key, request, token, 201, out)
    db.commit()
    return JSONResponse(out, status_code=201)


@router.post("/api/public/v1/deals/{deal_id}/move", tags=["public-api"])
def public_move_deal(deal_id: str, body: DealMoveApiIn, request: Request,
                     db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "deals:write")
    business_id = key.business_id
    deal = get_deal(db, business_id, deal_id)
    if body.stage_id:
        target = get_stage(db, business_id, deal.pipeline_id, body.stage_id)
    elif body.stage_name:
        target = db.query(PipelineStage).filter_by(
            business_id=business_id, pipeline_id=deal.pipeline_id,
            name=body.stage_name).first()
        if not target:
            raise HTTPException(422, "Stage not found in this pipeline")
    else:
        raise HTTPException(422, "Provide stage_id or stage_name")
    current = db.get(PipelineStage, deal.stage_id)
    if target.id == deal.stage_id:
        db.commit()
        return serialize_deal(db, deal, detail=True)
    if target.is_lost and not body.exit:
        raise HTTPException(422, "Moving to a lost stage requires an exit reason")
    record_history(db, deal, current, target, None, note="Moved via API")
    deal.stage_id = target.id
    deal.stage_entered_at = now()
    deal.probability = target.probability
    if deal.contact_business_id:
        timeline_event(db, business_id, deal.contact_business_id, None,
                       "deal_stage_changed",
                       f"Deal moved via API: {deal.title} → {target.name}",
                       company_id=deal.company_id)
    emit_event(db, business_id, "deal_stage_changed",
               {"contact_business_id": deal.contact_business_id, "deal_id": deal.id,
                "pipeline_id": deal.pipeline_id, "stage_id": target.id,
                "stage_name": target.name,
                "from_stage_id": current.id if current else None,
                "to_stage_id": target.id},
               event_key=f"deal_stage:{deal.id}:{current.id if current else '-'}->{target.id}:{now().isoformat()}")
    if target.is_won:
        apply_won(db, deal, None, body.won_reason)
    elif target.is_lost:
        exit_payload = body.exit or ExitIn()
        exit_payload.exit_type = "lost"
        apply_exit(db, deal, exit_payload, None, from_stage=current)
    elif deal.status in ("won", "lost", "disqualified", "archived"):
        if deal.status == "won":
            reverse_deal_payment(db, deal, None,
                                 reason="Deal moved out of Won")
        deal.status = "open"; deal.won_at = None
    audit_api(db, key, "api.deal.move", "deal", deal.id,
              {"to_stage": target.name})
    db.commit(); db.refresh(deal)
    return serialize_deal(db, deal, detail=True)


@router.post("/api/public/v1/events/track", status_code=201, tags=["public-api"])
def public_track_event(body: EventTrackIn, request: Request,
                       db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "events:write")
    business_id = key.business_id
    payload = body.model_dump()
    replay, token = _idem_lookup(db, key, request, payload)
    if replay:
        db.commit(); return replay
    cb = _resolve_contact_ref(db, business_id, body.contact_business_id,
                              body.contact_external_id,
                              body.contact_external_source, body.contact_email)
    deal = get_deal(db, business_id, body.deal_id) if body.deal_id else None
    if cb:
        timeline_event(db, business_id, cb.id, None, f"custom:{body.event_name}"[:60],
                       f"Event: {body.event_name}",
                       {"properties": body.properties,
                        "occurred_at": aware(body.occurred_at).isoformat() if body.occurred_at else None},
                       company_id=cb.company_id)
    runs = emit_event(db, business_id, "custom_event",
                      {"contact_business_id": cb.id if cb else None,
                       "deal_id": deal.id if deal else None,
                       "event_name": body.event_name,
                       "properties": body.properties},
                      event_key=f"custom_event:{body.event_name}:{cb.id if cb else '-'}:{now().isoformat()}")
    audit_api(db, key, "api.event.track", "event", None,
              {"event_name": body.event_name,
               "contact_business_id": cb.id if cb else None})
    out = {"ok": True, "event_name": body.event_name,
           "contact_business_id": cb.id if cb else None,
           "deal_id": deal.id if deal else None,
           "automation_runs": len(runs)}
    _idem_store(db, key, request, token, 201, out)
    db.commit()
    return JSONResponse(out, status_code=201)


@router.get("/api/public/v1/subscriptions", tags=["public-api"])
def public_list_subscriptions(request: Request,
                              limit: int = Query(default=50, ge=1, le=200),
                              cursor: str | None = None,
                              updated_since: datetime | None = None,
                              status: str | None = None,
                              contact_external_id: str | None = None,
                              contact_email: str | None = None,
                              db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "finance:read")
    q = db.query(Subscription).filter_by(business_id=key.business_id) \
        .filter(Subscription.deleted_at.is_(None))
    if updated_since:
        q = q.filter(Subscription.updated_at >= aware(updated_since))
    if status:
        q = q.filter(Subscription.status == status)
    if contact_external_id or contact_email:
        cb = _resolve_contact_ref(db, key.business_id, None,
                                  contact_external_id, None, contact_email)
        q = q.filter(Subscription.contact_business_id == (cb.id if cb else "-"))
    q = _apply_cursor(q, Subscription, cursor)
    rows = q.order_by(Subscription.updated_at.asc(), Subscription.id.asc()) \
        .limit(limit + 1).all()
    db.commit()
    return _paginate(rows, limit, lambda s: {
        **serialize_subscription(db, s),
        "updated_at": aware(s.updated_at).isoformat()})


@router.get("/api/public/v1/subscriptions/{subscription_id}", tags=["public-api"])
def public_get_subscription(subscription_id: str, request: Request,
                            db: Session = Depends(get_db)):
    key = authenticate_api_key(db, request, "finance:read")
    sub = db.query(Subscription).filter_by(
        id=subscription_id, business_id=key.business_id) \
        .filter(Subscription.deleted_at.is_(None)).first()
    if not sub:
        raise HTTPException(404, "Subscription not found")
    db.commit()
    return {**serialize_subscription(db, sub, detail=True),
            "updated_at": aware(sub.updated_at).isoformat()}


@router.get("/api/public/v1/sync/tombstones", tags=["public-api"])
def public_tombstones(request: Request, since: datetime | None = None,
                      limit: int = Query(default=200, ge=1, le=500),
                      db: Session = Depends(get_db)):
    """Deleted records for incremental sync clients to remove locally."""
    key = authenticate_api_key(db, request, "contacts:read")
    since = aware(since) if since else datetime(1970, 1, 1, tzinfo=timezone.utc)
    contacts = (db.query(ContactBusiness)
                .filter_by(business_id=key.business_id)
                .filter(ContactBusiness.deleted_at.isnot(None),
                        ContactBusiness.deleted_at >= since)
                .order_by(ContactBusiness.deleted_at.asc()).limit(limit).all())
    companies = (db.query(Company).filter_by(business_id=key.business_id)
                 .filter(Company.deleted_at.isnot(None), Company.deleted_at >= since)
                 .order_by(Company.deleted_at.asc()).limit(limit).all())
    deals = (db.query(Deal).filter_by(business_id=key.business_id)
             .filter(Deal.deleted_at.isnot(None), Deal.deleted_at >= since)
             .order_by(Deal.deleted_at.asc()).limit(limit).all())
    db.commit()
    return {
        "since": since.isoformat(),
        "contacts": [{"id": c.id, "external_id": c.external_id,
                      "external_source": c.external_source,
                      "deleted_at": aware(c.deleted_at).isoformat()} for c in contacts],
        "companies": [{"id": c.id, "external_id": c.external_id,
                       "external_source": c.external_source,
                       "deleted_at": aware(c.deleted_at).isoformat()} for c in companies],
        "deals": [{"id": d.id,
                   "deleted_at": aware(d.deleted_at).isoformat()} for d in deals],
    }
