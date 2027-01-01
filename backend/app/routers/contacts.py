import csv, io, json, re, time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ..audit import audit
from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..models import (Business, Company, Contact, ContactBusiness, ContactList, ContactListMember,
                      ContactTag, CustomField, CustomFieldValue, FormSubmission, LeadForm,
                      Membership, Note, Segment, Tag, TimelineEvent, User)
from ..permissions import has_permission
from ..automation_service import emit_event
from ..api_service import queue_webhook_event

router = APIRouter(tags=["contacts"])
LIFECYCLES = {"lead","mql","sql","opportunity","customer","churned","partner"}
EMAIL_STATUSES = {"subscribed","unsubscribed","bounced","complained","suppressed","pending"}
FIELD_TYPES = {"text","number","date","dropdown","multi_select","checkbox","url","currency"}
PERSON_FIELDS = ["first_name","last_name","email","phone","whatsapp","job_title","address","city",
                 "country","language","timezone","website","linkedin","avatar_url"]
CB_FIELDS = ["company_id","company_role","lifecycle_stage","lead_score","email_status","consent_status",
             "consent_source","owner_user_id","source","external_id","external_source"]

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
class BulkIn(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=500)
    action: str  # add_tag | remove_tag | add_list | assign_owner | delete
    tag_id: str | None = None
    list_id: str | None = None
    owner_user_id: str | None = None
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

def serialize_cb(db, cb):
    c, comp = cb.contact, cb.company
    biz = db.get(Business, cb.business_id)
    return {
        "id": cb.id, "contact_id": c.id, "business_id": cb.business_id,
        "business_name": biz.name if biz else None,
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
        "tags": [{"id": t.id, "name": t.name, "color": t.color} for t in tags_of(db, cb.id)],
        "lists": [{"id": l.id, "name": l.name} for l in lists_of(db, cb.id)],
        "custom_fields": custom_of(db, cb),
        "deleted_at": cb.deleted_at.isoformat() if cb.deleted_at else None,
        "created_at": cb.created_at.isoformat(), "updated_at": cb.updated_at.isoformat(),
    }

def serialize_company(db, comp):
    count = db.query(func.count(ContactBusiness.id)).filter_by(company_id=comp.id, business_id=comp.business_id).filter(ContactBusiness.deleted_at.is_(None)).scalar()
    biz = db.get(Business, comp.business_id)
    return {"id": comp.id, "business_id": comp.business_id, "business_name": biz.name if biz else None,
            "name": comp.name, "domain": comp.domain, "industry": comp.industry, "size": comp.size,
            "country": comp.country, "city": comp.city, "address": comp.address, "website": comp.website,
            "vat_id": comp.vat_id, "billing_name": comp.billing_name, "billing_email": comp.billing_email,
            "billing_address": comp.billing_address, "owner_user_id": comp.owner_user_id,
            "external_id": comp.external_id, "external_source": comp.external_source,
            "contact_count": count, "created_at": comp.created_at.isoformat()}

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
def contact_query(db, business_ids, search=None, tag_id=None, list_id=None, lifecycle=None, segment_id=None):
    q = (db.query(ContactBusiness).join(Contact, Contact.id == ContactBusiness.contact_id)
         .filter(ContactBusiness.business_id.in_(business_ids), ContactBusiness.deleted_at.is_(None)))
    if search:
        like = f"%{search.lower()}%"
        q = q.filter(or_(func.lower(Contact.first_name).like(like), func.lower(Contact.last_name).like(like),
                         func.lower(Contact.email).like(like), Contact.phone.like(like)))
    if lifecycle: q = q.filter(ContactBusiness.lifecycle_stage == lifecycle)
    if tag_id: q = q.join(ContactTag, ContactTag.contact_business_id == ContactBusiness.id).filter(ContactTag.tag_id == tag_id)
    if list_id: q = q.join(ContactListMember, ContactListMember.contact_business_id == ContactBusiness.id).filter(ContactListMember.list_id == list_id)
    rows = q.order_by(ContactBusiness.created_at.desc()).all()
    if segment_id:
        seg = db.get(Segment, segment_id)
        if not seg or seg.business_id not in business_ids: raise HTTPException(404, "Segment not found")
        rows = [cb for cb in rows if cb.business_id == seg.business_id and segment_match(db, cb, json.loads(seg.rules))]
    return rows

@router.get("/api/v1/contacts")
def list_contacts_all(search: str | None = None, lifecycle: str | None = None,
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    """All-businesses aggregate: only businesses where user has contacts.view."""
    bids = [m.business_id for m in db.query(Membership).filter_by(user_id=user.id).all() if has_permission(m.role, "contacts.view")]
    return [serialize_cb(db, cb) for cb in contact_query(db, bids or ["-"], search, lifecycle=lifecycle)]

@router.get("/api/v1/businesses/{business_id}/contacts")
def list_contacts(business_id: str, search: str | None = None, tag_id: str | None = None,
                  list_id: str | None = None, lifecycle: str | None = None, segment_id: str | None = None,
                  m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    return [serialize_cb(db, cb) for cb in contact_query(db, [business_id], search, tag_id, list_id, lifecycle, segment_id)]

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

@router.post("/api/v1/businesses/{business_id}/contacts/bulk")
def bulk_contacts(business_id: str, body: BulkIn,
                  m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    cbs = [get_cb(db, business_id, i) for i in body.ids]
    if body.action == "add_tag" and body.tag_id:
        tag = db.query(Tag).filter_by(id=body.tag_id, business_id=business_id).first()
        if not tag: raise HTTPException(422, "Tag not found")
        for cb in cbs:
            if not db.query(ContactTag).filter_by(contact_business_id=cb.id, tag_id=tag.id).first():
                db.add(ContactTag(business_id=business_id, contact_business_id=cb.id, tag_id=tag.id)); db.flush()
                event(db, business_id, cb.id, m.user_id, "tag_added", f"Tag added: {tag.name}")
                emit_event(db, business_id, "tag_added",
                           {"contact_business_id": cb.id, "tag_id": tag.id, "tag_name": tag.name},
                           event_key=f"tag_added:{cb.id}:{tag.id}:{now().isoformat()}", actor_id=m.user_id)
    elif body.action == "remove_tag" and body.tag_id:
        for cb in cbs: db.query(ContactTag).filter_by(contact_business_id=cb.id, tag_id=body.tag_id).delete()
    elif body.action == "add_list" and body.list_id:
        lst = db.query(ContactList).filter_by(id=body.list_id, business_id=business_id).first()
        if not lst: raise HTTPException(422, "List not found")
        for cb in cbs:
            if not db.query(ContactListMember).filter_by(contact_business_id=cb.id, list_id=lst.id).first():
                db.add(ContactListMember(business_id=business_id, contact_business_id=cb.id, list_id=lst.id)); db.flush()
                emit_event(db, business_id, "list_added",
                           {"contact_business_id": cb.id, "list_id": lst.id},
                           event_key=f"list_added:{cb.id}:{lst.id}:{now().isoformat()}", actor_id=m.user_id)
    elif body.action == "assign_owner":
        check_owner(db, business_id, body.owner_user_id)
        for cb in cbs: cb.owner_user_id = body.owner_user_id
    elif body.action == "delete":
        if not has_permission(m.role, "contacts.delete"): raise HTTPException(403, "Missing permission: contacts.delete")
        for cb in cbs:
            cb.deleted_at = now()
            queue_webhook_event(db, business_id, "contact.deleted",
                                {"contact_business_id": cb.id, "external_id": cb.external_id},
                                event_id=f"contact.deleted:{cb.id}:{cb.deleted_at.isoformat()}")
    else:
        raise HTTPException(422, "Unknown bulk action")
    audit(db, business_id=business_id, actor_id=m.user_id, action=f"contact.bulk.{body.action}", entity_type="contact", details={"count": len(cbs)})
    db.commit(); return {"ok": True, "count": len(cbs)}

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
@router.get("/api/v1/companies")
def list_companies_all(user: User = Depends(current_user), db: Session = Depends(get_db)):
    bids = [m.business_id for m in db.query(Membership).filter_by(user_id=user.id).all() if has_permission(m.role, "contacts.view")]
    rows = db.query(Company).filter(Company.business_id.in_(bids or ["-"]), Company.deleted_at.is_(None)).order_by(Company.name).all()
    return [serialize_company(db, c) for c in rows]

@router.get("/api/v1/businesses/{business_id}/companies")
def list_companies(business_id: str, search: str | None = None,
                   m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    q = db.query(Company).filter_by(business_id=business_id).filter(Company.deleted_at.is_(None))
    if search: q = q.filter(func.lower(Company.name).like(f"%{search.lower()}%"))
    return [serialize_company(db, c) for c in q.order_by(Company.name).all()]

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
    cbs = db.query(ContactBusiness).filter_by(business_id=business_id, company_id=company_id).filter(ContactBusiness.deleted_at.is_(None)).all()
    out["contacts"] = [serialize_cb(db, cb) for cb in cbs]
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
def serialize_tag(db, t):
    return {"id": t.id, "name": t.name, "color": t.color,
            "contact_count": db.query(func.count(ContactTag.id)).filter_by(tag_id=t.id).scalar()}

def serialize_list(db, l):
    return {"id": l.id, "name": l.name, "description": l.description,
            "contact_count": db.query(func.count(ContactListMember.id)).filter_by(list_id=l.id).scalar()}

def find_by_name_ci(db, model, business_id, name):
    return (db.query(model).filter_by(business_id=business_id)
            .filter(func.lower(model.name) == name.lower()).first())

@router.get("/api/v1/businesses/{business_id}/tags")
def list_tags(business_id: str, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    rows = db.query(Tag).filter_by(business_id=business_id).order_by(Tag.name).all()
    return [serialize_tag(db, t) for t in rows]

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
    return [serialize_list(db, l) for l in rows]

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
def segment_match(db, cb, rules: dict) -> bool:
    conditions = rules.get("conditions") or []
    if not conditions: return True
    results = []
    tag_ids = {t.id for t in tags_of(db, cb.id)}; list_ids = {l.id for l in lists_of(db, cb.id)}
    for cond in conditions:
        field, op, value = cond.get("field"), cond.get("op", "eq"), cond.get("value")
        actual = {"lifecycle_stage": cb.lifecycle_stage, "email_status": cb.email_status,
                  "lead_score": cb.lead_score, "source": cb.source, "owner_user_id": cb.owner_user_id,
                  "country": cb.contact.country, "city": cb.contact.city, "language": cb.contact.language,
                  "company_id": cb.company_id}.get(field)
        if field == "tag_id": results.append(value in tag_ids)
        elif field == "list_id": results.append(value in list_ids)
        elif op == "eq": results.append(str(actual) == str(value))
        elif op == "neq": results.append(str(actual) != str(value))
        elif op == "contains": results.append(value is not None and str(value).lower() in str(actual or "").lower())
        elif op == "gte":
            try: results.append(float(actual or 0) >= float(value))
            except (TypeError, ValueError): results.append(False)
        elif op == "lte":
            try: results.append(float(actual or 0) <= float(value))
            except (TypeError, ValueError): results.append(False)
        elif op == "in": results.append(str(actual) in [str(v) for v in (value or [])])
        else: results.append(False)
    return all(results) if rules.get("match", "all") == "all" else any(results)

def segment_contacts(db, business_id, rules):
    rows = db.query(ContactBusiness).filter_by(business_id=business_id).filter(ContactBusiness.deleted_at.is_(None)).all()
    return [cb for cb in rows if segment_match(db, cb, rules)]

@router.get("/api/v1/businesses/{business_id}/segments")
def list_segments(business_id: str, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    out = []
    for s in db.query(Segment).filter_by(business_id=business_id).order_by(Segment.name).all():
        rules = json.loads(s.rules)
        out.append({"id": s.id, "name": s.name, "rules": rules, "contact_count": len(segment_contacts(db, business_id, rules))})
    return out

@router.post("/api/v1/businesses/{business_id}/segments", status_code=201)
def create_segment(business_id: str, body: SegmentIn, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    if db.query(Segment).filter_by(business_id=business_id, name=body.name).first(): raise HTTPException(409, "Segment already exists")
    s = Segment(business_id=business_id, name=body.name, rules=json.dumps(body.rules)); db.add(s); db.commit(); db.refresh(s)
    return {"id": s.id, "name": s.name, "rules": body.rules, "contact_count": len(segment_contacts(db, business_id, body.rules))}

@router.post("/api/v1/businesses/{business_id}/segments/preview")
def preview_segment(business_id: str, body: SegmentIn, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    rows = segment_contacts(db, business_id, body.rules)
    return {"count": len(rows), "contact_ids": [cb.id for cb in rows[:100]]}

@router.get("/api/v1/businesses/{business_id}/segments/{segment_id}/contacts")
def get_segment_contacts(business_id: str, segment_id: str, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    s = db.query(Segment).filter_by(id=segment_id, business_id=business_id).first()
    if not s: raise HTTPException(404, "Segment not found")
    return [serialize_cb(db, cb) for cb in segment_contacts(db, business_id, json.loads(s.rules))]

@router.delete("/api/v1/businesses/{business_id}/segments/{segment_id}")
def delete_segment(business_id: str, segment_id: str, m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    s = db.query(Segment).filter_by(id=segment_id, business_id=business_id).first()
    if not s: raise HTTPException(404, "Segment not found")
    db.delete(s); db.commit(); return {"ok": True}

# ---------- CSV import / export ----------
EXPORT_COLUMNS = ["first_name","last_name","email","phone","whatsapp","job_title","company_name","company_role",
                  "city","country","language","lifecycle_stage","lead_score","email_status","source","external_id","tags"]
def csv_response(rows, filename):
    buf = io.StringIO(); w = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS); w.writeheader()
    for r in rows: w.writerow({k: r.get(k, "") for k in EXPORT_COLUMNS})
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})
def export_row(db, cb):
    d = serialize_cb(db, cb); d["tags"] = ";".join(t["name"] for t in d["tags"]); return d

@router.get("/api/v1/businesses/{business_id}/contacts-export")
def export_contacts(business_id: str, search: str | None = None, tag_id: str | None = None, lifecycle: str | None = None,
                    m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    rows = contact_query(db, [business_id], search, tag_id, lifecycle=lifecycle)
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.export", entity_type="contact", details={"count": len(rows)})
    db.commit()
    return csv_response([export_row(db, cb) for cb in rows], "contacts.csv")

@router.post("/api/v1/businesses/{business_id}/contacts-export-selected")
def export_selected(business_id: str, body: BulkIn, m: Membership = Depends(require_permission("contacts.view")), db: Session = Depends(get_db)):
    rows = [get_cb(db, business_id, i) for i in body.ids]
    return csv_response([export_row(db, cb) for cb in rows], "contacts-selected.csv")


# FluentCRM export columns vary by version; match common header aliases.
FLUENTCRM_COLUMNS = {
    "first_name": ["first name", "firstname", "first_name"],
    "last_name": ["last name", "lastname", "last_name"],
    "email": ["email", "email address", "e-mail", "subscriber email"],
    "phone": ["phone", "phone number", "mobile", "telephone"],
    "address": ["address", "address line 1", "street address"],
    "city": ["city", "town"],
    "country": ["country"],
    "job_title": ["job title", "title", "position"],
    "company_name": ["company", "company name", "organisation", "organization"],
    "tags": ["tags", "tag"],
    "lists": ["lists", "list", "list name"],
    "email_status": ["status", "email status", "subscriber status"],
    "source": ["source", "signup source"],
    "external_id": ["id", "contact id", "subscriber id", "user id"],
    "lead_score": ["lead score", "score", "points"],
    "language": ["language", "locale"],
    "timezone": ["timezone", "time zone"],
    "website": ["website", "url", "web site"],
}

def fluentcrm_mapping(headers):
    lower = {(h or "").strip().lower(): h for h in headers if h}
    mapping = {}
    for target, aliases in FLUENTCRM_COLUMNS.items():
        for alias in aliases:
            if alias in lower:
                mapping[target] = lower[alias]
                break
    if "first_name" not in mapping and "name" in lower:
        mapping["full_name"] = lower["name"]
    return mapping

@router.post("/api/v1/businesses/{business_id}/contacts/import")
async def import_contacts(business_id: str, file: UploadFile = File(...), mapping: str = Form("{}"),
                          duplicate: str = Form("skip"), tag_ids: str = Form("[]"), list_ids: str = Form("[]"),
                          preset: str = Form(""),
                          m: Membership = Depends(require_permission("contacts.edit")), db: Session = Depends(get_db)):
    if duplicate not in {"skip", "update"}: raise HTTPException(422, "duplicate must be skip or update")
    try:
        mapping_d, tag_list, list_list = json.loads(mapping), json.loads(tag_ids), json.loads(list_ids)
    except json.JSONDecodeError:
        raise HTTPException(422, "mapping/tag_ids/list_ids must be JSON")
    raw = await file.read()
    if len(raw) > 5_000_000: raise HTTPException(413, "CSV too large (max 5 MB)")
    try: text = raw.decode("utf-8-sig")
    except UnicodeDecodeError: raise HTTPException(422, "CSV must be UTF-8")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames: raise HTTPException(422, "CSV has no header row")
    if preset not in {"", "fluentcrm"}: raise HTTPException(422, "Unknown import preset")
    if preset == "fluentcrm" and not mapping_d:
        mapping_d = fluentcrm_mapping(reader.fieldnames)
    allowed = set(PERSON_FIELDS + CB_FIELDS + ["company_name", "tags", "lists", "full_name"])
    created = updated = skipped = 0; errors = []
    for i, row in enumerate(reader, start=2):
        if i > 5002: errors.append("Row limit 5000 reached"); break
        data = {}
        for target, column in mapping_d.items():
            if target in allowed and column in row and row[column] not in (None, ""):
                data[target] = row[column].strip()
        if not mapping_d:  # identity mapping for known columns
            for col in reader.fieldnames:
                if col in allowed and row.get(col): data[col] = row[col].strip()
        if data.get("full_name") and not data.get("first_name"):
            first, _, last = str(data.pop("full_name")).strip().partition(" ")
            data["first_name"] = first
            if last: data.setdefault("last_name", last)
        else:
            data.pop("full_name", None)
        if preset == "fluentcrm":
            status = str(data.get("email_status") or "").strip().lower()
            data["email_status"] = {"subscribed": "subscribed", "unsubscribed": "unsubscribed",
                "bounced": "bounced", "complained": "complained", "pending": "pending",
                "transactional": "subscribed"}.get(status, "subscribed")
            if data.get("external_id"): data.setdefault("external_source", "fluentcrm")
            data.setdefault("source", "fluentcrm_import")
        if data.get("lead_score"):
            try: data["lead_score"] = int(float(data["lead_score"]))
            except ValueError: data.pop("lead_score")
        # company by name/domain
        company_name = data.pop("company_name", None)
        if company_name and not data.get("company_id"):
            comp = db.query(Company).filter_by(business_id=business_id, name=company_name).filter(Company.deleted_at.is_(None)).first()
            if not comp:
                comp = Company(business_id=business_id, name=company_name); db.add(comp); db.flush()
            data["company_id"] = comp.id
        tag_names = [t.strip() for t in re.split(r"[;,]", str(data.pop("tags", ""))) if t.strip()]
        list_names = [t.strip() for t in re.split(r"[;,]", str(data.pop("lists", ""))) if t.strip()]
        row_list_ids = list(list_list)
        for name in list_names:
            lst = db.query(ContactList).filter_by(business_id=business_id, name=name).first()
            if not lst: lst = ContactList(business_id=business_id, name=name); db.add(lst); db.flush()
            row_list_ids.append(lst.id)
        row_tag_ids = list(tag_list)
        for name in tag_names:
            tag = db.query(Tag).filter_by(business_id=business_id, name=name).first()
            if not tag: tag = Tag(business_id=business_id, name=name); db.add(tag); db.flush()
            row_tag_ids.append(tag.id)
        # duplicate detection: external_id, then email, then phone (within this business)
        existing = None
        if data.get("external_id") and data.get("external_source"):
            existing = db.query(ContactBusiness).filter_by(business_id=business_id, external_source=data["external_source"], external_id=data["external_id"]).filter(ContactBusiness.deleted_at.is_(None)).first()
        if not existing and data.get("email"):
            existing = (db.query(ContactBusiness).join(Contact, Contact.id == ContactBusiness.contact_id)
                        .filter(ContactBusiness.business_id == business_id, ContactBusiness.deleted_at.is_(None),
                                func.lower(Contact.email) == data["email"].lower()).first())
        if not existing and data.get("phone"):
            existing = (db.query(ContactBusiness).join(Contact, Contact.id == ContactBusiness.contact_id)
                        .filter(ContactBusiness.business_id == business_id, ContactBusiness.deleted_at.is_(None),
                                Contact.phone == data["phone"]).first())
        try:
            if existing:
                if duplicate == "skip": skipped += 1; continue
                for k in PERSON_FIELDS:
                    if data.get(k): setattr(existing.contact, k, data[k].lower() if k == "email" else data[k])
                for k in CB_FIELDS:
                    if data.get(k) is not None: setattr(existing, k, data[k])
                db.flush(); set_tags_lists(db, business_id, existing,
                    sorted({t.id for t in tags_of(db, existing.id)} | set(row_tag_ids)) if row_tag_ids else None,
                    sorted({l.id for l in lists_of(db, existing.id)} | set(row_list_ids)) if row_list_ids else None)
                event(db, business_id, existing.id, m.user_id, "contact_imported", "Contact updated by CSV import")
                updated += 1
            else:
                data["tag_ids"], data["list_ids"] = row_tag_ids, row_list_ids
                data.setdefault("source", "csv_import")
                create_cb(db, business_id, m.user_id, data, event_type="contact_imported")
                created += 1
        except HTTPException as e:
            errors.append(f"Row {i}: {e.detail}")
    audit(db, business_id=business_id, actor_id=m.user_id, action="contact.import", entity_type="contact",
          details={"created": created, "updated": updated, "skipped": skipped})
    db.commit()
    return {"created": created, "updated": updated, "skipped": skipped, "errors": errors[:50],
            "preset": preset or None, "mapping": mapping_d}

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
