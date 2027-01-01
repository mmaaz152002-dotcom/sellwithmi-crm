import csv, io, json, os, re, time, uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any
from fastapi import (APIRouter, BackgroundTasks, Depends, File, Form, HTTPException,
                     Query, Request, UploadFile)
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import and_, exists, false, func, or_, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload
from ..audit import audit
from ..contact_import import (CB_FIELDS, EMAIL_STATUSES, LIFECYCLES, MAX_IMPORT_BYTES,
                              PERSON_FIELDS, fluentcrm_mapping, import_dir,
                              process_import_job_by_id, serialize_import_job)
from ..db import SessionLocal, get_db
from ..deps import current_user, get_membership, require_permission
from ..models import (Automation, AutomationEnrollment, Business, Company, Contact,
                      ContactBusiness, ContactList, ContactListMember, ContactTag,
                      CustomField, CustomFieldValue, Deal, DealStageHistory, EmailJob,
                      EmailSequence, FormSubmission, ImportJob, LeadForm, Membership,
                      Note, Pipeline, PipelineStage, Segment, SequenceEnrollment,
                      Suppression, Tag, TimelineEvent, User)
from ..pagination import envelope, page_params, paginate_query
from ..permissions import has_permission
from ..automation_service import automation_triggers, emit_event
from ..automation_service import enroll as automation_enroll
from ..email_service import BAD_EMAIL_STATUSES, stop_enrollments, suppress
from ..api_service import queue_webhook_event

router = APIRouter(tags=["contacts"])
FIELD_TYPES = {"text","number","date","dropdown","multi_select","checkbox","url","currency"}

def now(): return datetime.now(timezone.utc)
def event(db, business_id, cb_id, actor_id, event_type, title, details=None, company_id=None):
    db.add(TimelineEvent(business_id=business_id, contact_business_id=cb_id, company_id=company_id,
                         actor_user_id=actor_id, event_type=event_type, title=title,
                         details=json.dumps(details) if details is not None else None))

class ContactIn(BaseModel):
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
    tag_ids: list[str] = []
    list_ids: list[str] = []
    custom_fields: dict[str, Any] = {}

class ContactPatch(BaseModel):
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
    tag_ids: list[str] | None = None
    list_ids: list[str] | None = None
    custom_fields: dict[str, Any] | None = None

class CompanyIn(BaseModel):
    name: str = Field(min_length=1, max_length=240)
    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, v):
        return v.strip() if isinstance(v, str) else v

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

class TagIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, v):
        return v.strip() if isinstance(v, str) else v

    color: str = Field(default="#00B14F", pattern=r"^#[0-9A-Fa-f]{6}$")
class ListIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, v):
        return v.strip() if isinstance(v, str) else v

    description: str | None = Field(default=None, max_length=500)
class CustomFieldIn(BaseModel):
    key: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_]*$")
    label: str = Field(min_length=1, max_length=160)
    field_type: str
    options: list[str] = []
    required: bool = False
    sort_order: int = 0
class SegmentIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    rules: dict[str, Any] = {"match": "all", "conditions": []}
class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)
    pinned: bool = False
class ContactFilterIn(BaseModel):
    """Filter payload captured with a select-all-matching selection, so
    the bulk action applies to exactly what the user saw filtered."""
    search: str | None = Field(default=None, max_length=200)
    tag_id: str | None = None
    list_id: str | None = None
    lifecycle: str | None = None
    segment_id: str | None = None
    business_ids: list[str] | None = Field(default=None, max_length=100)

class BulkParams(BaseModel):
    """Action parameters for bulk contacts ({filter, action, params})."""
    tag_id: str | None = None
    tag_name: str | None = Field(default=None, max_length=120)
    list_id: str | None = None
    list_name: str | None = Field(default=None, max_length=160)
    owner_user_id: str | None = None
    clear_owner: bool = False
    lifecycle_stage: str | None = None
    email_status: str | None = None
    consent_status: str | None = None
    consent_source: str | None = Field(default=None, max_length=160)
    pipeline_id: str | None = None
    stage_id: str | None = None
    skip_existing_open: bool = True
    deal_title: str | None = Field(default=None, max_length=300)
    automation_id: str | None = None
    sequence_id: str | None = None
    confirm_count: int | None = Field(default=None, ge=0)

class BulkSelectionIn(BaseModel):
    id: str
    business_id: str

class BulkGroupIn(BaseModel):
    business_id: str
    ids: list[str] = Field(default_factory=list, max_length=5000)

class BulkIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=5000)
    # All-businesses selection: per-contact business, or pre-grouped.
    selections: list[BulkSelectionIn] = Field(default_factory=list, max_length=5000)
    groups: list[BulkGroupIn] = Field(default_factory=list, max_length=100)
    # select_all_matching: act on every contact matching `filter`
    # (server-resolved, chunked) instead of the explicit page ids.
    select_all_matching: bool = False
    filter: ContactFilterIn | None = None
    action: str  # see BULK_ACTIONS (+ "export" on the export endpoints)
    params: BulkParams | None = None
    # Per-business overrides (owner/pipeline/automation/sequence targets
    # are business-specific in an all-businesses selection).
    params_by_business: dict[str, BulkParams] | None = None
    # Legacy flat fields, still accepted (params wins over these).
    tag_id: str | None = None
    list_id: str | None = None
    owner_user_id: str | None = None
    confirm_count: int | None = Field(default=None, ge=0)
class MergeIn(BaseModel):
    source_id: str
    target_id: str
class FormIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    slug: str | None = Field(default=None, max_length=120, pattern=r"^[a-z0-9-]+$")
    fields: list[str] = ["first_name","last_name","email","phone"]
    tag_ids: list[str] = []
    list_ids: list[str] = []
    double_opt_in: bool = False
    is_active: bool = True

def validate_cb_values(data: dict):
    if data.get("lifecycle_stage") and data["lifecycle_stage"] not in LIFECYCLES:
        raise HTTPException(422, "Invalid lifecycle_stage")
    if data.get("email_status") and data["email_status"] not in EMAIL_STATUSES:
        raise HTTPException(422, "Invalid email_status")

def check_owner(db, business_id, owner_id):
    if owner_id and not db.query(Membership).filter_by(business_id=business_id, user_id=owner_id).first():
        raise HTTPException(422, "Owner is not a member of this business")

def check_company(db, business_id, company_id):
    if company_id:
        c = db.query(Company).filter_by(id=company_id, business_id=business_id).filter(Company.deleted_at.is_(None)).first()
        if not c: raise HTTPException(422, "Company not found in this business")
        return c
    return None

def get_cb(db, business_id, cb_id, include_deleted=False):
    q = db.query(ContactBusiness).filter_by(id=cb_id, business_id=business_id)
    if not include_deleted: q = q.filter(ContactBusiness.deleted_at.is_(None))
    cb = q.first()
    if not cb: raise HTTPException(404, "Contact not found")
    return cb

def tags_of(db, cb_id):
    return db.query(Tag).join(ContactTag, ContactTag.tag_id == Tag.id).filter(ContactTag.contact_business_id == cb_id).all()
def lists_of(db, cb_id):
    return db.query(ContactList).join(ContactListMember, ContactListMember.list_id == ContactList.id).filter(ContactListMember.contact_business_id == cb_id).all()
def custom_of(db, cb):
    fields = db.query(CustomField).filter_by(business_id=cb.business_id).order_by(CustomField.sort_order).all()
    vals = {v.custom_field_id: json.loads(v.value) if v.value is not None else None
            for v in db.query(CustomFieldValue).filter_by(contact_business_id=cb.id).all()}
    return {f.key: vals.get(f.id) for f in fields}

def _cb_context(db, cbs):
    """Batch-preload everything serialize_cb needs for a page of contacts
    (business names, tags, lists, custom fields+values) in a constant
    number of queries — no per-row N+1 at 20k contacts."""
    ids = [cb.id for cb in cbs] or ["-"]
    bids = list({cb.business_id for cb in cbs}) or ["-"]
    biz_names = {b.id: b.name for b in db.query(Business).filter(Business.id.in_(bids)).all()}
    tags: dict[str, list] = defaultdict(list)
    for cb_id, t in (db.query(ContactTag.contact_business_id, Tag)
                     .join(Tag, Tag.id == ContactTag.tag_id)
                     .filter(ContactTag.contact_business_id.in_(ids)).all()):
        tags[cb_id].append({"id": t.id, "name": t.name, "color": t.color})
    lists: dict[str, list] = defaultdict(list)
    for cb_id, l in (db.query(ContactListMember.contact_business_id, ContactList)
                     .join(ContactList, ContactList.id == ContactListMember.list_id)
                     .filter(ContactListMember.contact_business_id.in_(ids)).all()):
        lists[cb_id].append({"id": l.id, "name": l.name})
    fields_by_business: dict[str, list] = defaultdict(list)
    for f in (db.query(CustomField).filter(CustomField.business_id.in_(bids))
              .order_by(CustomField.sort_order).all()):
        fields_by_business[f.business_id].append(f)
    values: dict[str, dict] = defaultdict(dict)
    if any(fields_by_business.values()):
        for v in db.query(CustomFieldValue).filter(
                CustomFieldValue.contact_business_id.in_(ids)).all():
            values[v.contact_business_id][v.custom_field_id] = (
                json.loads(v.value) if v.value is not None else None)
    return {"biz_names": biz_names, "tags": tags, "lists": lists,
            "fields": fields_by_business, "values": values}

def serialize_cb(db, cb, ctx=None):
    if ctx is None:
        ctx = _cb_context(db, [cb])
    c, comp = cb.contact, cb.company
    vals = ctx["values"].get(cb.id, {})
    return {
        "id": cb.id, "contact_id": c.id, "business_id": cb.business_id,
        "business_name": ctx["biz_names"].get(cb.business_id),
        "first_name": c.first_name, "last_name": c.last_name,
        "name": f"{c.first_name} {c.last_name}".strip() or c.email or "(no name)",
        "email": c.email, "phone": c.phone, "whatsapp": c.whatsapp, "job_title": c.job_title,
        "address": c.address, "city": c.city, "country": c.country, "language": c.language,
        "timezone": c.timezone, "website": c.website, "linkedin": c.linkedin, "avatar_url": c.avatar_url,
        "company_id": cb.company_id, "company_name": comp.name if comp else None, "company_role": cb.company_role,
        "lifecycle_stage": cb.lifecycle_stage, "lead_score": cb.lead_score, "email_status": cb.email_status,
        "consent_status": cb.consent_status, "consent_source": cb.consent_source,
        "consent_at": cb.consent_at.isoformat() if cb.consent_at else None,
        "owner_user_id": cb.owner_user_id, "source": cb.source,
        "external_id": cb.external_id, "external_source": cb.external_source,
        "tags": ctx["tags"].get(cb.id, []),
        "lists": ctx["lists"].get(cb.id, []),
        "custom_fields": {f.key: vals.get(f.id) for f in ctx["fields"].get(cb.business_id, [])},
        "deleted_at": cb.deleted_at.isoformat() if cb.deleted_at else None,
        "created_at": cb.created_at.isoformat(), "updated_at": cb.updated_at.isoformat(),
    }

def serialize_cbs(db, cbs):
    ctx = _cb_context(db, cbs)
    return [serialize_cb(db, cb, ctx) for cb in cbs]

def serialize_company(db, comp, ctx=None):
    if ctx is None:
        ctx = _company_context(db, [comp])
    return {"id": comp.id, "business_id": comp.business_id,
            "business_name": ctx["biz_names"].get(comp.business_id),
            "name": comp.name, "domain": comp.domain, "industry": comp.industry, "size": comp.size,
            "country": comp.country, "city": comp.city, "address": comp.address, "website": comp.website,
            "vat_id": comp.vat_id, "billing_name": comp.billing_name, "billing_email": comp.billing_email,
            "billing_address": comp.billing_address, "owner_user_id": comp.owner_user_id,
            "external_id": comp.external_id, "external_source": comp.external_source,
            "contact_count": ctx["counts"].get(comp.id, 0),
            "created_at": comp.created_at.isoformat()}

def _company_context(db, companies):
    ids = [c.id for c in companies] or ["-"]
    bids = list({c.business_id for c in companies}) or ["-"]
    counts = dict(db.query(ContactBusiness.company_id, func.count(ContactBusiness.id))
                  .filter(ContactBusiness.company_id.in_(ids),
                          ContactBusiness.deleted_at.is_(None))
                  .group_by(ContactBusiness.company_id).all())
    biz_names = {b.id: b.name for b in db.query(Business).filter(Business.id.in_(bids)).all()}
    return {"counts": counts, "biz_names": biz_names}

def serialize_companies(db, companies):
    ctx = _company_context(db, companies)
    return [serialize_company(db, c, ctx) for c in companies]

def set_tags_lists(db, business_id, cb, tag_ids=None, list_ids=None):
    if tag_ids is not None:
        valid = {t.id for t in db.query(Tag).filter(Tag.business_id == business_id, Tag.id.in_(tag_ids or ["-"])).all()}
        if set(tag_ids) - valid: raise HTTPException(422, "Tag not found in this business")
        db.query(ContactTag).filter_by(contact_business_id=cb.id).delete()
        for tid in dict.fromkeys(tag_ids): db.add(ContactTag(business_id=business_id, contact_business_id=cb.id, tag_id=tid))
    if list_ids is not None:
        valid = {l.id for l in db.query(ContactList).filter(ContactList.business_id == business_id, ContactList.id.in_(list_ids or ["-"])).all()}
        if set(list_ids) - valid: raise HTTPException(422, "List not found in this business")
        db.query(ContactListMember).filter_by(contact_business_id=cb.id).delete()
        for lid in dict.fromkeys(list_ids): db.add(ContactListMember(business_id=business_id, contact_business_id=cb.id, list_id=lid))

def validate_custom_value(field, value):
    if value is None or value == "": return None
    t = field.field_type; options = json.loads(field.options or "[]")
    if t == "number" or t == "currency":
        try: return float(value)
        except (TypeError, ValueError): raise HTTPException(422, f"Custom field {field.key} must be a number")
    if t == "checkbox":
        if not isinstance(value, bool): raise HTTPException(422, f"Custom field {field.key} must be true/false")
        return value
    if t == "date":
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(value)): raise HTTPException(422, f"Custom field {field.key} must be YYYY-MM-DD")
        return str(value)
    if t == "url":
        if not re.match(r"^https?://", str(value)): raise HTTPException(422, f"Custom field {field.key} must be a URL")
        return str(value)
    if t == "dropdown":
        if options and value not in options: raise HTTPException(422, f"Custom field {field.key} must be one of {options}")
        return str(value)
    if t == "multi_select":
        if not isinstance(value, list) or (options and any(v not in options for v in value)):
            raise HTTPException(422, f"Custom field {field.key} must be a list of allowed options")
        return value
    return str(value)[:2000]

def set_custom(db, business_id, cb, values: dict):
    if not values: return
    fields = {f.key: f for f in db.query(CustomField).filter_by(business_id=business_id).all()}
    for key, raw in values.items():
        f = fields.get(key)
        if not f: raise HTTPException(422, f"Unknown custom field: {key}")
        value = validate_custom_value(f, raw)
        row = db.query(CustomFieldValue).filter_by(contact_business_id=cb.id, custom_field_id=f.id).first()
        if row: row.value = json.dumps(value)
        else: db.add(CustomFieldValue(business_id=business_id, contact_business_id=cb.id, custom_field_id=f.id, value=json.dumps(value)))

def find_or_create_person(db, data: dict):
    email = (data.get("email") or "").strip().lower() or None
    person = None
    if email: person = db.query(Contact).filter(func.lower(Contact.email) == email).first()
    if not person and data.get("phone"):
        person = db.query(Contact).filter_by(phone=data["phone"]).first()
    if person:
        if person.deleted_at: person.deleted_at = None
        return person, False
    person = Contact(**{k: data.get(k) for k in PERSON_FIELDS if k in data})
    person.email = email
    db.add(person); db.flush()
    return person, True

def create_cb(db, business_id, actor_id, data: dict, event_type="contact_created"):
    validate_cb_values(data); check_owner(db, business_id, data.get("owner_user_id"))
    check_company(db, business_id, data.get("company_id"))
    if data.get("external_id") and data.get("external_source"):
        existing = db.query(ContactBusiness).filter_by(business_id=business_id, external_source=data["external_source"], external_id=data["external_id"]).first()
        if existing and not existing.deleted_at: raise HTTPException(409, "Contact with this external_id already exists in this business")
    person, _ = find_or_create_person(db, data)
    existing = db.query(ContactBusiness).filter_by(business_id=business_id, contact_id=person.id).first()
    if existing and not existing.deleted_at:
        raise HTTPException(409, "This person is already a contact in this business")
    if existing:  # restore soft-deleted relationship
        existing.deleted_at = None; cb = existing
    else:
        cb = ContactBusiness(business_id=business_id, contact_id=person.id); db.add(cb); db.flush()
    for k in CB_FIELDS:
        if k in data and data[k] is not None: setattr(cb, k, data[k])
    if data.get("consent_status") == "granted": cb.consent_at = now()
    db.flush()
    set_tags_lists(db, business_id, cb, data.get("tag_ids") or [], data.get("list_ids") or [])
    set_custom(db, business_id, cb, data.get("custom_fields") or {})
    event(db, business_id, cb.id, actor_id, event_type, "Contact created", {"source": data.get("source")})
    return cb

# ---------- contacts ----------
def _like_pattern(search: str) -> str:
    escaped = search.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"

def contact_query(db, business_ids, search=None, tag_id=None, list_id=None,
                  lifecycle=None, segment_id=None):
    """Filtered ContactBusiness query (not executed): callers paginate,
    count, stream-export or resolve ids from it. Search uses
    lower(col) LIKE so the Postgres pg_trgm GIN indexes (0018) apply;
    SQLite falls back to a LIKE scan over the business slice."""
    q = (db.query(ContactBusiness).join(Contact, Contact.id == ContactBusiness.contact_id)
         .options(joinedload(ContactBusiness.contact), joinedload(ContactBusiness.company))
         .filter(ContactBusiness.business_id.in_(business_ids),
                 ContactBusiness.deleted_at.is_(None)))
    if search:
        like = _like_pattern(search)
        q = q.filter(or_(
            func.lower(Contact.first_name + " " + Contact.last_name).like(like, escape="\\"),
            func.lower(Contact.first_name).like(like, escape="\\"),
            func.lower(Contact.last_name).like(like, escape="\\"),
            func.lower(Contact.email).like(like, escape="\\"),
            Contact.phone.like(f"%{search}%")))
    if lifecycle: q = q.filter(ContactBusiness.lifecycle_stage == lifecycle)
    if tag_id:
        q = q.filter(exists().where(and_(
            ContactTag.contact_business_id == ContactBusiness.id,
            ContactTag.tag_id == tag_id)))
    if list_id:
        q = q.filter(exists().where(and_(
            ContactListMember.contact_business_id == ContactBusiness.id,
            ContactListMember.list_id == list_id)))
    if segment_id:
        seg = db.get(Segment, segment_id)
        if not seg or seg.business_id not in business_ids:
            raise HTTPException(404, "Segment not found")
        q = q.filter(ContactBusiness.business_id == seg.business_id,
                     segment_condition(json.loads(seg.rules)))
    return q.order_by(ContactBusiness.created_at.desc(), ContactBusiness.id)

def _authorized_business_ids(db, user, permission):
    return [m.business_id for m in db.query(Membership).filter_by(user_id=user.id).all()
            if has_permission(m.role, permission)]

@router.get("/api/v1/contacts")
def list_contacts_all(search: str | None = None, lifecycle: str | None = None,
                      page: int = Query(default=1, ge=1), page_size: int = Query(default=25),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    """All-businesses aggregate: only businesses where user has contacts.view."""
    page, page_size = page_params(page, page_size)
    bids = _authorized_business_ids(db, user, "contacts.view")
    rows, total = paginate_query(
        contact_query(db, bids or ["-"], search, lifecycle=lifecycle), page, page_size)
    return envelope(serialize_cbs(db, rows), total, page, page_size)

@router.get("/api/v1/businesses/{business_id}/contacts")
def list_contacts(business_id: str, search: str | None = None, tag_id: str | None = None,
                  list_id: str | None = None, lifecycle: str | None = None,
                  segment_id: str | None = None,
                  page: int = Query(default=1, ge=1), page_size: int = Query(default=25),
                  m: Membership = Depends(require_permission("contacts.view")),
                  db: Session = Depends(get_db)):
    page, page_size = page_params(page, page_size)
    rows, total = paginate_query(
        contact_query(db, [business_id], search, tag_id, list_id, lifecycle, segment_id),
        page, page_size)
    return envelope(serialize_cbs(db, rows), total, page, page_size)

@router.post("/api/v1/businesses/{business_id}/contacts", status_code=201)
def create_contact(business_id: str, body: ContactIn,
                   m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    cb = create_cb(db, business_id, m.user_id, body.model_dump())
    emit_event(db, business_id, "contact_created",
               {"contact_business_id": cb.id, "lifecycle_stage": cb.lifecycle_stage},
               event_key=f"contact_created:{cb.id}", actor_id=m.user_id)
    for tid in body.tag_ids or []:
        emit_event(db, business_id, "tag_added",
                   {"contact_business_id": cb.id, "tag_id": tid},
                   event_key=f"tag_added:{cb.id}:{tid}:create", actor_id=m.user_id)
    for lid in body.list_ids or []:
        emit_event(db, business_id, "list_added",
                   {"contact_business_id": cb.id, "list_id": lid},
                   event_key=f"list_added:{cb.id}:{lid}:create", actor_id=m.user_id)
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.create", entity_type="contact", entity_id=cb.id)
    db.commit(); db.refresh(cb)
    return serialize_cb(db, cb)

@router.get("/api/v1/businesses/{business_id}/contacts/{cb_id}")
def get_contact(business_id: str, cb_id: str,
                m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    return serialize_cb(db, get_cb(db, business_id, cb_id))

@router.patch("/api/v1/businesses/{business_id}/contacts/{cb_id}")
def patch_contact(business_id: str, cb_id: str, body: ContactPatch,
                  m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    cb = get_cb(db, business_id, cb_id); data = body.model_dump(exclude_unset=True)
    _old_lifecycle = cb.lifecycle_stage
    _old_tags = {t.id for t in tags_of(db, cb.id)}
    _old_lists = {l.id for l in lists_of(db, cb.id)}
    validate_cb_values(data); check_owner(db, business_id, data.get("owner_user_id")); check_company(db, business_id, data.get("company_id"))
    person = cb.contact
    if data.get("email"):
        clash = db.query(Contact).filter(func.lower(Contact.email) == data["email"].lower(), Contact.id != person.id).first()
        if clash: raise HTTPException(409, "Another person already uses this email")
        data["email"] = data["email"].lower()
    for k in PERSON_FIELDS:
        if k in data: setattr(person, k, data[k])
    for k in CB_FIELDS:
        if k in data: setattr(cb, k, data[k])
    if data.get("consent_status") == "granted": cb.consent_at = now()
    db.flush()
    if "tag_ids" in data or "list_ids" in data:
        set_tags_lists(db, business_id, cb, data.get("tag_ids"), data.get("list_ids"))
    if data.get("custom_fields"): set_custom(db, business_id, cb, data["custom_fields"])
    event(db, business_id, cb.id, m.user_id, "contact_updated", "Contact updated", {"fields": sorted(data.keys())})
    if cb.lifecycle_stage != _old_lifecycle:
        emit_event(db, business_id, "lifecycle_changed",
                   {"contact_business_id": cb.id, "lifecycle_stage": cb.lifecycle_stage},
                   event_key=f"lifecycle:{cb.id}:{_old_lifecycle}->{cb.lifecycle_stage}:{now().isoformat()}",
                   actor_id=m.user_id)
    for tid in {t.id for t in tags_of(db, cb.id)} - _old_tags:
        emit_event(db, business_id, "tag_added", {"contact_business_id": cb.id, "tag_id": tid},
                   event_key=f"tag_added:{cb.id}:{tid}:{now().isoformat()}", actor_id=m.user_id)
    for lid in {l.id for l in lists_of(db, cb.id)} - _old_lists:
        emit_event(db, business_id, "list_added", {"contact_business_id": cb.id, "list_id": lid},
                   event_key=f"list_added:{cb.id}:{lid}:{now().isoformat()}", actor_id=m.user_id)
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.update", entity_type="contact", entity_id=cb.id)
    queue_webhook_event(db, business_id, "contact.updated",
                        {"contact_business_id": cb.id, "email": cb.contact.email,
                         "external_id": cb.external_id, "fields": sorted(data.keys())},
                        event_id=f"contact.updated:{cb.id}:{now().isoformat()}")
    db.commit(); db.refresh(cb)
    return serialize_cb(db, cb)

@router.delete("/api/v1/businesses/{business_id}/contacts/{cb_id}")
def delete_contact(business_id: str, cb_id: str,
                   m: Membership = Depends(require_permission("contacts.delete")), db: Session = Depends(get_db)):
    cb = get_cb(db, business_id, cb_id); cb.deleted_at = now()
    event(db, business_id, cb.id, m.user_id, "contact_deleted", "Contact deleted (soft)")
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.delete", entity_type="contact", entity_id=cb.id)
    queue_webhook_event(db, business_id, "contact.deleted",
                        {"contact_business_id": cb.id, "external_id": cb.external_id},
                        event_id=f"contact.deleted:{cb.id}:{cb.deleted_at.isoformat()}")
    db.commit(); return {"ok": True}

@router.post("/api/v1/businesses/{business_id}/contacts/{cb_id}/restore")
def restore_contact(business_id: str, cb_id: str,
                    m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    cb = get_cb(db, business_id, cb_id, include_deleted=True); cb.deleted_at = None
    event(db, business_id, cb.id, m.user_id, "contact_restored", "Contact restored")
    db.commit(); return serialize_cb(db, cb)

# ---------- bulk operations ----------
# One core (_bulk_for_business) serves the per-business endpoint and the
# all-businesses endpoint, which groups a cross-business selection by
# business and applies the action per group with that business's
# membership/permissions. Every call returns a partial report:
# {requested, succeeded, skipped, failed, reasons{reason:count},
#  errors[{id,reason}] (capped), groups[per-business reports]}.
# `count` == succeeded (legacy field). Skipped = idempotent no-op or a
# guardrail (already tagged, suppressed, already enrolled, ...);
# failed = not found / no access / invalid target for that business.
BULK_ACTIONS = {
    "add_tag", "remove_tag", "add_list", "remove_list", "set_lifecycle",
    "set_email_status", "set_consent", "assign_owner", "add_to_pipeline",
    "enroll_automation", "enroll_sequence", "stop_sequence", "delete",
}
BULK_PERMISSIONS = {
    "add_tag": "contacts.edit", "remove_tag": "contacts.edit",
    "add_list": "contacts.edit", "remove_list": "contacts.edit",
    "set_lifecycle": "contacts.edit", "assign_owner": "contacts.edit",
    "set_email_status": "email.edit", "set_consent": "email.edit",
    "add_to_pipeline": "deals.edit", "enroll_automation": "automations.edit",
    "enroll_sequence": "email.send", "stop_sequence": "email.send",
    "delete": "contacts.delete",
}
# Bulk may only move email status to these; bounced/complained are system
# outcomes, and a bad status can never be bulk-resurrected to subscribed.
BULK_EMAIL_STATUSES = {"subscribed", "unsubscribed", "suppressed", "pending"}
BULK_CONSENT_STATUSES = {"granted", "withdrawn", "denied", "pending", "unknown"}
BULK_DELETE_CONFIRM_THRESHOLD = 50
_BULK_CHUNK = 500


class BulkError(Exception):
    def __init__(self, status, message, reason):
        super().__init__(message)
        self.status, self.message, self.reason = status, message, reason


def _bulk_params(body: BulkIn, business_id: str) -> dict:
    """Legacy flat fields < params < params_by_business[business_id]."""
    flat = {k: getattr(body, k) for k in
            ("tag_id", "list_id", "owner_user_id", "confirm_count")
            if k in body.model_fields_set}
    params = dict(flat)
    if body.params:
        params.update(body.params.model_dump(exclude_unset=True))
    override = (body.params_by_business or {}).get(business_id)
    if override:
        params.update(override.model_dump(exclude_unset=True))
    return params


def _new_report(db, business_id, requested):
    biz = db.get(Business, business_id)
    return {"business_id": business_id,
            "business_name": biz.name if biz else None,
            "requested": requested, "succeeded": 0, "skipped": 0,
            "failed": 0, "reasons": {}, "errors": [], "_succeeded_ids": []}


def _tally(report, status, reason=None, cb_id=None):
    report[status] += 1
    if status == "succeeded" and cb_id:
        report["_succeeded_ids"].append(cb_id)
    if reason:
        report["reasons"][reason] = report["reasons"].get(reason, 0) + 1
        if status == "failed" and len(report["errors"]) < 50:
            report["errors"].append({"id": cb_id, "reason": reason})


def _bulk_event_needed(db, business_id, event_type):
    """Automation events without flooding: only emit per-contact events
    when an active automation actually triggers on them (or a waiting
    enrollment could resume on tag_added). Checked once per bulk call,
    not once per contact; emit_event itself re-checks conditions."""
    for a in (db.query(Automation).filter_by(business_id=business_id,
                                             status="active")
              .filter(Automation.deleted_at.is_(None)).all()):
        if any(t["trigger_type"] == event_type
               for t in automation_triggers(a)):
            return True
    if event_type == "tag_added":
        return bool(db.query(AutomationEnrollment.id).filter_by(
            business_id=business_id, status="waiting").first())
    return False


def _resolve_tag(db, business_id, params, create):
    if params.get("tag_id"):
        tag = db.query(Tag).filter_by(id=params["tag_id"],
                                      business_id=business_id).first()
        if not tag:
            raise BulkError(422, "Tag not found in this business",
                            "tag_not_found")
        return tag
    name = (params.get("tag_name") or "").strip()
    if not name:
        raise BulkError(422, "tag_id or tag_name is required",
                        "tag_required")
    tag = find_by_name_ci(db, Tag, business_id, name)
    if not tag and create:  # inline create from the bulk picker
        tag = Tag(business_id=business_id, name=name[:120])
        db.add(tag); db.flush()
    return tag  # None on remove = nothing to remove anywhere


def _resolve_list(db, business_id, params, create):
    if params.get("list_id"):
        lst = db.query(ContactList).filter_by(
            id=params["list_id"], business_id=business_id).first()
        if not lst:
            raise BulkError(422, "List not found in this business",
                            "list_not_found")
        return lst
    name = (params.get("list_name") or "").strip()
    if not name:
        raise BulkError(422, "list_id or list_name is required",
                        "list_required")
    lst = find_by_name_ci(db, ContactList, business_id, name)
    if not lst and create:
        lst = ContactList(business_id=business_id, name=name[:160])
        db.add(lst); db.flush()
    return lst


def _bulk_prepare(db, business_id, action, params):
    """Validate params + resolve target objects for one business.
    Raises BulkError (whole-group failure) on an invalid target."""
    ctx = {}
    if action in ("add_tag", "remove_tag"):
        ctx["tag"] = _resolve_tag(db, business_id, params,
                                  create=action == "add_tag")
    elif action in ("add_list", "remove_list"):
        ctx["list"] = _resolve_list(db, business_id, params,
                                    create=action == "add_list")
    elif action == "assign_owner":
        owner = None if params.get("clear_owner") else params.get("owner_user_id")
        if owner and not db.query(Membership).filter_by(
                business_id=business_id, user_id=owner).first():
            raise BulkError(422, "Owner is not a member of this business",
                            "owner_not_member")
        ctx["owner_user_id"] = owner
    elif action == "set_lifecycle":
        if params.get("lifecycle_stage") not in LIFECYCLES:
            raise BulkError(422, "Invalid lifecycle_stage", "invalid_lifecycle")
        ctx["lifecycle_stage"] = params["lifecycle_stage"]
    elif action == "set_email_status":
        if params.get("email_status") not in BULK_EMAIL_STATUSES:
            raise BulkError(
                422, "Bulk email_status must be one of "
                f"{sorted(BULK_EMAIL_STATUSES)}", "invalid_email_status")
        ctx["email_status"] = params["email_status"]
    elif action == "set_consent":
        if params.get("consent_status") not in BULK_CONSENT_STATUSES:
            raise BulkError(422, "Invalid consent_status", "invalid_consent")
        if params["consent_status"] == "granted" and not (
                params.get("consent_source") or "").strip():
            raise BulkError(422, "consent_source is required when granting "
                            "consent in bulk", "consent_source_required")
        ctx["consent_status"] = params["consent_status"]
        ctx["consent_source"] = (params.get("consent_source") or "").strip() or None
    elif action == "add_to_pipeline":
        pipe = db.query(Pipeline).filter_by(
            id=params.get("pipeline_id") or "-", business_id=business_id
        ).filter(Pipeline.deleted_at.is_(None)).first()
        if not pipe:
            raise BulkError(422, "Pipeline not found in this business",
                            "pipeline_not_found")
        stages = sorted(pipe.stages, key=lambda s: s.sort_order)
        if params.get("stage_id"):
            stage = next((s for s in stages if s.id == params["stage_id"]),
                         None)
            if not stage:
                raise BulkError(422, "Stage not found in this pipeline",
                                "stage_not_found")
        else:
            stage = next((s for s in stages if not s.is_won and not s.is_lost),
                         None)
        if not stage or stage.is_won or stage.is_lost:
            raise BulkError(422, "Add deals to an open pipeline stage",
                            "stage_not_open")
        ctx.update(pipeline=pipe, stage=stage,
                   skip_existing_open=params.get("skip_existing_open", True),
                   deal_title=(params.get("deal_title") or "").strip() or None)
    elif action == "enroll_automation":
        auto = db.query(Automation).filter_by(
            id=params.get("automation_id") or "-", business_id=business_id
        ).filter(Automation.deleted_at.is_(None)).first()
        if not auto:
            raise BulkError(422, "Automation not found in this business",
                            "automation_not_found")
        if auto.status == "paused":
            raise BulkError(422, "Automation is paused", "automation_paused")
        ctx["automation"] = auto
    elif action in ("enroll_sequence", "stop_sequence"):
        seq = None
        if params.get("sequence_id") or action == "enroll_sequence":
            seq = db.query(EmailSequence).filter_by(
                id=params.get("sequence_id") or "-", business_id=business_id
            ).filter(EmailSequence.deleted_at.is_(None)).first()
            if not seq:
                raise BulkError(422, "Sequence not found in this business",
                                "sequence_not_found")
        if action == "enroll_sequence":
            if seq.status != "active":
                raise BulkError(409, "Activate the sequence before enrolling",
                                "sequence_not_active")
            steps = sorted(seq.steps, key=lambda s: s.sort_order)
            if not steps:
                raise BulkError(422, "Sequence has no steps",
                                "sequence_no_steps")
            ctx["first_step"] = steps[0]
        ctx["sequence"] = seq
    return ctx


def _bulk_chunk(db, business_id, actor_id, action, ctx, chunk, report,
                emit_needed):
    cbs = {cb.id: cb for cb in db.query(ContactBusiness)
           .options(joinedload(ContactBusiness.contact))
           .filter(ContactBusiness.business_id == business_id,
                   ContactBusiness.id.in_(chunk),
                   ContactBusiness.deleted_at.is_(None)).all()}
    # Preload per-chunk membership/state sets (no per-contact queries).
    have_tag = have_list = open_deal_cbs = enrolled_auto = enrolled_seq = set()
    suppressions, active_seq_enrollments = {}, {}
    if action in ("add_tag", "remove_tag") and ctx.get("tag"):
        have_tag = {r[0] for r in db.query(ContactTag.contact_business_id)
                    .filter(ContactTag.tag_id == ctx["tag"].id,
                            ContactTag.contact_business_id.in_(chunk)).all()}
    if action in ("add_list", "remove_list") and ctx.get("list"):
        have_list = {r[0] for r in db.query(
            ContactListMember.contact_business_id).filter(
            ContactListMember.list_id == ctx["list"].id,
            ContactListMember.contact_business_id.in_(chunk)).all()}
    if action == "add_to_pipeline" and ctx["skip_existing_open"]:
        open_deal_cbs = {r[0] for r in db.query(Deal.contact_business_id)
                         .filter(Deal.business_id == business_id,
                                 Deal.pipeline_id == ctx["pipeline"].id,
                                 Deal.status == "open",
                                 Deal.deleted_at.is_(None),
                                 Deal.contact_business_id.in_(chunk)).all()}
    if action == "enroll_automation":
        enrolled_auto = {r[0] for r in db.query(
            AutomationEnrollment.contact_business_id).filter(
            AutomationEnrollment.automation_id == ctx["automation"].id,
            AutomationEnrollment.status.in_(("active", "waiting")),
            AutomationEnrollment.contact_business_id.in_(chunk)).all()}
    if action == "enroll_sequence":
        enrolled_seq = {r[0] for r in db.query(
            SequenceEnrollment.contact_business_id).filter(
            SequenceEnrollment.sequence_id == ctx["sequence"].id,
            SequenceEnrollment.contact_business_id.in_(chunk)).all()}
    if action == "stop_sequence":
        q = db.query(SequenceEnrollment).filter(
            SequenceEnrollment.business_id == business_id,
            SequenceEnrollment.status == "active",
            SequenceEnrollment.contact_business_id.in_(chunk))
        if ctx.get("sequence"):
            q = q.filter(SequenceEnrollment.sequence_id == ctx["sequence"].id)
        for enr in q.all():
            active_seq_enrollments.setdefault(
                enr.contact_business_id, []).append(enr)
    if action in ("set_email_status", "set_consent", "enroll_sequence"):
        emails = {(cb.contact.email or "").lower() for cb in cbs.values()}
        emails.discard("")
        if emails:
            suppressions = {s.email: s.reason for s in db.query(Suppression)
                            .filter(Suppression.business_id == business_id,
                                    Suppression.email.in_(emails)).all()}

    for cb_id in chunk:
        cb = cbs.get(cb_id)
        if cb is None:
            _tally(report, "failed", "not_found", cb_id)
            continue
        email = (cb.contact.email or "").lower() or None
        if action == "add_tag":
            tag = ctx["tag"]
            if cb_id in have_tag:
                _tally(report, "skipped", "already_tagged", cb_id); continue
            db.add(ContactTag(business_id=business_id,
                              contact_business_id=cb_id, tag_id=tag.id))
            event(db, business_id, cb_id, actor_id, "tag_added",
                  f"Tag added: {tag.name}")
            if emit_needed:
                emit_event(db, business_id, "tag_added",
                           {"contact_business_id": cb_id, "tag_id": tag.id,
                            "tag_name": tag.name, "bulk": True},
                           event_key=f"tag_added:{cb_id}:{tag.id}:{now().isoformat()}",
                           actor_id=actor_id)
        elif action == "remove_tag":
            tag = ctx.get("tag")
            if not tag or cb_id not in have_tag:
                _tally(report, "skipped", "tag_not_present", cb_id); continue
            db.query(ContactTag).filter(
                ContactTag.tag_id == tag.id,
                ContactTag.contact_business_id == cb_id).delete(
                synchronize_session=False)
            event(db, business_id, cb_id, actor_id, "tag_removed",
                  f"Tag removed: {tag.name}")
        elif action == "add_list":
            lst = ctx["list"]
            if cb_id in have_list:
                _tally(report, "skipped", "already_in_list", cb_id); continue
            db.add(ContactListMember(business_id=business_id,
                                     contact_business_id=cb_id,
                                     list_id=lst.id))
            event(db, business_id, cb_id, actor_id, "list_added",
                  f"Added to list: {lst.name}")
            if emit_needed:
                emit_event(db, business_id, "list_added",
                           {"contact_business_id": cb_id, "list_id": lst.id,
                            "bulk": True},
                           event_key=f"list_added:{cb_id}:{lst.id}:{now().isoformat()}",
                           actor_id=actor_id)
        elif action == "remove_list":
            lst = ctx.get("list")
            if not lst or cb_id not in have_list:
                _tally(report, "skipped", "list_not_present", cb_id); continue
            db.query(ContactListMember).filter(
                ContactListMember.list_id == lst.id,
                ContactListMember.contact_business_id == cb_id).delete(
                synchronize_session=False)
            event(db, business_id, cb_id, actor_id, "list_removed",
                  f"Removed from list: {lst.name}")
        elif action == "set_lifecycle":
            if cb.lifecycle_stage == ctx["lifecycle_stage"]:
                _tally(report, "skipped", "already_in_stage", cb_id); continue
            old = cb.lifecycle_stage
            cb.lifecycle_stage = ctx["lifecycle_stage"]
            event(db, business_id, cb_id, actor_id, "lifecycle_changed",
                  f"Lifecycle: {old} → {cb.lifecycle_stage}")
            if emit_needed:
                emit_event(db, business_id, "lifecycle_changed",
                           {"contact_business_id": cb_id,
                            "lifecycle_stage": cb.lifecycle_stage,
                            "bulk": True},
                           event_key=f"lifecycle:{cb_id}:{old}->{cb.lifecycle_stage}:{now().isoformat()}",
                           actor_id=actor_id)
        elif action == "assign_owner":
            if cb.owner_user_id == ctx["owner_user_id"]:
                _tally(report, "skipped", "already_owner", cb_id); continue
            cb.owner_user_id = ctx["owner_user_id"]
            event(db, business_id, cb_id, actor_id, "owner_assigned",
                  "Owner assigned (bulk)" if ctx["owner_user_id"]
                  else "Owner cleared (bulk)")
        elif action == "set_email_status":
            target = ctx["email_status"]
            if cb.email_status == target:
                _tally(report, "skipped", "already_email_status", cb_id)
                continue
            if target == "subscribed" and (
                    cb.email_status in BAD_EMAIL_STATUSES
                    or (email and email in suppressions)):
                _tally(report, "skipped", "cannot_resubscribe", cb_id)
                continue
            if target == "pending" and cb.email_status in BAD_EMAIL_STATUSES:
                _tally(report, "skipped", "cannot_set_pending", cb_id)
                continue
            if target in ("unsubscribed", "suppressed"):
                if not email:
                    _tally(report, "skipped", "no_email", cb_id); continue
                suppress(db, business_id, email,
                         "unsubscribe" if target == "unsubscribed" else "manual",
                         cb)
                suppressions[email] = suppressions.get(email, "manual")
            cb.email_status = target
            event(db, business_id, cb_id, actor_id, "email_status_changed",
                  f"Email status: {target} (bulk)")
        elif action == "set_consent":
            target = ctx["consent_status"]
            if cb.consent_status == target and target != "granted":
                _tally(report, "skipped", "already_consent_status", cb_id)
                continue
            if target == "granted" and (
                    cb.email_status in BAD_EMAIL_STATUSES
                    or (email and email in suppressions)):
                _tally(report, "skipped", "cannot_grant_consent", cb_id)
                continue
            cb.consent_status = target
            if target == "granted":
                cb.consent_source = ctx["consent_source"]
                cb.consent_at = now()
            elif target in ("withdrawn", "denied"):
                cb.consent_at = None
                if email:
                    suppress(db, business_id, email, "manual", cb)
                    suppressions[email] = suppressions.get(email, "manual")
                cb.email_status = "unsubscribed"
            event(db, business_id, cb_id, actor_id, "consent_changed",
                  f"Consent: {target} (bulk)")
        elif action == "add_to_pipeline":
            if cb_id in open_deal_cbs:
                _tally(report, "skipped", "existing_open_deal", cb_id)
                continue
            pipe, stage = ctx["pipeline"], ctx["stage"]
            name = (f"{cb.contact.first_name} {cb.contact.last_name}".strip()
                    or cb.contact.email or "Contact")
            deal = Deal(business_id=business_id, pipeline_id=pipe.id,
                        stage_id=stage.id, contact_business_id=cb_id,
                        company_id=cb.company_id,
                        owner_user_id=cb.owner_user_id or actor_id,
                        title=(ctx["deal_title"] or f"{name} — {pipe.name}")[:300],
                        probability=stage.probability, source="bulk",
                        stage_entered_at=now())
            db.add(deal); db.flush()
            db.add(DealStageHistory(
                business_id=business_id, deal_id=deal.id, pipeline_id=pipe.id,
                to_stage_id=stage.id, to_stage_name=stage.name,
                actor_user_id=actor_id, note="Deal created (bulk)"))
            event(db, business_id, cb_id, actor_id, "deal_created",
                  f"Deal created: {deal.title} ({stage.name})")
            open_deal_cbs.add(cb_id)
            if emit_needed:
                emit_event(db, business_id, "deal_created",
                           {"contact_business_id": cb_id, "deal_id": deal.id,
                            "pipeline_id": pipe.id, "stage_id": stage.id,
                            "stage_name": stage.name, "bulk": True},
                           event_key=f"deal_created:{deal.id}",
                           actor_id=actor_id)
        elif action == "enroll_automation":
            if cb_id in enrolled_auto:
                _tally(report, "skipped", "already_enrolled", cb_id); continue
            run = automation_enroll(
                db, ctx["automation"], {"contact_business_id": cb_id,
                                        "bulk": True},
                event_key=f"bulk:{uuid.uuid4()}:{cb_id}",
                actor_id=actor_id, force=False)
            if run.status == "skipped":
                _tally(report, "skipped", "reentry_policy", cb_id); continue
            if run.status == "failed":
                _tally(report, "failed", "automation_failed", cb_id); continue
            enrolled_auto.add(cb_id)
        elif action == "enroll_sequence":
            seq = ctx["sequence"]
            if cb_id in enrolled_seq:
                _tally(report, "skipped", "already_enrolled", cb_id); continue
            if seq.exclude_customers and cb.lifecycle_stage == "customer":
                _tally(report, "skipped", "customer_excluded", cb_id); continue
            if not email:
                _tally(report, "skipped", "no_email", cb_id); continue
            if cb.email_status in BAD_EMAIL_STATUSES or email in suppressions:
                _tally(report, "skipped", "email_not_sendable", cb_id)
                continue
            first = ctx["first_step"]
            next_at = now() + timedelta(days=first.delay_days,
                                        hours=first.delay_hours)
            enr = SequenceEnrollment(business_id=business_id,
                                     sequence_id=seq.id,
                                     contact_business_id=cb_id,
                                     next_send_at=next_at)
            db.add(enr); db.flush()
            db.add(EmailJob(business_id=business_id,
                            job_type="sequence_step",
                            payload=json.dumps({"enrollment_id": enr.id}),
                            dedupe_key=f"job:seq:{seq.id}:enr:{enr.id}:step:0",
                            run_at=next_at))
            event(db, business_id, cb_id, actor_id, "email",
                  f"Enrolled in sequence: {seq.name}")
            enrolled_seq.add(cb_id)
        elif action == "stop_sequence":
            enrollments = active_seq_enrollments.get(cb_id) or []
            if not enrollments:
                _tally(report, "skipped", "not_enrolled", cb_id); continue
            for enr in enrollments:
                enr.status = "stopped"
                enr.stopped_reason = "bulk_stop"
                enr.next_send_at = None
            event(db, business_id, cb_id, actor_id, "email",
                  "Removed from sequence (bulk)")
        elif action == "delete":
            cb.deleted_at = now()
            stop_enrollments(db, cb, "manual")
            db.query(AutomationEnrollment).filter(
                AutomationEnrollment.contact_business_id == cb_id,
                AutomationEnrollment.status.in_(("active", "waiting"))
            ).update({"status": "stopped", "due_at": None},
                     synchronize_session=False)
            event(db, business_id, cb_id, actor_id, "contact_deleted",
                  "Contact deleted (soft, bulk)")
            queue_webhook_event(
                db, business_id, "contact.deleted",
                {"contact_business_id": cb.id, "external_id": cb.external_id},
                event_id=f"contact.deleted:{cb.id}:{cb.deleted_at.isoformat()}")
        _tally(report, "succeeded", cb_id=cb_id)
    db.flush()


def _bulk_for_business(db, business_id, membership, ids, action, params,
                       select_all_matching=False, total_requested=None,
                       strict=False):
    """Apply one bulk action inside one business. Caller commits.
    strict=True (per-business endpoint) raises HTTPException for
    permission/target/confirm errors; otherwise they become a failed
    group in the partial report (all-businesses endpoint)."""
    ids = list(dict.fromkeys(ids))
    report = _new_report(db, business_id, len(ids))
    actor_id = membership.user_id if membership else None

    def fail_group(err: BulkError):
        if strict:
            raise HTTPException(err.status, err.message)
        for cb_id in ids:
            _tally(report, "failed", err.reason, cb_id)
        audit(db, business_id=business_id, actor_id=actor_id,
              action=f"contact.bulk.{action}", entity_type="contact",
              details={"requested": len(ids), "succeeded": 0, "skipped": 0,
                       "failed": len(ids), "reason": err.reason,
                       "select_all_matching": select_all_matching})
        return report

    if action not in BULK_ACTIONS:
        err = BulkError(422, "Unknown bulk action", "unknown_action")
        if strict:
            raise HTTPException(err.status, err.message)
        return fail_group(err)
    if membership is None:
        return fail_group(BulkError(403, "No access to this business",
                                    "no_access"))
    permission = BULK_PERMISSIONS[action]
    if not has_permission(membership.role, permission):
        return fail_group(BulkError(
            403, f"Missing permission: {permission}",
            f"permission_denied:{permission}"))
    if action == "delete":
        total = total_requested if total_requested is not None else len(ids)
        if (select_all_matching or total > BULK_DELETE_CONFIRM_THRESHOLD) \
                and params.get("confirm_count") != total:
            return fail_group(BulkError(
                422, f"Type the count to confirm deleting {total} contacts: "
                f"confirm_count must equal {total}",
                "confirm_count_required"))
    try:
        ctx = _bulk_prepare(db, business_id, action, params)
    except BulkError as err:
        return fail_group(err)
    emit_needed = False
    event_type = {"add_tag": "tag_added", "add_list": "list_added",
                  "set_lifecycle": "lifecycle_changed",
                  "add_to_pipeline": "deal_created"}.get(action)
    if event_type:
        emit_needed = _bulk_event_needed(db, business_id, event_type)
    for start in range(0, len(ids), _BULK_CHUNK):
        _bulk_chunk(db, business_id, actor_id, action, ctx,
                    ids[start:start + _BULK_CHUNK], report, emit_needed)
    audit(db, business_id=business_id, actor_id=actor_id,
          action=f"contact.bulk.{action}", entity_type="contact",
          details={"requested": report["requested"],
                   "succeeded": report["succeeded"],
                   "skipped": report["skipped"], "failed": report["failed"],
                   "reasons": report["reasons"],
                   "select_all_matching": select_all_matching,
                   "params": {k: v for k, v in params.items()
                              if k in ("tag_id", "tag_name", "list_id",
                                       "list_name", "lifecycle_stage",
                                       "email_status", "consent_status",
                                       "pipeline_id", "stage_id",
                                       "automation_id", "sequence_id",
                                       "owner_user_id")}})
    return report


def _bulk_response(action, reports):
    succeeded_ids = [i for r in reports for i in r["_succeeded_ids"]]
    reasons: dict[str, int] = {}
    for r in reports:
        for k, v in r["reasons"].items():
            reasons[k] = reasons.get(k, 0) + v
    groups = [{k: v for k, v in r.items() if not k.startswith("_")}
              for r in reports]
    total = {k: sum(r[k] for r in reports)
             for k in ("requested", "succeeded", "skipped", "failed")}
    return {"ok": True, "action": action, "count": total["succeeded"],
            **total, "reasons": reasons, "groups": groups,
            "succeeded_ids": succeeded_ids[:5000],
            "succeeded_ids_truncated": len(succeeded_ids) > 5000}


def resolve_bulk_ids(db, business_id, body: BulkIn) -> list[str]:
    """Explicit page ids, or every id matching the captured filter for
    select-all-matching (resolved server-side, business-scoped)."""
    if body.select_all_matching:
        f = body.filter or ContactFilterIn()
        if f.segment_id:
            seg = db.get(Segment, f.segment_id)
            if not seg or seg.business_id != business_id:
                return []
        q = contact_query(db, [business_id], f.search, f.tag_id, f.list_id,
                          f.lifecycle, f.segment_id)
        return [row[0] for row in q.with_entities(ContactBusiness.id).all()]
    if not body.ids:
        raise HTTPException(422, "ids are required unless select_all_matching is set")
    return list(dict.fromkeys(body.ids))


@router.post("/api/v1/businesses/{business_id}/contacts/bulk")
def bulk_contacts(business_id: str, body: BulkIn,
                  m: Membership = Depends(require_permission("contacts.edit")),
                  db: Session = Depends(get_db)):
    """Bulk actions over a page selection or select-all-matching.
    Accepts legacy flat fields or {filter, action, params}; processed
    in chunks of 500, returns a succeeded/skipped/failed report."""
    if body.action == "export":
        raise HTTPException(422, "Use contacts-export-selected for export")
    ids = resolve_bulk_ids(db, business_id, body)
    report = _bulk_for_business(
        db, business_id, m, ids, body.action,
        _bulk_params(body, business_id),
        select_all_matching=body.select_all_matching, strict=True)
    db.commit()
    return _bulk_response(body.action, [report])


def _grouped_selection(db, user, body: BulkIn):
    """All-businesses selection -> {business_id: [cb_id, ...]}.
    Select-all-matching resolves the captured filter in every business
    the user belongs to (optionally restricted by filter.business_ids);
    explicit selections carry their business per contact."""
    groups: dict[str, list[str]] = defaultdict(list)
    if body.select_all_matching:
        f = body.filter or ContactFilterIn()
        wanted = set(f.business_ids or [])
        for m in db.query(Membership).filter_by(user_id=user.id).all():
            if wanted and m.business_id not in wanted:
                continue
            groups[m.business_id] = resolve_bulk_ids(db, m.business_id, body)
        return {k: v for k, v in groups.items() if v}
    for sel in body.selections or []:
        groups[sel.business_id].append(sel.id)
    for group in body.groups or []:
        groups[group.business_id].extend(group.ids)
    if body.ids:
        raise HTTPException(422, "All-businesses bulk needs selections "
                            "[{id, business_id}] or select_all_matching")
    if not groups:
        raise HTTPException(422, "selections are required unless "
                            "select_all_matching is set")
    return {k: list(dict.fromkeys(v)) for k, v in groups.items()}


@router.post("/api/v1/contacts/bulk")
def bulk_contacts_all(body: BulkIn, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    """All-businesses bulk: the selection is grouped by business and the
    action runs per group under that business's membership/permissions.
    One business failing (permission, invalid target) never blocks the
    others; the report carries a group entry per business."""
    if body.action == "export":
        raise HTTPException(422, "Use contacts-export-selected for export")
    if body.action not in BULK_ACTIONS:
        raise HTTPException(422, "Unknown bulk action")
    grouped = _grouped_selection(db, user, body)
    total = sum(len(v) for v in grouped.values())
    memberships = {m.business_id: m for m in db.query(Membership)
                   .filter_by(user_id=user.id).all()}
    reports = []
    for business_id, ids in grouped.items():
        reports.append(_bulk_for_business(
            db, business_id, memberships.get(business_id), ids, body.action,
            _bulk_params(body, business_id),
            select_all_matching=body.select_all_matching,
            total_requested=total, strict=False))
    db.commit()
    return _bulk_response(body.action, reports)


@router.post("/api/v1/businesses/{business_id}/contacts/merge")
def merge_contacts(business_id: str, body: MergeIn,
                   m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    if body.source_id == body.target_id: raise HTTPException(422, "Cannot merge a contact into itself")
    src, tgt = get_cb(db, business_id, body.source_id), get_cb(db, business_id, body.target_id)
    # fill blanks on target person/relationship from source
    for k in PERSON_FIELDS:
        if not getattr(tgt.contact, k) and getattr(src.contact, k) and k != "email":
            setattr(tgt.contact, k, getattr(src.contact, k))
    for k in ["company_id","company_role","owner_user_id","source","external_id","external_source"]:
        if not getattr(tgt, k) and getattr(src, k): setattr(tgt, k, getattr(src, k))
    tgt.lead_score = max(tgt.lead_score, src.lead_score)
    # move tags/lists/custom values/notes/timeline
    for row in db.query(ContactTag).filter_by(contact_business_id=src.id).all():
        if db.query(ContactTag).filter_by(contact_business_id=tgt.id, tag_id=row.tag_id).first(): db.delete(row)
        else: row.contact_business_id = tgt.id
    for row in db.query(ContactListMember).filter_by(contact_business_id=src.id).all():
        if db.query(ContactListMember).filter_by(contact_business_id=tgt.id, list_id=row.list_id).first(): db.delete(row)
        else: row.contact_business_id = tgt.id
    for row in db.query(CustomFieldValue).filter_by(contact_business_id=src.id).all():
        if db.query(CustomFieldValue).filter_by(contact_business_id=tgt.id, custom_field_id=row.custom_field_id).first(): db.delete(row)
        else: row.contact_business_id = tgt.id
    for row in db.query(Note).filter_by(contact_business_id=src.id).all(): row.contact_business_id = tgt.id
    for row in db.query(TimelineEvent).filter_by(contact_business_id=src.id).all(): row.contact_business_id = tgt.id
    src.deleted_at = now()
    event(db, business_id, tgt.id, m.user_id, "contact_merged", "Duplicate contact merged into this contact", {"source_id": src.id})
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.merge", entity_type="contact", entity_id=tgt.id, details={"source_id": src.id})
    db.commit(); db.refresh(tgt)
    return serialize_cb(db, tgt)

@router.get("/api/v1/businesses/{business_id}/contacts/{cb_id}/timeline")
def contact_timeline(business_id: str, cb_id: str,
                     m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    get_cb(db, business_id, cb_id)
    rows = db.query(TimelineEvent).filter_by(business_id=business_id, contact_business_id=cb_id).order_by(TimelineEvent.created_at.desc()).limit(200).all()
    return [{"id": r.id, "event_type": r.event_type, "title": r.title, "details": r.details,
             "actor_user_id": r.actor_user_id, "created_at": r.created_at.isoformat()} for r in rows]

@router.get("/api/v1/businesses/{business_id}/contacts/{cb_id}/notes")
def list_notes(business_id: str, cb_id: str,
               m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    get_cb(db, business_id, cb_id)
    rows = db.query(Note).filter_by(business_id=business_id, contact_business_id=cb_id).order_by(Note.pinned.desc(), Note.created_at.desc()).all()
    return [{"id": r.id, "body": r.body, "pinned": r.pinned, "author_user_id": r.author_user_id, "created_at": r.created_at.isoformat()} for r in rows]

@router.post("/api/v1/businesses/{business_id}/contacts/{cb_id}/notes", status_code=201)
def add_note(business_id: str, cb_id: str, body: NoteIn,
             m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    cb = get_cb(db, business_id, cb_id)
    note = Note(business_id=business_id, contact_business_id=cb.id, author_user_id=m.user_id, body=body.body, pinned=body.pinned)
    db.add(note); event(db, business_id, cb.id, m.user_id, "note_added", "Note added")
    db.commit(); db.refresh(note)
    return {"id": note.id, "body": note.body, "pinned": note.pinned, "created_at": note.created_at.isoformat()}

@router.get("/api/v1/businesses/{business_id}/contacts/{cb_id}/gdpr-export")
def gdpr_export(business_id: str, cb_id: str,
                m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    cb = get_cb(db, business_id, cb_id, include_deleted=True)
    data = serialize_cb(db, cb)
    data["notes"] = [n.body for n in db.query(Note).filter_by(contact_business_id=cb.id).all()]
    data["timeline"] = [{"type": r.event_type, "title": r.title, "at": r.created_at.isoformat()}
                        for r in db.query(TimelineEvent).filter_by(contact_business_id=cb.id).all()]
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.gdpr_export", entity_type="contact", entity_id=cb.id)
    db.commit(); return data

@router.post("/api/v1/businesses/{business_id}/contacts/{cb_id}/gdpr-delete")
def gdpr_delete(business_id: str, cb_id: str,
                m: Membership = Depends(require_permission("contacts.delete")), db: Session = Depends(get_db)):
    cb = get_cb(db, business_id, cb_id, include_deleted=True)
    db.query(Note).filter_by(contact_business_id=cb.id).delete()
    db.query(CustomFieldValue).filter_by(contact_business_id=cb.id).delete()
    db.query(ContactTag).filter_by(contact_business_id=cb.id).delete()
    db.query(ContactListMember).filter_by(contact_business_id=cb.id).delete()
    cb.external_id = None; cb.deleted_at = now()
    others = db.query(ContactBusiness).filter(ContactBusiness.contact_id == cb.contact_id,
                                               ContactBusiness.id != cb.id, ContactBusiness.deleted_at.is_(None)).count()
    if others == 0:  # anonymize person globally
        p = cb.contact
        p.first_name, p.last_name, p.email, p.phone, p.whatsapp = "Deleted", "Contact", None, None, None
        p.address = p.city = p.country = p.website = p.linkedin = p.avatar_url = None
        p.deleted_at = now()
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.gdpr_delete", entity_type="contact", entity_id=cb.id)
    db.commit(); return {"ok": True, "anonymized_person": others == 0}

# ---------- companies ----------
def _company_query(db, business_ids, search=None):
    q = db.query(Company).filter(Company.business_id.in_(business_ids),
                                 Company.deleted_at.is_(None))
    if search:
        like = _like_pattern(search)
        q = q.filter(or_(func.lower(Company.name).like(like, escape="\\"),
                         func.lower(Company.domain).like(like, escape="\\")))
    return q.order_by(Company.name, Company.id)

@router.get("/api/v1/companies")
def list_companies_all(search: str | None = None,
                       page: int = Query(default=1, ge=1), page_size: int = Query(default=25),
                       user: User = Depends(current_user), db: Session = Depends(get_db)):
    page, page_size = page_params(page, page_size)
    bids = _authorized_business_ids(db, user, "contacts.view")
    rows, total = paginate_query(_company_query(db, bids or ["-"], search), page, page_size)
    return envelope(serialize_companies(db, rows), total, page, page_size)

@router.get("/api/v1/businesses/{business_id}/companies")
def list_companies(business_id: str, search: str | None = None,
                   page: int = Query(default=1, ge=1), page_size: int = Query(default=25),
                   m: Membership = Depends(require_permission("contacts.view")),
                   db: Session = Depends(get_db)):
    page, page_size = page_params(page, page_size)
    rows, total = paginate_query(_company_query(db, [business_id], search), page, page_size)
    return envelope(serialize_companies(db, rows), total, page, page_size)

def normalize_domain(value: str | None) -> str | None:
    """Canonical company domain: lowercase host only, no scheme/www/path."""
    if not value:
        return None
    d = re.sub(r"^https?://", "", value.strip().lower()).split("/")[0].strip().strip(".")
    if d.startswith("www."):
        d = d[4:]
    return d or None

def find_company_duplicate(db, business_id, name, domain):
    """Existing (non-deleted) company in this business matching name
    case-insensitively and/or domain. Raises 409 if name and domain match
    two different companies, so the caller can resolve the conflict."""
    by_name = (db.query(Company).filter_by(business_id=business_id)
               .filter(func.lower(Company.name) == name.lower(),
                       Company.deleted_at.is_(None)).first())
    by_domain = None
    if domain:
        by_domain = (db.query(Company).filter_by(business_id=business_id, domain=domain)
                     .filter(Company.deleted_at.is_(None)).first())
    if by_name and by_domain and by_name.id != by_domain.id:
        raise HTTPException(409, "Company name and domain match different existing companies in this business")
    return by_name or by_domain

@router.post("/api/v1/businesses/{business_id}/companies", status_code=201)
def create_company(business_id: str, body: CompanyIn,
                   m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    """Create a company, or return the existing one (200) when the name
    (case-insensitive) or domain already exists in this business. This makes
    inline create from the contact form idempotent instead of conflicting."""
    check_owner(db, business_id, body.owner_user_id)
    data = body.model_dump()
    if data.get("website"):
        data["website"] = data["website"].strip() or None
    data["domain"] = normalize_domain(data.get("domain"))
    if not data["domain"] and data.get("website") and "." in data["website"]:
        data["domain"] = normalize_domain(data["website"])
    existing = find_company_duplicate(db, business_id, data["name"], data["domain"])
    if existing:
        return JSONResponse(serialize_company(db, existing), status_code=200)
    comp = Company(business_id=business_id, **data); db.add(comp); db.flush()
    event(db, business_id, None, m.user_id, "company_created", f"Company created: {comp.name}", company_id=comp.id)
    audit(db, business_id=business_id, actor_id=m.user_id, action="company.create", entity_type="company", entity_id=comp.id)
    try:
        db.commit()
    except IntegrityError:  # concurrent create won the domain unique constraint
        db.rollback()
        existing = find_company_duplicate(db, business_id, data["name"], data["domain"])
        if existing:
            return JSONResponse(serialize_company(db, existing), status_code=200)
        raise HTTPException(409, "Company already exists in this business")
    db.refresh(comp)
    return serialize_company(db, comp)

@router.get("/api/v1/businesses/{business_id}/companies/{company_id}")
def get_company(business_id: str, company_id: str,
                m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    comp = db.query(Company).filter_by(id=company_id, business_id=business_id).filter(Company.deleted_at.is_(None)).first()
    if not comp: raise HTTPException(404, "Company not found")
    out = serialize_company(db, comp)
    cq = (db.query(ContactBusiness)
          .options(joinedload(ContactBusiness.contact), joinedload(ContactBusiness.company))
          .filter_by(business_id=business_id, company_id=company_id)
          .filter(ContactBusiness.deleted_at.is_(None))
          .order_by(ContactBusiness.created_at.desc()))
    out["contacts_total"] = cq.count()
    out["contacts"] = serialize_cbs(db, cq.limit(100).all())
    return out

@router.patch("/api/v1/businesses/{business_id}/companies/{company_id}")
def patch_company(business_id: str, company_id: str, body: CompanyIn,
                  m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    comp = db.query(Company).filter_by(id=company_id, business_id=business_id).filter(Company.deleted_at.is_(None)).first()
    if not comp: raise HTTPException(404, "Company not found")
    check_owner(db, business_id, body.owner_user_id)
    for k, v in body.model_dump().items(): setattr(comp, k, v)
    audit(db, business_id=business_id, actor_id=m.user_id, action="company.update", entity_type="company", entity_id=comp.id)
    db.commit(); return serialize_company(db, comp)

@router.delete("/api/v1/businesses/{business_id}/companies/{company_id}")
def delete_company(business_id: str, company_id: str,
                   m: Membership = Depends(require_permission("contacts.delete")), db: Session = Depends(get_db)):
    comp = db.query(Company).filter_by(id=company_id, business_id=business_id).filter(Company.deleted_at.is_(None)).first()
    if not comp: raise HTTPException(404, "Company not found")
    comp.deleted_at = now(); db.commit(); return {"ok": True}

# ---------- tags / lists / custom fields ----------
def serialize_tag(db, t, count=None):
    if count is None:
        count = db.query(func.count(ContactTag.id)).filter_by(tag_id=t.id).scalar()
    return {"id": t.id, "name": t.name, "color": t.color, "contact_count": count}

def serialize_list(db, l, count=None):
    if count is None:
        count = db.query(func.count(ContactListMember.id)).filter_by(list_id=l.id).scalar()
    return {"id": l.id, "name": l.name, "description": l.description, "contact_count": count}

def find_by_name_ci(db, model, business_id, name):
    return (db.query(model).filter_by(business_id=business_id)
            .filter(func.lower(model.name) == name.lower()).first())

@router.get("/api/v1/businesses/{business_id}/tags")
def list_tags(business_id: str, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    rows = db.query(Tag).filter_by(business_id=business_id).order_by(Tag.name).all()
    counts = dict(db.query(ContactTag.tag_id, func.count(ContactTag.id))
                  .filter(ContactTag.business_id == business_id)
                  .group_by(ContactTag.tag_id).all())
    return [serialize_tag(db, t, counts.get(t.id, 0)) for t in rows]

@router.post("/api/v1/businesses/{business_id}/tags", status_code=201)
def create_tag(business_id: str, body: TagIn, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    """Create a tag, or return the existing one (200) on a case-insensitive
    name duplicate within this business (inline-create friendly)."""
    existing = find_by_name_ci(db, Tag, business_id, body.name)
    if existing:
        return JSONResponse(serialize_tag(db, existing), status_code=200)
    t = Tag(business_id=business_id, **body.model_dump()); db.add(t)
    try:
        db.commit()
    except IntegrityError:  # concurrent create won the unique constraint
        db.rollback()
        existing = find_by_name_ci(db, Tag, business_id, body.name)
        if existing:
            return JSONResponse(serialize_tag(db, existing), status_code=200)
        raise HTTPException(409, "Tag already exists")
    db.refresh(t)
    return serialize_tag(db, t)

@router.delete("/api/v1/businesses/{business_id}/tags/{tag_id}")
def delete_tag(business_id: str, tag_id: str, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    t = db.query(Tag).filter_by(id=tag_id, business_id=business_id).first()
    if not t: raise HTTPException(404, "Tag not found")
    db.query(ContactTag).filter_by(tag_id=tag_id).delete(); db.delete(t); db.commit(); return {"ok": True}

@router.get("/api/v1/businesses/{business_id}/lists")
def list_lists(business_id: str, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    rows = db.query(ContactList).filter_by(business_id=business_id).order_by(ContactList.name).all()
    counts = dict(db.query(ContactListMember.list_id, func.count(ContactListMember.id))
                  .filter(ContactListMember.business_id == business_id)
                  .group_by(ContactListMember.list_id).all())
    return [serialize_list(db, l, counts.get(l.id, 0)) for l in rows]

@router.post("/api/v1/businesses/{business_id}/lists", status_code=201)
def create_list(business_id: str, body: ListIn, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    """Create a list, or return the existing one (200) on a case-insensitive
    name duplicate within this business (inline-create friendly)."""
    existing = find_by_name_ci(db, ContactList, business_id, body.name)
    if existing:
        return JSONResponse(serialize_list(db, existing), status_code=200)
    l = ContactList(business_id=business_id, **body.model_dump()); db.add(l)
    try:
        db.commit()
    except IntegrityError:  # concurrent create won the unique constraint
        db.rollback()
        existing = find_by_name_ci(db, ContactList, business_id, body.name)
        if existing:
            return JSONResponse(serialize_list(db, existing), status_code=200)
        raise HTTPException(409, "List already exists")
    db.refresh(l)
    return serialize_list(db, l)

@router.delete("/api/v1/businesses/{business_id}/lists/{list_id}")
def delete_list(business_id: str, list_id: str, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    l = db.query(ContactList).filter_by(id=list_id, business_id=business_id).first()
    if not l: raise HTTPException(404, "List not found")
    db.query(ContactListMember).filter_by(list_id=list_id).delete(); db.delete(l); db.commit(); return {"ok": True}

def serialize_field(f):
    return {"id": f.id, "key": f.key, "label": f.label, "field_type": f.field_type,
            "options": json.loads(f.options or "[]"), "required": f.required, "sort_order": f.sort_order}

@router.get("/api/v1/businesses/{business_id}/custom-fields")
def list_custom_fields(business_id: str, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    return [serialize_field(f) for f in db.query(CustomField).filter_by(business_id=business_id).order_by(CustomField.sort_order).all()]

@router.post("/api/v1/businesses/{business_id}/custom-fields", status_code=201)
def create_custom_field(business_id: str, body: CustomFieldIn, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    if body.field_type not in FIELD_TYPES: raise HTTPException(422, f"field_type must be one of {sorted(FIELD_TYPES)}")
    if db.query(CustomField).filter_by(business_id=business_id, key=body.key).first(): raise HTTPException(409, "Custom field key already exists")
    f = CustomField(business_id=business_id, key=body.key, label=body.label, field_type=body.field_type,
                    options=json.dumps(body.options), required=body.required, sort_order=body.sort_order)
    db.add(f); db.commit(); db.refresh(f); return serialize_field(f)

@router.delete("/api/v1/businesses/{business_id}/custom-fields/{field_id}")
def delete_custom_field(business_id: str, field_id: str, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    f = db.query(CustomField).filter_by(id=field_id, business_id=business_id).first()
    if not f: raise HTTPException(404, "Custom field not found")
    db.query(CustomFieldValue).filter_by(custom_field_id=field_id).delete(); db.delete(f); db.commit(); return {"ok": True}

# ---------- segments ----------
_SEGMENT_CB_FIELDS = {"lifecycle_stage": ContactBusiness.lifecycle_stage,
                      "email_status": ContactBusiness.email_status,
                      "lead_score": ContactBusiness.lead_score,
                      "source": ContactBusiness.source,
                      "owner_user_id": ContactBusiness.owner_user_id,
                      "company_id": ContactBusiness.company_id}
_SEGMENT_CONTACT_FIELDS = {"country": Contact.country, "city": Contact.city,
                           "language": Contact.language}

def _segment_clause(cond):
    """One segment condition as a SQL clause (None = never matches).
    Requires Contact joined, which contact_query/segment_query do."""
    field, op, value = cond.get("field"), cond.get("op", "eq"), cond.get("value")
    if field == "tag_id":
        return exists().where(and_(ContactTag.contact_business_id == ContactBusiness.id,
                                   ContactTag.tag_id == value))
    if field == "list_id":
        return exists().where(and_(
            ContactListMember.contact_business_id == ContactBusiness.id,
            ContactListMember.list_id == value))
    col = _SEGMENT_CB_FIELDS.get(field) or _SEGMENT_CONTACT_FIELDS.get(field)
    if col is None:
        return false()
    if op == "eq":
        return col == (value if field == "lead_score" else str(value))
    if op == "neq":
        return or_(col.is_(None), col != (value if field == "lead_score" else str(value)))
    if op == "contains":
        return func.lower(col).like(_like_pattern(str(value or "")), escape="\\")
    if op in ("gte", "lte"):
        try:
            num = float(value)
        except (TypeError, ValueError):
            return false()
        return col >= num if op == "gte" else col <= num
    if op == "in":
        values = value if isinstance(value, list) else []
        return col.in_([v if field == "lead_score" else str(v) for v in values] or ["-"])
    return false()

def segment_condition(rules: dict):
    """Segment rules -> SQL condition, so counts/audiences/pages never
    load every contact into Python to test membership."""
    conditions = rules.get("conditions") or []
    if not conditions:
        return true()
    clauses = [_segment_clause(c) for c in conditions]
    return and_(*clauses) if rules.get("match", "all") == "all" else or_(*clauses)

def segment_query(db, business_id, rules):
    return (db.query(ContactBusiness)
            .join(Contact, Contact.id == ContactBusiness.contact_id)
            .options(joinedload(ContactBusiness.contact),
                     joinedload(ContactBusiness.company))
            .filter(ContactBusiness.business_id == business_id,
                    ContactBusiness.deleted_at.is_(None),
                    segment_condition(rules)))

def segment_contacts(db, business_id, rules):
    return segment_query(db, business_id, rules).all()

def segment_count(db, business_id, rules) -> int:
    return segment_query(db, business_id, rules).count()

@router.get("/api/v1/businesses/{business_id}/segments")
def list_segments(business_id: str, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    out = []
    for s in db.query(Segment).filter_by(business_id=business_id).order_by(Segment.name).all():
        rules = json.loads(s.rules)
        out.append({"id": s.id, "name": s.name, "rules": rules,
                    "contact_count": segment_count(db, business_id, rules)})
    return out

@router.post("/api/v1/businesses/{business_id}/segments", status_code=201)
def create_segment(business_id: str, body: SegmentIn, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    if db.query(Segment).filter_by(business_id=business_id, name=body.name).first(): raise HTTPException(409, "Segment already exists")
    s = Segment(business_id=business_id, name=body.name, rules=json.dumps(body.rules)); db.add(s); db.commit(); db.refresh(s)
    return {"id": s.id, "name": s.name, "rules": body.rules,
            "contact_count": segment_count(db, business_id, body.rules)}

@router.post("/api/v1/businesses/{business_id}/segments/preview")
def preview_segment(business_id: str, body: SegmentIn, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    q = segment_query(db, business_id, body.rules)
    return {"count": q.count(),
            "contact_ids": [r[0] for r in q.with_entities(ContactBusiness.id).limit(100).all()]}

@router.get("/api/v1/businesses/{business_id}/segments/{segment_id}/contacts")
def get_segment_contacts(business_id: str, segment_id: str,
                         page: int = Query(default=1, ge=1), page_size: int = Query(default=25),
                         m: Membership = Depends(require_permission("contacts.view")),
                         db: Session = Depends(get_db)):
    page, page_size = page_params(page, page_size)
    s = db.query(Segment).filter_by(id=segment_id, business_id=business_id).first()
    if not s: raise HTTPException(404, "Segment not found")
    q = segment_query(db, business_id, json.loads(s.rules)).order_by(
        ContactBusiness.created_at.desc(), ContactBusiness.id)
    rows, total = paginate_query(q, page, page_size)
    return envelope(serialize_cbs(db, rows), total, page, page_size)

@router.delete("/api/v1/businesses/{business_id}/segments/{segment_id}")
def delete_segment(business_id: str, segment_id: str, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    s = db.query(Segment).filter_by(id=segment_id, business_id=business_id).first()
    if not s: raise HTTPException(404, "Segment not found")
    db.delete(s); db.commit(); return {"ok": True}

# ---------- CSV import / export ----------
EXPORT_COLUMNS = ["business_name","first_name","last_name","email","phone","whatsapp","job_title","company_name","company_role",
                  "city","country","language","lifecycle_stage","lead_score","email_status","source","external_id","tags"]

def _export_rows(db, cbs):
    for d in serialize_cbs(db, cbs):
        d["tags"] = ";".join(t["name"] for t in d["tags"])
        yield {k: d.get(k, "") for k in EXPORT_COLUMNS}

def _csv_stream(batches):
    """Yield CSV text batch by batch; the full export is never held in
    memory, however many contacts match."""
    buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS)
    w.writeheader(); yield buf.getvalue()
    for rows in batches:
        buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS)
        for r in rows: w.writerow(r)
        yield buf.getvalue()

def _export_response(batches, filename):
    return StreamingResponse(_csv_stream(batches), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})

@router.get("/api/v1/businesses/{business_id}/contacts-export")
def export_contacts(business_id: str, search: str | None = None, tag_id: str | None = None,
                    list_id: str | None = None, lifecycle: str | None = None,
                    segment_id: str | None = None,
                    m: Membership = Depends(require_permission("contacts.view")),
                    db: Session = Depends(get_db)):
    total = contact_query(db, [business_id], search, tag_id, list_id,
                          lifecycle, segment_id).count()
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.export",
          entity_type="contact", details={"count": total})
    db.commit()
    def batches():
        # Own session: the request session may close before streaming ends.
        session = SessionLocal()
        try:
            offset = 0
            while True:
                rows = (contact_query(session, [business_id], search, tag_id, list_id,
                                      lifecycle, segment_id)
                        .offset(offset).limit(500).all())
                if not rows: break
                yield list(_export_rows(session, rows))
                offset += len(rows)
                session.expunge_all()
        finally:
            session.close()
    return _export_response(batches(), "contacts.csv")

@router.post("/api/v1/businesses/{business_id}/contacts-export-selected")
def export_selected(business_id: str, body: BulkIn,
                    m: Membership = Depends(require_permission("contacts.view")),
                    db: Session = Depends(get_db)):
    ids = resolve_bulk_ids(db, business_id, body)
    audit(db, business_id=business_id, actor_id=m.user_id,
          action="contact.export", entity_type="contact",
          details={"count": len(ids),
                   "select_all_matching": body.select_all_matching})
    db.commit()
    def batches():
        session = SessionLocal()
        try:
            for start in range(0, len(ids), 500):
                rows = (session.query(ContactBusiness)
                        .options(joinedload(ContactBusiness.contact),
                                 joinedload(ContactBusiness.company))
                        .filter(ContactBusiness.business_id == business_id,
                                ContactBusiness.id.in_(ids[start:start + 500]),
                                ContactBusiness.deleted_at.is_(None)).all())
                yield list(_export_rows(session, rows))
                session.expunge_all()
        finally:
            session.close()
    return _export_response(batches(), "contacts-selected.csv")

@router.post("/api/v1/contacts-export-selected")
def export_selected_all(body: BulkIn, user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    """All-businesses export of a selection / select-all-matching filter.
    Grouped by business; businesses without contacts.view are excluded
    and each exported business is audited with its count."""
    grouped = _grouped_selection(db, user, body)
    memberships = {m.business_id: m for m in db.query(Membership)
                   .filter_by(user_id=user.id).all()}
    allowed = {bid: ids for bid, ids in grouped.items()
               if memberships.get(bid) and has_permission(
                   memberships[bid].role, "contacts.view")}
    for bid, ids in allowed.items():
        audit(db, business_id=bid, actor_id=user.id, action="contact.export",
              entity_type="contact",
              details={"count": len(ids),
                       "select_all_matching": body.select_all_matching,
                       "all_businesses": True})
    db.commit()
    def batches():
        session = SessionLocal()
        try:
            for bid, ids in allowed.items():
                for start in range(0, len(ids), 500):
                    rows = (session.query(ContactBusiness)
                            .options(joinedload(ContactBusiness.contact),
                                     joinedload(ContactBusiness.company))
                            .filter(ContactBusiness.business_id == bid,
                                    ContactBusiness.id.in_(ids[start:start + 500]),
                                    ContactBusiness.deleted_at.is_(None)).all())
                    yield list(_export_rows(session, rows))
                    session.expunge_all()
        finally:
            session.close()
    return _export_response(batches(), "contacts-selected.csv")

@router.post("/api/v1/businesses/{business_id}/contacts/import", status_code=202)
async def import_contacts(business_id: str, background: BackgroundTasks,
                          file: UploadFile = File(...), mapping: str = Form("{}"),
                          duplicate: str = Form("skip"), tag_ids: str = Form("[]"),
                          list_ids: str = Form("[]"), preset: str = Form(""),
                          m: Membership = Depends(require_permission("contacts.edit")),
                          db: Session = Depends(get_db)):
    """Start a background import job (no row cap; 50 MB upload cap).
    Poll GET .../contacts/import/{job_id} for progress + error report.
    The worker also picks up queued jobs if this process dies first."""
    if duplicate not in {"skip", "update"}: raise HTTPException(422, "duplicate must be skip or update")
    if preset not in {"", "fluentcrm"}: raise HTTPException(422, "Unknown import preset")
    try:
        mapping_d, tag_list, list_list = json.loads(mapping), json.loads(tag_ids), json.loads(list_ids)
    except json.JSONDecodeError:
        raise HTTPException(422, "mapping/tag_ids/list_ids must be JSON")
    if not isinstance(mapping_d, dict) or not isinstance(tag_list, list) or not isinstance(list_list, list):
        raise HTTPException(422, "mapping must be an object; tag_ids/list_ids must be arrays")
    for tid in tag_list:
        if not db.query(Tag).filter_by(id=tid, business_id=business_id).first():
            raise HTTPException(422, "Tag not found in this business")
    for lid in list_list:
        if not db.query(ContactList).filter_by(id=lid, business_id=business_id).first():
            raise HTTPException(422, "List not found in this business")
    job_id = str(uuid.uuid4())
    path = os.path.join(import_dir(), f"{job_id}.csv")
    size = lines = 0
    try:
        with open(path, "wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk); lines += chunk.count(b"\n")
                if size > MAX_IMPORT_BYTES:
                    raise HTTPException(413, "CSV too large (max 50 MB)")
                out.write(chunk)
    except HTTPException:
        if os.path.exists(path): os.remove(path)
        raise
    # Validate UTF-8 + header up front so bad files fail fast, not in job.
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as fh:
            header = next(csv.reader(fh), None)
    except UnicodeDecodeError:
        os.remove(path); raise HTTPException(422, "CSV must be UTF-8")
    if not header:
        os.remove(path); raise HTTPException(422, "CSV has no header row")
    if preset == "fluentcrm" and not mapping_d:
        mapping_d = fluentcrm_mapping(header)
    job = ImportJob(id=job_id, business_id=business_id, actor_user_id=m.user_id,
                    file_path=path, total_rows=max(lines - 1, 0) or None,
                    options=json.dumps({"mapping": mapping_d, "duplicate": duplicate,
                                        "tag_ids": tag_list, "list_ids": list_list,
                                        "preset": preset}))
    db.add(job); db.commit(); db.refresh(job)
    background.add_task(process_import_job_by_id, job.id)
    return serialize_import_job(job)

@router.get("/api/v1/businesses/{business_id}/contacts/import/{job_id}")
def import_status(business_id: str, job_id: str,
                  m: Membership = Depends(require_permission("contacts.view")),
                  db: Session = Depends(get_db)):
    job = db.query(ImportJob).filter_by(id=job_id, business_id=business_id).first()
    if not job: raise HTTPException(404, "Import job not found")
    return serialize_import_job(job)

@router.get("/api/v1/businesses/{business_id}/contacts/import/{job_id}/errors.csv")
def import_errors(business_id: str, job_id: str,
                  m: Membership = Depends(require_permission("contacts.view")),
                  db: Session = Depends(get_db)):
    job = db.query(ImportJob).filter_by(id=job_id, business_id=business_id).first()
    if not job: raise HTTPException(404, "Import job not found")
    buf = io.StringIO(); w = csv.writer(buf); w.writerow(["error"])
    for e in json.loads(job.errors or "[]"): w.writerow([e])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": 'attachment; filename="import-errors.csv"'})

# ---------- lead capture forms ----------
_form_hits: dict[str, list[float]] = defaultdict(list)
def rate_limit(key: str, limit: int = 20, window: int = 60):
    t = time.time(); hits = [h for h in _form_hits[key] if t - h < window]
    if len(hits) >= limit: raise HTTPException(429, "Too many submissions, try again later")
    hits.append(t); _form_hits[key] = hits

def serialize_form(f):
    return {"id": f.id, "business_id": f.business_id, "name": f.name, "slug": f.slug,
            "fields": json.loads(f.fields or "[]"), "tag_ids": json.loads(f.tag_ids or "[]"),
            "list_ids": json.loads(f.list_ids or "[]"), "double_opt_in": f.double_opt_in, "is_active": f.is_active,
            "public_path": f"/api/v1/public/forms/{f.slug}/submit"}

@router.get("/api/v1/businesses/{business_id}/forms")
def list_forms(business_id: str, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    return [serialize_form(f) for f in db.query(LeadForm).filter_by(business_id=business_id).order_by(LeadForm.name).all()]

@router.post("/api/v1/businesses/{business_id}/forms", status_code=201)
def create_form(business_id: str, body: FormIn, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    slug = body.slug or re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")
    if db.query(LeadForm).filter_by(slug=slug).first(): raise HTTPException(409, "Form slug already taken")
    f = LeadForm(business_id=business_id, name=body.name, slug=slug, fields=json.dumps(body.fields),
                 tag_ids=json.dumps(body.tag_ids), list_ids=json.dumps(body.list_ids),
                 double_opt_in=body.double_opt_in, is_active=body.is_active)
    db.add(f); db.commit(); db.refresh(f); return serialize_form(f)

@router.delete("/api/v1/businesses/{business_id}/forms/{form_id}")
def delete_form(business_id: str, form_id: str, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    f = db.query(LeadForm).filter_by(id=form_id, business_id=business_id).first()
    if not f: raise HTTPException(404, "Form not found")
    db.delete(f); db.commit(); return {"ok": True}

@router.post("/api/v1/public/forms/{slug}/submit", status_code=201)
async def submit_form(slug: str, request: Request, db: Session = Depends(get_db)):
    form = db.query(LeadForm).filter_by(slug=slug, is_active=True).first()
    if not form: raise HTTPException(404, "Form not found")
    rate_limit(f"form:{slug}:{request.client.host if request.client else 'unknown'}")
    try: payload = await request.json()
    except Exception: raise HTTPException(422, "JSON body required")
    if not isinstance(payload, dict): raise HTTPException(422, "JSON object required")
    if payload.get("website_hp"):  # honeypot filled -> silently accept, store nothing
        return {"ok": True, "status": "accepted"}
    allowed = set(PERSON_FIELDS + ["company_name", "message"])
    data = {k: str(v)[:500] for k, v in payload.items() if k in allowed and v not in (None, "")}
    if not data.get("email") and not data.get("phone"):
        raise HTTPException(422, "Email or phone is required")
    if data.get("email") and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", data["email"]):
        raise HTTPException(422, "Invalid email")
    utm = {k: str(v)[:200] for k, v in payload.items() if k.startswith("utm_")}
    company_name = data.pop("company_name", None); message = data.pop("message", None)
    if company_name:
        comp = db.query(Company).filter_by(business_id=form.business_id, name=company_name).filter(Company.deleted_at.is_(None)).first()
        if not comp: comp = Company(business_id=form.business_id, name=company_name); db.add(comp); db.flush()
        data["company_id"] = comp.id
    data.update({"source": f"form:{form.slug}", "tag_ids": json.loads(form.tag_ids or "[]"),
                 "list_ids": json.loads(form.list_ids or "[]"),
                 "email_status": "pending" if form.double_opt_in else "subscribed",
                 "consent_status": "pending" if form.double_opt_in else "granted",
                 "consent_source": f"form:{form.slug}"})
    # existing contact in this business -> update + timeline instead of error
    existing = None
    if data.get("email"):
        existing = (db.query(ContactBusiness).join(Contact, Contact.id == ContactBusiness.contact_id)
                    .filter(ContactBusiness.business_id == form.business_id, ContactBusiness.deleted_at.is_(None),
                            func.lower(Contact.email) == data["email"].lower()).first())
    if existing:
        cb = existing
        set_tags_lists(db, form.business_id, cb,
                       sorted({t.id for t in tags_of(db, cb.id)} | set(data["tag_ids"])),
                       sorted({l.id for l in lists_of(db, cb.id)} | set(data["list_ids"])))
        event(db, form.business_id, cb.id, None, "form_submitted", f"Form submitted: {form.name}", {"utm": utm, "message": message})
    else:
        cb = create_cb(db, form.business_id, None, data, event_type="form_submitted")
        event(db, form.business_id, cb.id, None, "form_submitted", f"Form submitted: {form.name}", {"utm": utm, "message": message})
    db.flush()
    emit_event(db, form.business_id, "form_submitted",
               {"contact_business_id": cb.id, "form_id": form.id, "payload": {"utm": utm}},
               event_key=f"form_submitted:{form.id}:{cb.id}:{now().isoformat()}")
    db.add(FormSubmission(business_id=form.business_id, form_id=form.id, contact_business_id=cb.id,
                          payload=json.dumps(data), utm=json.dumps(utm),
                          status="pending_confirmation" if form.double_opt_in else "accepted"))
    db.commit()
    return {"ok": True, "status": "pending_confirmation" if form.double_opt_in else "accepted", "contact_id": cb.id}
