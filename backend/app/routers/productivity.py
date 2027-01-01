"""Phase 13: global search, unified calendar, booking pages, push prefs,
FluentBoards import. All business-scoped + permission-checked; public booking
endpoints are rate-limited and never expose other businesses' data."""
import csv
import hashlib
import io
import json
import re
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..models import (Booking, BookingPage, Business, Company, Contact,
                      ContactBusiness, Conversation, Deal, EmailCampaign,
                      EmailJob, Invoice, Membership, Notification, Pipeline,
                      PipelineStage, Product, Project, PushSubscription,
                      Subscription, Task, TaskAssignee, User, now)
from ..notification_service import (create_notification, get_prefs,
                                    prefs_dict, push_configured)
from ..permissions import has_permission
from .contacts import _like_pattern
from ..project_service import create_task_record

router = APIRouter(tags=["productivity"])


def iso(dt):
    return dt.isoformat() if dt else None


def aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def memberships(db, user, permission=None, business_id=None):
    rows = db.query(Membership).filter_by(user_id=user.id).all()
    if business_id and business_id != "all":
        rows = [m for m in rows if m.business_id == business_id]
        if not rows:
            raise HTTPException(404, "Business not found")
    if permission:
        rows = [m for m in rows if has_permission(m.role, permission)]
    return rows


def biz_names(db, ids):
    return {b.id: b.name for b in db.query(Business).filter(
        Business.id.in_(ids or ["-"])).all()}


# ---------------- global search (Cmd+K) ----------------
@router.get("/api/v1/search")
def global_search(q: str = Query(min_length=1, max_length=120),
                  business_id: str = "all",
                  limit: int = Query(default=6, ge=1, le=20),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    like = _like_pattern(q.strip())
    groups: dict[str, list] = {}

    def scoped(permission):
        return [m.business_id for m in memberships(db, user, permission, business_id)]

    def add(group, bid, names, item_id, title, subtitle, url):
        groups.setdefault(group, []).append({
            "id": item_id, "business_id": bid, "business_name": names.get(bid),
            "title": title, "subtitle": subtitle, "url": url})

    ids = scoped("contacts.view"); names = biz_names(db, ids)
    if ids:
        rows = (db.query(ContactBusiness).join(Contact, Contact.id == ContactBusiness.contact_id)
                .options(joinedload(ContactBusiness.contact))
                .filter(ContactBusiness.business_id.in_(ids),
                        ContactBusiness.deleted_at.is_(None),
                        or_(func.lower(Contact.first_name).like(like, escape="\\"),
                            func.lower(Contact.last_name).like(like, escape="\\"),
                            func.lower(Contact.email).like(like, escape="\\"),
                            Contact.phone.like(f"%{q.strip()}%")))
                .limit(limit).all())
        for cb in rows:
            c = cb.contact
            add("contacts", cb.business_id, names, cb.id,
                f"{c.first_name} {c.last_name}".strip() or c.email or "(no name)",
                c.email or c.phone or cb.lifecycle_stage,
                f"/contacts/{cb.business_id}/{cb.id}")
        for comp in (db.query(Company).filter(
                Company.business_id.in_(ids), Company.deleted_at.is_(None),
                or_(func.lower(Company.name).like(like, escape="\\"),
                    func.lower(Company.domain).like(like, escape="\\"))).limit(limit).all()):
            add("companies", comp.business_id, names, comp.id, comp.name,
                comp.domain or comp.industry or "",
                f"/companies/{comp.business_id}/{comp.id}")

    ids = scoped("deals.view"); names = biz_names(db, ids)
    if ids:
        for d in (db.query(Deal).filter(
                Deal.business_id.in_(ids), Deal.deleted_at.is_(None),
                or_(func.lower(Deal.title).like(like, escape="\\"),
                    func.lower(Deal.description).like(like, escape="\\"))).limit(limit).all()):
            add("deals", d.business_id, names, d.id, d.title,
                f"{d.status} · {d.currency}", f"/pipeline?deal_id={d.id}")

    ids = scoped("projects.view"); names = biz_names(db, ids)
    if ids:
        for p in (db.query(Project).filter(
                Project.business_id.in_(ids), Project.deleted_at.is_(None),
                func.lower(Project.name).like(like, escape="\\")).limit(limit).all()):
            add("projects", p.business_id, names, p.id, p.name, p.status, "/projects")
        for t in (db.query(Task).filter(
                Task.business_id.in_(ids), Task.deleted_at.is_(None),
                func.lower(Task.title).like(like, escape="\\")).limit(limit).all()):
            add("tasks", t.business_id, names, t.id, t.title,
                f"{t.status} · {t.priority}", "/projects")

    ids = scoped("inbox.view"); names = biz_names(db, ids)
    if ids:
        for c in (db.query(Conversation).filter(
                Conversation.business_id.in_(ids), Conversation.deleted_at.is_(None),
                or_(func.lower(Conversation.subject).like(like, escape="\\"),
                    func.lower(Conversation.participant_email).like(like, escape="\\"),
                    func.lower(Conversation.participant_name).like(like, escape="\\")))
                .limit(limit).all()):
            add("conversations", c.business_id, names, c.id,
                c.subject or "(no subject)",
                c.participant_email or c.classification,
                f"/inbox?conversation_id={c.id}")

    ids = scoped("products.view"); names = biz_names(db, ids)
    if ids:
        for p in (db.query(Product).filter(
                Product.business_id.in_(ids), Product.deleted_at.is_(None),
                func.lower(Product.name).like(like, escape="\\")).limit(limit).all()):
            add("products", p.business_id, names, p.id, p.name,
                f"{p.pricing_model} · {p.currency}", "/products")

    ids = scoped("finance.view"); names = biz_names(db, ids)
    if ids:
        for inv in (db.query(Invoice).filter(
                Invoice.business_id.in_(ids), Invoice.deleted_at.is_(None),
                func.lower(Invoice.number).like(like, escape="\\")).limit(limit).all()):
            add("invoices", inv.business_id, names, inv.id, inv.number,
                f"{inv.status} · {inv.currency}", "/finance")

    return {"query": q, "groups": groups,
            "total": sum(len(v) for v in groups.values())}


# ---------------- unified calendar ----------------
@router.get("/api/v1/calendar")
def unified_calendar(date_from: str, date_to: str, business_id: str = "all",
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        start, end = aware(datetime.fromisoformat(date_from)), aware(datetime.fromisoformat(date_to))
    except ValueError:
        raise HTTPException(422, "date_from/date_to must be ISO dates")
    if end <= start or (end - start).days > 366:
        raise HTTPException(422, "Invalid date range (max 366 days)")
    events = []

    def add(kind, bid, names, item_id, title, starts, ends, url, status=None):
        if starts and start <= aware(starts) < end:
            events.append({"id": f"{kind}:{item_id}", "kind": kind,
                           "business_id": bid, "business_name": names.get(bid),
                           "title": title, "starts_at": iso(aware(starts)),
                           "ends_at": iso(aware(ends)) if ends else None,
                           "url": url, "status": status})

    ids = [m.business_id for m in memberships(db, user, "projects.view", business_id)]
    names = biz_names(db, ids)
    if ids:
        for t in db.query(Task).filter(Task.business_id.in_(ids),
                                       Task.deleted_at.is_(None),
                                       Task.due_at.isnot(None),
                                       Task.due_at >= start, Task.due_at < end).all():
            add("task", t.business_id, names, t.id, t.title, t.due_at, None,
                "/projects", t.status)
        for b in db.query(Booking).filter(Booking.business_id.in_(ids),
                                          Booking.status == "booked",
                                          Booking.starts_at >= start,
                                          Booking.starts_at < end).all():
            add("booking", b.business_id, names, b.id,
                f"Meeting: {b.invitee_name}", b.starts_at, b.ends_at,
                "/calendar", b.status)

    ids = [m.business_id for m in memberships(db, user, "deals.view", business_id)]
    names = biz_names(db, ids)
    if ids:
        for d in db.query(Deal).filter(Deal.business_id.in_(ids),
                                       Deal.deleted_at.is_(None),
                                       Deal.status == "open").all():
            add("deal_next_action", d.business_id, names, d.id,
                f"Next: {d.next_action or d.title}", d.next_action_date, None,
                f"/pipeline?deal_id={d.id}", d.status)
            add("deal_close", d.business_id, names, d.id,
                f"Close: {d.title}", d.expected_close_date, None,
                f"/pipeline?deal_id={d.id}", d.status)

    ids = [m.business_id for m in memberships(db, user, "finance.view", business_id)]
    names = biz_names(db, ids)
    if ids:
        for s in db.query(Subscription).filter(
                Subscription.business_id.in_(ids),
                Subscription.deleted_at.is_(None)).all():
            add("trial_ending", s.business_id, names, s.id,
                f"Trial ends: {s.name}", s.trial_end_at, None, "/finance", s.status)
            add("renewal", s.business_id, names, s.id,
                f"Renewal: {s.name}", s.next_billing_at, None, "/finance", s.status)

    ids = [m.business_id for m in memberships(db, user, "email.view", business_id)]
    names = biz_names(db, ids)
    if ids:
        for c in db.query(EmailCampaign).filter(
                EmailCampaign.business_id.in_(ids),
                EmailCampaign.deleted_at.is_(None),
                EmailCampaign.scheduled_at.isnot(None)).all():
            add("campaign", c.business_id, names, c.id,
                f"Campaign: {c.name}", c.scheduled_at, None, "/email", c.status)
        for j in db.query(EmailJob).filter(
                EmailJob.business_id.in_(ids), EmailJob.status == "pending",
                EmailJob.run_at >= start, EmailJob.run_at < end).limit(200).all():
            add("scheduled_email", j.business_id, names, j.id,
                f"Scheduled email ({j.job_type})", j.run_at, None, "/email", j.status)

    events.sort(key=lambda e: e["starts_at"])
    return {"events": events, "count": len(events)}


# ---------------- notification preferences + push ----------------
class PrefsIn(BaseModel):
    push_enabled: bool | None = None
    replies: bool | None = None
    tasks_due: bool | None = None
    payment_failed: bool | None = None
    trial_ending: bool | None = None
    mentions: bool | None = None
    email_digest: str | None = Field(default=None, pattern=r"^(off|daily|weekly)$")


@router.get("/api/v1/notifications/preferences")
def get_preferences(user: User = Depends(current_user), db: Session = Depends(get_db)):
    prefs = get_prefs(db, user.id)
    db.commit()
    return {"preferences": prefs_dict(prefs),
            "push_configured": push_configured(),
            "vapid_public_key": get_settings().vapid_public_key or None,
            "subscriptions": db.query(PushSubscription).filter_by(user_id=user.id).count()}


@router.patch("/api/v1/notifications/preferences")
def patch_preferences(body: PrefsIn, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    prefs = get_prefs(db, user.id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(prefs, k, v)
    db.commit()
    return {"preferences": prefs_dict(prefs)}


class PushSubIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)
    keys: dict
    user_agent: str | None = Field(default=None, max_length=400)


@router.post("/api/v1/notifications/push-subscriptions", status_code=201)
def subscribe_push(body: PushSubIn, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    p256dh, auth = body.keys.get("p256dh"), body.keys.get("auth")
    if not p256dh or not auth:
        raise HTTPException(422, "keys.p256dh and keys.auth are required")
    if not body.endpoint.startswith("https://"):
        raise HTTPException(422, "Push endpoint must be https")
    sub = db.query(PushSubscription).filter_by(endpoint=body.endpoint).first()
    if sub and sub.user_id != user.id:
        raise HTTPException(409, "Endpoint already registered to another user")
    if not sub:
        sub = PushSubscription(user_id=user.id, endpoint=body.endpoint,
                               p256dh=str(p256dh), auth_key=str(auth))
        db.add(sub)
    sub.p256dh, sub.auth_key = str(p256dh), str(auth)
    sub.user_agent, sub.failure_count, sub.last_seen_at = body.user_agent, 0, now()
    db.commit()
    return {"id": sub.id, "configured": push_configured()}


@router.delete("/api/v1/notifications/push-subscriptions")
def unsubscribe_push(endpoint: str, user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    sub = db.query(PushSubscription).filter_by(
        endpoint=endpoint, user_id=user.id).first()
    if sub:
        db.delete(sub); db.commit()
    return {"ok": True}


@router.post("/api/v1/notifications/test-push")
def test_push(user: User = Depends(current_user), db: Session = Depends(get_db)):
    from ..notification_service import send_push
    result = send_push(db, user.id, "SellWithMI CRM",
                       "Push notifications are working.", "/")
    db.commit()
    if not result["configured"]:
        raise HTTPException(503, "Push not configured: set VAPID_PUBLIC_KEY and "
                                 "VAPID_PRIVATE_KEY in backend .env")
    return result


# ---------------- booking pages ----------------
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class BookingPageIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    duration_minutes: int = Field(default=30, ge=5, le=480)
    buffer_minutes: int = Field(default=0, ge=0, le=240)
    timezone: str = Field(default="Europe/Budapest", max_length=64)
    availability: list[dict] = Field(default_factory=list, max_length=21)
    pipeline_id: str | None = None
    stage_id: str | None = None
    create_deal: bool = True
    is_active: bool = True


def validate_booking_page(db, business_id, body: BookingPageIn):
    if not SLUG_RE.match(body.slug):
        raise HTTPException(422, "Slug must be lowercase letters, numbers and hyphens")
    try:
        ZoneInfo(body.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, f"Unknown timezone: {body.timezone}")
    for w in body.availability:
        try:
            weekday = int(w["weekday"])
            datetime.strptime(w["start"], "%H:%M"); datetime.strptime(w["end"], "%H:%M")
        except (KeyError, TypeError, ValueError):
            raise HTTPException(422, "Availability windows need weekday, start HH:MM, end HH:MM")
        if not 0 <= weekday <= 6 or w["start"] >= w["end"]:
            raise HTTPException(422, "Invalid availability window")
    if body.pipeline_id:
        p = db.query(Pipeline).filter_by(id=body.pipeline_id, business_id=business_id).first()
        if not p or p.deleted_at:
            raise HTTPException(422, "Pipeline not found in this business")
        if body.stage_id and not db.query(PipelineStage).filter_by(
                id=body.stage_id, pipeline_id=p.id, business_id=business_id).first():
            raise HTTPException(422, "Stage not found in this pipeline")


def booking_page_dict(p: BookingPage, public=False):
    d = {"id": p.id, "business_id": p.business_id, "owner_user_id": p.owner_user_id,
         "slug": p.slug, "title": p.title, "description": p.description,
         "duration_minutes": p.duration_minutes, "buffer_minutes": p.buffer_minutes,
         "timezone": p.timezone, "availability": json.loads(p.availability or "[]"),
         "is_active": p.is_active, "url": f"/book/{p.slug}"}
    if not public:
        d.update({"pipeline_id": p.pipeline_id, "stage_id": p.stage_id,
                  "create_deal": p.create_deal})
    return d


@router.get("/api/v1/businesses/{business_id}/booking-pages")
def list_booking_pages(business_id: str,
                       m: Membership = Depends(require_permission("booking.manage")),
                       db: Session = Depends(get_db)):
    rows = (db.query(BookingPage).filter_by(business_id=business_id)
            .filter(BookingPage.deleted_at.is_(None))
            .order_by(BookingPage.created_at.desc()).all())
    return [booking_page_dict(p) for p in rows]


@router.post("/api/v1/businesses/{business_id}/booking-pages", status_code=201)
def create_booking_page(business_id: str, body: BookingPageIn,
                        m: Membership = Depends(require_permission("booking.manage")),
                        user: User = Depends(current_user), db: Session = Depends(get_db)):
    validate_booking_page(db, business_id, body)
    if db.query(BookingPage).filter_by(slug=body.slug).first():
        raise HTTPException(409, "Booking slug already taken")
    page = BookingPage(business_id=business_id, owner_user_id=user.id,
                       availability=json.dumps(body.availability),
                       **body.model_dump(exclude={"availability"}))
    db.add(page); db.commit(); db.refresh(page)
    return booking_page_dict(page)


@router.patch("/api/v1/businesses/{business_id}/booking-pages/{page_id}")
def patch_booking_page(business_id: str, page_id: str, body: BookingPageIn,
                       m: Membership = Depends(require_permission("booking.manage")),
                       db: Session = Depends(get_db)):
    page = db.query(BookingPage).filter_by(id=page_id, business_id=business_id).first()
    if not page or page.deleted_at:
        raise HTTPException(404, "Booking page not found")
    validate_booking_page(db, business_id, body)
    clash = db.query(BookingPage).filter_by(slug=body.slug).first()
    if clash and clash.id != page.id:
        raise HTTPException(409, "Booking slug already taken")
    for k, v in body.model_dump(exclude={"availability"}).items():
        setattr(page, k, v)
    page.availability = json.dumps(body.availability)
    db.commit()
    return booking_page_dict(page)


@router.delete("/api/v1/businesses/{business_id}/booking-pages/{page_id}")
def delete_booking_page(business_id: str, page_id: str,
                        m: Membership = Depends(require_permission("booking.manage")),
                        db: Session = Depends(get_db)):
    page = db.query(BookingPage).filter_by(id=page_id, business_id=business_id).first()
    if not page or page.deleted_at:
        raise HTTPException(404, "Booking page not found")
    page.deleted_at = now(); page.is_active = False
    db.commit()
    return {"ok": True}


@router.get("/api/v1/businesses/{business_id}/bookings")
def list_bookings(business_id: str,
                  m: Membership = Depends(require_permission("booking.manage")),
                  db: Session = Depends(get_db)):
    rows = (db.query(Booking).filter_by(business_id=business_id)
            .order_by(Booking.starts_at.desc()).limit(200).all())
    return [booking_dict(b) for b in rows]


def booking_dict(b: Booking, manage_token=None):
    d = {"id": b.id, "business_id": b.business_id, "booking_page_id": b.booking_page_id,
         "invitee_name": b.invitee_name, "invitee_email": b.invitee_email,
         "starts_at": iso(aware(b.starts_at)), "ends_at": iso(aware(b.ends_at)),
         "timezone": b.timezone, "status": b.status, "notes": b.notes,
         "contact_business_id": b.contact_business_id, "deal_id": b.deal_id,
         "task_id": b.task_id}
    if manage_token:
        d["manage_token"] = manage_token
        d["manage_url"] = f"/book/manage/{manage_token}"
    return d


def get_public_page(db, slug):
    page = db.query(BookingPage).filter_by(slug=slug).first()
    if not page or page.deleted_at or not page.is_active:
        raise HTTPException(404, "Booking page not found")
    return page


def slot_starts(db, page: BookingPage, days: int = 14):
    """Available slot start datetimes (UTC) for the next `days` days."""
    tz = ZoneInfo(page.timezone)
    windows = json.loads(page.availability or "[]")
    step = timedelta(minutes=page.duration_minutes + page.buffer_minutes)
    duration = timedelta(minutes=page.duration_minutes)
    horizon = now() + timedelta(days=days)
    taken = [(aware(b.starts_at), aware(b.ends_at)) for b in db.query(Booking).filter(
        Booking.owner_user_id == page.owner_user_id, Booking.status == "booked",
        Booking.starts_at >= now() - timedelta(days=1),
        Booking.starts_at <= horizon).all()]
    slots = []
    today = datetime.now(tz).date()
    for offset in range(days):
        day = today + timedelta(days=offset)
        for w in windows:
            if int(w["weekday"]) != day.weekday():
                continue
            sh, sm = map(int, w["start"].split(":"))
            eh, em = map(int, w["end"].split(":"))
            cursor = datetime(day.year, day.month, day.day, sh, sm, tzinfo=tz)
            window_end = datetime(day.year, day.month, day.day, eh, em, tzinfo=tz)
            while cursor + duration <= window_end:
                start_utc = cursor.astimezone(timezone.utc)
                end_utc = start_utc + duration
                if start_utc > now() and not any(
                        start_utc < t_end and end_utc > t_start
                        for t_start, t_end in taken):
                    slots.append(start_utc)
                cursor += step
    return sorted(slots)


@router.get("/api/v1/public/booking/{slug}")
def public_booking_page(slug: str, db: Session = Depends(get_db)):
    page = get_public_page(db, slug)
    biz = db.get(Business, page.business_id)
    owner = db.get(User, page.owner_user_id)
    return {**booking_page_dict(page, public=True),
            "business_name": biz.name if biz else None,
            "owner_name": owner.name if owner else None,
            "slots": [iso(s) for s in slot_starts(db, page)]}


class BookIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    starts_at: datetime
    notes: str | None = Field(default=None, max_length=2000)
    website: str | None = Field(default=None, max_length=200)  # honeypot


_booking_hits: dict[str, list[float]] = defaultdict(list)


def rate_limit(key: str, limit: int = 10, window: int = 60):
    t = time.time()
    hits = [h for h in _booking_hits[key] if t - h < window]
    if len(hits) >= limit:
        raise HTTPException(429, "Too many booking attempts, try again later")
    hits.append(t); _booking_hits[key] = hits


def assert_slot_free(db, page, starts_at, exclude_booking_id=None):
    starts_at = aware(starts_at)
    if starts_at not in slot_starts(db, page, days=60):
        # Outside availability (or taken): distinguish for a clear message.
        ends_at = starts_at + timedelta(minutes=page.duration_minutes)
        clash = (db.query(Booking).filter(
            Booking.owner_user_id == page.owner_user_id, Booking.status == "booked",
            Booking.starts_at < ends_at, Booking.ends_at > starts_at)
            .filter(Booking.id != (exclude_booking_id or "")).first())
        if clash:
            raise HTTPException(409, "That time was just booked. Pick another slot.")
        raise HTTPException(422, "That time is outside the available booking slots")
    return starts_at


@router.post("/api/v1/public/booking/{slug}", status_code=201)
def create_booking(slug: str, body: BookIn, request: Request,
                   db: Session = Depends(get_db)):
    rate_limit(f"{slug}:{request.client.host if request.client else 'unknown'}")
    if body.website:  # honeypot: pretend success, create nothing
        return {"ok": True, "status": "booked"}
    page = get_public_page(db, slug)
    starts_at = assert_slot_free(db, page, body.starts_at)
    ends_at = starts_at + timedelta(minutes=page.duration_minutes)
    # Contact (find or create in this business only)
    from .contacts import create_cb
    email = str(body.email).lower()
    cb = (db.query(ContactBusiness).join(Contact, Contact.id == ContactBusiness.contact_id)
          .filter(ContactBusiness.business_id == page.business_id,
                  ContactBusiness.deleted_at.is_(None),
                  func.lower(Contact.email) == email).first())
    if not cb:
        first, _, last = body.name.strip().partition(" ")
        cb = create_cb(db, page.business_id, page.owner_user_id, {
            "first_name": first, "last_name": last, "email": email,
            "lifecycle_stage": "lead", "source": "booking",
            "owner_user_id": page.owner_user_id,
            "consent_status": "granted", "consent_source": "booking"},
            event_type="booking_created")
    deal = None
    if page.create_deal:
        pipeline = None
        if page.pipeline_id:
            pipeline = db.query(Pipeline).filter_by(
                id=page.pipeline_id, business_id=page.business_id).first()
        if not pipeline:
            pipeline = (db.query(Pipeline).filter_by(
                business_id=page.business_id, is_default=True)
                .filter(Pipeline.deleted_at.is_(None)).first()
                or db.query(Pipeline).filter_by(business_id=page.business_id)
                .filter(Pipeline.deleted_at.is_(None)).first())
        if pipeline and pipeline.stages:
            stage = next((s for s in pipeline.stages if s.id == page.stage_id),
                         next((s for s in pipeline.stages
                               if not s.is_won and not s.is_lost), pipeline.stages[0]))
            from ..models import DealStageHistory, TimelineEvent
            deal = Deal(business_id=page.business_id, pipeline_id=pipeline.id,
                        stage_id=stage.id, contact_business_id=cb.id,
                        owner_user_id=page.owner_user_id,
                        title=f"Meeting: {body.name}", source="booking",
                        probability=stage.probability,
                        next_action=f"Meeting {starts_at.date().isoformat()}",
                        next_action_date=starts_at, stage_entered_at=now())
            db.add(deal); db.flush()
            db.add(DealStageHistory(business_id=page.business_id, deal_id=deal.id,
                                    pipeline_id=pipeline.id, to_stage_id=stage.id,
                                    to_stage_name=stage.name,
                                    actor_user_id=page.owner_user_id,
                                    note="Deal created from booking"))
            db.add(TimelineEvent(business_id=page.business_id,
                                 contact_business_id=cb.id,
                                 actor_user_id=page.owner_user_id,
                                 event_type="booking_created",
                                 title=f"Booked: {page.title}"))
    task = create_task_record(
        db, page.business_id, title=f"Meeting with {body.name}",
        actor_id=page.owner_user_id, contact_business_id=cb.id,
        deal_id=deal.id if deal else None, due_at=starts_at,
        description=body.notes, assignee_ids=[page.owner_user_id],
        source="booking", priority="high")
    token = secrets.token_urlsafe(32)
    booking = Booking(
        business_id=page.business_id, booking_page_id=page.id,
        owner_user_id=page.owner_user_id, contact_business_id=cb.id,
        deal_id=deal.id if deal else None, task_id=task.id,
        invitee_name=body.name, invitee_email=email, starts_at=starts_at,
        ends_at=ends_at, timezone=page.timezone, notes=body.notes,
        manage_token_hash=hashlib.sha256(token.encode()).hexdigest())
    db.add(booking); db.flush()
    create_notification(
        db, business_id=page.business_id, user_id=page.owner_user_id,
        notification_type="booking_created",
        title=f"New booking: {body.name}",
        body=f"{page.title} at {starts_at.isoformat()}",
        entity_type="booking", entity_id=booking.id, link_url="/calendar")
    from ..automation_service import emit_event
    emit_event(db, page.business_id, "booking_created",
               {"contact_business_id": cb.id,
                "deal_id": deal.id if deal else None, "booking_id": booking.id},
               event_key=f"booking_created:{booking.id}",
               actor_id=page.owner_user_id)
    db.commit(); db.refresh(booking)
    return booking_dict(booking, manage_token=token)


def booking_by_token(db, token: str) -> Booking:
    digest = hashlib.sha256(token.encode()).hexdigest()
    booking = db.query(Booking).filter_by(manage_token_hash=digest).first()
    if not booking:
        raise HTTPException(404, "Booking not found")
    return booking


@router.get("/api/v1/public/booking-manage/{token}")
def manage_booking(token: str, db: Session = Depends(get_db)):
    booking = booking_by_token(db, token)
    page = db.get(BookingPage, booking.booking_page_id)
    return {**booking_dict(booking),
            "page_title": page.title if page else None,
            "slots": [iso(s) for s in slot_starts(db, page)] if page else []}


@router.post("/api/v1/public/booking-manage/{token}/cancel")
def cancel_booking(token: str, db: Session = Depends(get_db)):
    booking = booking_by_token(db, token)
    if booking.status != "cancelled":
        booking.status = "cancelled"
        if booking.task_id:
            task = db.get(Task, booking.task_id)
            if task and task.status != "done":
                task.status = "cancelled"
        create_notification(
            db, business_id=booking.business_id, user_id=booking.owner_user_id,
            notification_type="booking_cancelled",
            title=f"Booking cancelled: {booking.invitee_name}",
            entity_type="booking", entity_id=booking.id, link_url="/calendar")
        db.commit()
    return booking_dict(booking)


class RescheduleIn(BaseModel):
    starts_at: datetime


@router.post("/api/v1/public/booking-manage/{token}/reschedule")
def reschedule_booking(token: str, body: RescheduleIn, db: Session = Depends(get_db)):
    booking = booking_by_token(db, token)
    if booking.status == "cancelled":
        raise HTTPException(422, "Cancelled bookings cannot be rescheduled")
    page = db.get(BookingPage, booking.booking_page_id)
    if not page or page.deleted_at:
        raise HTTPException(404, "Booking page not found")
    starts_at = assert_slot_free(db, page, body.starts_at,
                                 exclude_booking_id=booking.id)
    booking.starts_at = starts_at
    booking.ends_at = starts_at + timedelta(minutes=page.duration_minutes)
    if booking.task_id:
        task = db.get(Task, booking.task_id)
        if task:
            task.due_at = starts_at
    create_notification(
        db, business_id=booking.business_id, user_id=booking.owner_user_id,
        notification_type="booking_rescheduled",
        title=f"Booking rescheduled: {booking.invitee_name}",
        body=f"New time {starts_at.isoformat()}",
        entity_type="booking", entity_id=booking.id, link_url="/calendar")
    db.commit()
    return booking_dict(booking)


# ---------------- FluentBoards CSV import ----------------
FLUENT_BOARD_COLUMNS = {
    "title": ["title", "task title", "name", "task name"],
    "description": ["description", "desc", "details"],
    "stage": ["stage", "list", "status", "column", "board stage"],
    "board": ["board", "project", "board name", "project name"],
    "assignee": ["assignee", "assignees", "assigned to", "member", "members"],
    "due": ["due date", "due", "deadline", "due_at"],
    "priority": ["priority"],
    "labels": ["labels", "label", "tags"],
}


def fluent_board_mapping(headers: list[str]) -> dict:
    lower = {h.strip().lower(): h for h in headers if h}
    mapping = {}
    for target, aliases in FLUENT_BOARD_COLUMNS.items():
        for alias in aliases:
            if alias in lower:
                mapping[target] = lower[alias]
                break
    return mapping


def parse_due(value: str):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
                "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        return aware(datetime.fromisoformat(value.strip()))
    except ValueError:
        return None


@router.post("/api/v1/businesses/{business_id}/projects/import/fluentboards")
async def import_fluentboards(business_id: str, file: UploadFile = File(...),
                              project_name: str = Form(""),
                              m: Membership = Depends(require_permission("projects.edit")),
                              user: User = Depends(current_user),
                              db: Session = Depends(get_db)):
    raw = await file.read()
    if len(raw) > 5_000_000:
        raise HTTPException(413, "CSV too large (max 5 MB)")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(422, "CSV must be UTF-8")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise HTTPException(422, "CSV has no header row")
    mapping = fluent_board_mapping(reader.fieldnames)
    if "title" not in mapping:
        raise HTTPException(422, "No task title column found (expected Title/Task Title/Name)")
    members = {u.email.lower(): u.id for u in db.query(User).join(
        Membership, Membership.user_id == User.id).filter(
        Membership.business_id == business_id).all()}
    from ..models import ProjectStage
    projects: dict[str, Project] = {}
    stages: dict[tuple, ProjectStage] = {}
    created = skipped = 0
    errors: list[str] = []

    def get_project(name: str) -> Project:
        if name not in projects:
            proj = (db.query(Project).filter_by(business_id=business_id, name=name)
                    .filter(Project.deleted_at.is_(None)).first())
            if not proj:
                proj = Project(business_id=business_id, name=name, status="active",
                               owner_user_id=user.id, source="fluentboards_import",
                               created_by_user_id=user.id)
                db.add(proj); db.flush()
            projects[name] = proj
        return projects[name]

    def get_stage(proj: Project, name: str) -> ProjectStage:
        key = (proj.id, name.lower())
        if key not in stages:
            stage = (db.query(ProjectStage).filter_by(project_id=proj.id)
                     .filter(func.lower(ProjectStage.name) == name.lower()).first())
            if not stage:
                count = db.query(ProjectStage).filter_by(project_id=proj.id).count()
                stage = ProjectStage(
                    business_id=business_id, project_id=proj.id, name=name[:160],
                    sort_order=count,
                    is_done=name.lower() in {"done", "completed", "complete", "closed"})
                db.add(stage); db.flush()
            stages[key] = stage
        return stages[key]

    for i, row in enumerate(reader, start=2):
        if i > 5002:
            errors.append("Row limit 5000 reached"); break
        title = (row.get(mapping["title"]) or "").strip()
        if not title:
            skipped += 1; continue
        board_name = (project_name.strip()
                      or (row.get(mapping.get("board", "")) or "").strip()
                      or "FluentBoards import")
        proj = get_project(board_name[:240])
        stage_name = (row.get(mapping.get("stage", "")) or "").strip() or "To Do"
        stage = get_stage(proj, stage_name)
        due = parse_due(row[mapping["due"]]) if mapping.get("due") and row.get(mapping["due"]) else None
        duplicate = (db.query(Task).filter_by(
            business_id=business_id, project_id=proj.id, title=title[:300],
            source="fluentboards_import")
            .filter(Task.deleted_at.is_(None)).first())
        if duplicate:
            skipped += 1; continue
        assignees = []
        if mapping.get("assignee") and row.get(mapping["assignee"]):
            for email in re.split(r"[;,]", row[mapping["assignee"]]):
                uid_ = members.get(email.strip().lower())
                if uid_:
                    assignees.append(uid_)
        priority = (row.get(mapping.get("priority", "")) or "normal").strip().lower()
        if priority not in {"low", "normal", "high", "urgent"}:
            priority = "high" if priority in {"critical", "highest"} else "normal"
        labels = [x.strip() for x in re.split(
            r"[;,]", row.get(mapping.get("labels", "")) or "") if x.strip()]
        task = create_task_record(
            db, business_id, title=title, actor_id=user.id, project_id=proj.id,
            stage_id=stage.id,
            description=(row.get(mapping.get("description", "")) or "").strip() or None,
            priority=priority, due_at=due, labels=labels,
            assignee_ids=assignees, source="fluentboards_import",
            status="done" if stage.is_done else "open")
        if stage.is_done:
            task.completed_at = now(); task.completed_by_user_id = user.id
        created += 1
    audit(db, business_id=business_id, actor_id=user.id,
          action="project.fluentboards_import", entity_type="project",
          details={"created": created, "skipped": skipped,
                   "projects": list(projects)})
    db.commit()
    return {"created": created, "skipped": skipped, "errors": errors[:50],
            "projects": [{"id": p.id, "name": p.name} for p in projects.values()],
            "mapping": mapping}
