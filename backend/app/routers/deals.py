"""Phase 4: products, pipelines/stages, deals Kanban, exit reasons.

Money is integer minor units + currency; line items snapshot catalog prices.
Every query is business-scoped and permission-checked (BACKEND.md §2).
"""
import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload, selectinload
from collections import defaultdict
from types import SimpleNamespace
from ..audit import audit
from ..db import get_db
from ..deps import current_user, require_permission
from ..models import (Business, Company, ContactBusiness, Deal, DealActivity, DealExit,
                      DealLineItem, DealNote, DealStageHistory, DealTag, ExitReason,
                      Membership, Pipeline, PipelineStage, Product, Tag, TimelineEvent, User)
from .contacts import _like_pattern, check_company, check_owner, event, get_cb
from ..pagination import envelope, page_params, paginate_query
from ..deal_payments import (DealPaymentError, due_minor, normalize_status,
                             paid_minor, paid_minor_map, reverse_deal_payment,
                             set_deal_payment, sync_deal_payment_status)
from ..automation_service import emit_event

router = APIRouter(tags=["deals"])
PRODUCT_TYPES = {"saas_plan", "service", "one_time", "retainer", "hourly", "add_on"}
INTERVALS = {"one_time", "monthly", "yearly", "hourly", "usage"}
EXIT_TYPES = {"lost", "disqualified", "archived", "deleted"}
EXIT_CATEGORIES = {"price", "timing", "no_reply", "competitor", "not_interested",
                   "no_budget", "wrong_fit", "chose_alternative", "no_need",
                   "missing_feature", "trust_concern", "other"}
DEFAULT_EXIT_REASONS = [
    ("Price too high", "price"), ("No budget", "no_budget"), ("No need", "no_need"),
    ("Bad timing", "timing"), ("Chose competitor", "competitor"),
    ("Missing feature", "missing_feature"), ("No reply", "no_reply"),
    ("Wrong fit", "wrong_fit"), ("Trust/concern", "trust_concern"), ("Other", "other"),
]
CURRENCY = Field(default="EUR", min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


# ---------- schemas ----------
class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    product_type: str = "saas_plan"
    pricing_model: str = "monthly"
    price_minor: int = Field(default=0, ge=0, le=10**12)
    currency: str = CURRENCY
    setup_fee_minor: int = Field(default=0, ge=0, le=10**12)
    trial_days: int = Field(default=0, ge=0, le=365)
    vat_rate_bps: int = Field(default=0, ge=0, le=10000)
    is_active: bool = True
    external_price_id: str | None = Field(default=None, max_length=160)
    sort_order: int = 0


class ProductPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    product_type: str | None = None
    pricing_model: str | None = None
    price_minor: int | None = Field(default=None, ge=0, le=10**12)
    currency: str | None = Field(default=None, min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    setup_fee_minor: int | None = Field(default=None, ge=0, le=10**12)
    trial_days: int | None = Field(default=None, ge=0, le=365)
    vat_rate_bps: int | None = Field(default=None, ge=0, le=10000)
    is_active: bool | None = None
    external_price_id: str | None = Field(default=None, max_length=160)
    sort_order: int | None = None


class StageIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    color: str = Field(default="#9CA3AF", pattern=r"^#[0-9A-Fa-f]{6}$")
    probability: int = Field(default=10, ge=0, le=100)
    is_won: bool = False
    is_lost: bool = False
    stale_after_days: int | None = Field(default=None, ge=1, le=3650)


class StagePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    probability: int | None = Field(default=None, ge=0, le=100)
    is_won: bool | None = None
    is_lost: bool | None = None
    stale_after_days: int | None = Field(default=None, ge=1, le=3650)


class PipelineIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    is_default: bool = False
    stages: list[StageIn] = Field(default_factory=list, max_length=50)


class PipelinePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    is_default: bool | None = None
    status: str | None = Field(default=None, pattern=r"^(active|archived)$")


class ReorderIn(BaseModel):
    stage_ids: list[str] = Field(min_length=1, max_length=100)


class ExitReasonIn(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    category: str = "other"
    is_active: bool = True
    sort_order: int = 0


class LineItemIn(BaseModel):
    product_id: str | None = None
    name: str | None = Field(default=None, max_length=240)
    quantity: int = Field(default=1, ge=1, le=100000)
    unit_price_minor: int | None = Field(default=None, ge=0, le=10**12)
    interval: str | None = None
    discount_percent: int = Field(default=0, ge=0, le=100)
    setup_fee_minor: int | None = Field(default=None, ge=0, le=10**12)
    trial_days: int | None = Field(default=None, ge=0, le=365)


class DealIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=10000)
    pipeline_id: str
    stage_id: str | None = None
    contact_business_id: str | None = None
    company_id: str | None = None
    owner_user_id: str | None = None
    currency: str = CURRENCY
    probability: int | None = Field(default=None, ge=0, le=100)
    expected_close_date: datetime | None = None
    source: str | None = Field(default=None, max_length=120)
    next_action: str | None = Field(default=None, max_length=300)
    next_action_date: datetime | None = None
    tag_ids: list[str] = Field(default_factory=list, max_length=100)
    line_items: list[LineItemIn] = Field(default_factory=list, max_length=100)
    # Won-deal payment (applied only when created in a Won stage).
    payment_status: str | None = None
    payment_amount_minor: int | None = Field(default=None, ge=0, le=10**12)
    payment_paid_at: datetime | None = None
    payment_method: str | None = Field(default=None, max_length=30)


class DealPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=10000)
    contact_business_id: str | None = None
    company_id: str | None = None
    owner_user_id: str | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    probability: int | None = Field(default=None, ge=0, le=100)
    expected_close_date: datetime | None = None
    source: str | None = Field(default=None, max_length=120)
    next_action: str | None = Field(default=None, max_length=300)
    next_action_date: datetime | None = None
    tag_ids: list[str] | None = Field(default=None, max_length=100)
    line_items: list[LineItemIn] | None = Field(default=None, max_length=100)


class ExitIn(BaseModel):
    exit_type: str = "lost"
    reason_id: str | None = None
    category: str | None = None
    note: str | None = Field(default=None, max_length=5000)
    competitor: str | None = Field(default=None, max_length=200)
    follow_up_date: datetime | None = None


class MoveIn(BaseModel):
    stage_id: str
    exit: ExitIn | None = None
    won_reason: str | None = Field(default=None, max_length=500)
    # Won-deal payment, applied when the target stage is Won
    # (default: unpaid). amount is the total paid toward the deal.
    payment_status: str | None = None
    payment_amount_minor: int | None = Field(default=None, ge=0, le=10**12)
    payment_paid_at: datetime | None = None
    payment_method: str | None = Field(default=None, max_length=30)


class PaymentStatusIn(BaseModel):
    # Accept both the short and the deal-field names.
    status: str | None = None
    payment_status: str | None = None
    amount_minor: int | None = Field(default=None, ge=0, le=10**12)
    payment_amount_minor: int | None = Field(default=None, ge=0, le=10**12)
    paid_at: datetime | None = None
    payment_paid_at: datetime | None = None
    method: str | None = Field(default=None, max_length=30)
    payment_method: str | None = Field(default=None, max_length=30)


class BulkPaymentStatusIn(PaymentStatusIn):
    deal_ids: list[str] = Field(min_length=1, max_length=500)


def _payment_fields(payload) -> dict:
    """Normalize a payment payload (MoveIn/DealIn/PaymentStatusIn)."""
    return {
        "status": getattr(payload, "payment_status", None)
                  or getattr(payload, "status", None),
        "amount_minor": (payload.payment_amount_minor
                         if getattr(payload, "payment_amount_minor", None) is not None
                         else getattr(payload, "amount_minor", None)),
        "paid_at": (getattr(payload, "payment_paid_at", None)
                    or getattr(payload, "paid_at", None)),
        "method": (getattr(payload, "payment_method", None)
                   or getattr(payload, "method", None)),
    }


def _apply_payment_payload(db, deal, actor_id, payload) -> dict | None:
    """Apply an optional won-deal payment payload; None when absent
    (deal simply stays unpaid). Raises HTTP 422 on invalid input."""
    fields = _payment_fields(payload)
    if not fields["status"]:
        if any(v is not None for v in fields.values()):
            raise HTTPException(
                422, "payment_status is required with payment amount/date/method")
        return None
    try:
        return set_deal_payment(db, deal, actor_id, fields["status"],
                                amount_minor=fields["amount_minor"],
                                paid_at=aware(fields["paid_at"]),
                                method=fields["method"])
    except DealPaymentError as exc:
        raise HTTPException(422, str(exc))


class ReopenIn(BaseModel):
    stage_id: str | None = None


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=10000)


class ActivityIn(BaseModel):
    activity_type: str = "follow_up"
    title: str = Field(min_length=1, max_length=300)
    due_at: datetime | None = None
    owner_user_id: str | None = None


# ---------- helpers ----------
def get_product(db, business_id, product_id, include_deleted=False):
    q = db.query(Product).filter_by(id=product_id, business_id=business_id)
    if not include_deleted:
        q = q.filter(Product.deleted_at.is_(None))
    p = q.first()
    if not p:
        raise HTTPException(404, "Product not found")
    return p


def get_pipeline(db, business_id, pipeline_id):
    p = (db.query(Pipeline).filter_by(id=pipeline_id, business_id=business_id)
         .filter(Pipeline.deleted_at.is_(None)).first())
    if not p:
        raise HTTPException(404, "Pipeline not found")
    return p


def get_stage(db, business_id, pipeline_id, stage_id):
    s = db.query(PipelineStage).filter_by(
        id=stage_id, business_id=business_id, pipeline_id=pipeline_id).first()
    if not s:
        raise HTTPException(422, "Stage not found in this pipeline")
    return s


def get_deal(db, business_id, deal_id, include_deleted=False):
    q = db.query(Deal).filter_by(id=deal_id, business_id=business_id)
    if not include_deleted:
        q = q.filter(Deal.deleted_at.is_(None))
    d = q.first()
    if not d:
        raise HTTPException(404, "Deal not found")
    return d


def validate_product_values(data: dict):
    if data.get("product_type") and data["product_type"] not in PRODUCT_TYPES:
        raise HTTPException(422, "Invalid product_type")
    if data.get("pricing_model") and data["pricing_model"] not in INTERVALS:
        raise HTTPException(422, "Invalid pricing_model")


def serialize_product(p: Product) -> dict:
    return {"id": p.id, "business_id": p.business_id, "name": p.name,
            "description": p.description, "product_type": p.product_type,
            "pricing_model": p.pricing_model, "price_minor": p.price_minor,
            "currency": p.currency, "setup_fee_minor": p.setup_fee_minor,
            "trial_days": p.trial_days, "vat_rate_bps": p.vat_rate_bps,
            "is_active": p.is_active, "external_price_id": p.external_price_id,
            "sort_order": p.sort_order, "created_at": p.created_at.isoformat()}


def serialize_stage(db, s: PipelineStage, count=None) -> dict:
    if count is None:
        count = db.query(func.count(Deal.id)).filter_by(stage_id=s.id).filter(
            Deal.deleted_at.is_(None)).scalar()
    return {"id": s.id, "pipeline_id": s.pipeline_id, "business_id": s.business_id,
            "name": s.name, "color": s.color, "sort_order": s.sort_order,
            "probability": s.probability, "is_won": s.is_won, "is_lost": s.is_lost,
            "stale_after_days": s.stale_after_days, "deal_count": count}


def serialize_pipeline(db, p: Pipeline) -> dict:
    return {"id": p.id, "business_id": p.business_id, "name": p.name,
            "description": p.description, "is_default": p.is_default, "status": p.status,
            "sort_order": p.sort_order,
            "stages": _serialize_stages(db, list(p.stages)),
            "created_at": p.created_at.isoformat()}


def _serialize_stages(db, stages):
    counts = dict(db.query(Deal.stage_id, func.count(Deal.id))
                  .filter(Deal.stage_id.in_([s.id for s in stages] or ["-"]),
                          Deal.deleted_at.is_(None))
                  .group_by(Deal.stage_id).all())
    return [serialize_stage(db, s, counts.get(s.id, 0)) for s in stages]


def line_totals(items) -> dict:
    """Server-side totals in minor units. Yearly normalized to MRR; trials not
    deducted here (trial affects billing start, Phase 5), discounts applied."""
    one_time = setup = mrr = first_year_recurring = 0
    for it in items:
        gross = it.quantity * it.unit_price_minor
        net = (gross * (100 - it.discount_percent) + 50) // 100
        setup += it.quantity * it.setup_fee_minor
        if it.interval == "monthly":
            mrr += net
            first_year_recurring += net * 12
        elif it.interval == "yearly":
            mrr += (net + 6) // 12
            first_year_recurring += net
        else:  # one_time, hourly, usage estimate
            one_time += net
    return {"one_time_minor": one_time, "setup_fee_minor": setup, "mrr_minor": mrr,
            "first_year_minor": one_time + setup + first_year_recurring}


def serialize_line(it: DealLineItem) -> dict:
    return {"id": it.id, "product_id": it.product_id, "name": it.name,
            "quantity": it.quantity, "unit_price_minor": it.unit_price_minor,
            "currency": it.currency, "interval": it.interval,
            "recurring_interval": it.interval,
            "discount_percent": it.discount_percent, "setup_fee_minor": it.setup_fee_minor,
            "trial_days": it.trial_days, "sort_order": it.sort_order}


def _deal_context(db, deals):
    """Batch-preload contact/company/owner/stage/tags/line-items for a
    page (or board column) of deals: constant queries, no N+1."""
    ids = [d.id for d in deals] or ["-"]
    cb_ids = list({d.contact_business_id for d in deals if d.contact_business_id}) or ["-"]
    cbs = {cb.id: cb for cb in db.query(ContactBusiness)
           .options(joinedload(ContactBusiness.contact),
                    joinedload(ContactBusiness.company))
           .filter(ContactBusiness.id.in_(cb_ids)).all()}
    company_ids = list({d.company_id for d in deals if d.company_id}) or ["-"]
    companies = {c.id: c for c in db.query(Company).filter(Company.id.in_(company_ids)).all()}
    owner_ids = list({d.owner_user_id for d in deals if d.owner_user_id}) or ["-"]
    owners = {u.id: u for u in db.query(User).filter(User.id.in_(owner_ids)).all()}
    stage_ids = list({d.stage_id for d in deals}) or ["-"]
    stages = {s.id: s for s in db.query(PipelineStage)
              .filter(PipelineStage.id.in_(stage_ids)).all()}
    tags: dict[str, list] = defaultdict(list)
    for deal_id, t in (db.query(DealTag.deal_id, Tag)
                       .join(Tag, Tag.id == DealTag.tag_id)
                       .filter(DealTag.deal_id.in_(ids)).all()):
        tags[deal_id].append({"id": t.id, "name": t.name, "color": t.color})
    items: dict[str, list] = defaultdict(list)
    for it in (db.query(DealLineItem).filter(DealLineItem.deal_id.in_(ids))
               .order_by(DealLineItem.sort_order).all()):
        items[it.deal_id].append(it)
    return {"cbs": cbs, "companies": companies, "owners": owners,
            "stages": stages, "tags": tags, "items": items,
            "paid_minor": paid_minor_map(db, deals)}


def serialize_deals(db, deals):
    ctx = _deal_context(db, deals)
    return [serialize_deal(db, d, ctx=ctx) for d in deals]


def serialize_deal(db, d: Deal, detail: bool = False, ctx=None) -> dict:
    items = (ctx["items"].get(d.id, []) if ctx is not None
             else sorted(d.line_items, key=lambda x: x.sort_order))
    totals = line_totals(items)
    if ctx is not None:
        cb = ctx["cbs"].get(d.contact_business_id) if d.contact_business_id else None
        company = (ctx["companies"].get(d.company_id) if d.company_id
                   else (cb.company if cb else None))
        owner = ctx["owners"].get(d.owner_user_id) if d.owner_user_id else None
        stage = ctx["stages"].get(d.stage_id)
    else:
        cb = db.get(ContactBusiness, d.contact_business_id) if d.contact_business_id else None
        company = db.get(Company, d.company_id) if d.company_id else (cb.company if cb else None)
        owner = db.get(User, d.owner_user_id) if d.owner_user_id else None
        stage = db.get(PipelineStage, d.stage_id)
    contact = cb.contact if cb else None
    _due_minor = due_minor(d, items)
    _paid_minor = (ctx["paid_minor"].get(d.id, 0) if ctx is not None
                   else paid_minor(db, d))
    entered = aware(d.stage_entered_at) or now()
    days = max(0, (now() - entered).days)
    tags = (ctx["tags"].get(d.id, []) if ctx is not None else
            [{"id": t.id, "name": t.name, "color": t.color} for t in
             db.query(Tag).join(DealTag, DealTag.tag_id == Tag.id).filter(
                 DealTag.deal_id == d.id).all()])
    out = {
        "id": d.id, "business_id": d.business_id, "pipeline_id": d.pipeline_id,
        "stage_id": d.stage_id, "stage_name": stage.name if stage else None,
        "contact_business_id": d.contact_business_id,
        "contact_name": (f"{contact.first_name} {contact.last_name}".strip() or contact.email) if contact else None,
        "company_id": d.company_id, "company_name": company.name if company else None,
        "company_role": cb.company_role if cb else None,
        "lead_score": cb.lead_score if cb else None,
        "owner_user_id": d.owner_user_id, "owner_name": owner.name if owner else None,
        "title": d.title, "description": d.description,
        "status": d.status, "currency": d.currency,
        "probability": d.probability,
        "expected_close_date": aware(d.expected_close_date).isoformat() if d.expected_close_date else None,
        "expected_close_at": aware(d.expected_close_date).isoformat() if d.expected_close_date else None,
        "source": d.source, "next_action": d.next_action,
        "next_action_date": aware(d.next_action_date).isoformat() if d.next_action_date else None,
        "stage_entered_at": entered.isoformat(), "days_in_stage": days,
        "is_stale": bool(stage and stage.stale_after_days and days > stage.stale_after_days and d.status == "open"),
        "won_at": aware(d.won_at).isoformat() if d.won_at else None,
        "won_reason": d.won_reason, "subscription_status": d.subscription_status,
        "payment_status": getattr(d, "payment_status", None) or "unpaid",
        "payment_method": getattr(d, "payment_method", None),
        "paid_at": aware(d.paid_at).isoformat() if getattr(d, "paid_at", None) else None,
        "amount_due_minor": _due_minor,
        "amount_paid_minor": _paid_minor,
        "amount_outstanding_minor": (max(0, _due_minor - _paid_minor)
                                     if d.status == "won" else 0),
        "project_status": d.project_status, "exit_category": d.exit_category,
        "exit_note": d.exit_note,
        "tags": tags,
        "line_items": [serialize_line(i) for i in items], **totals,
        "created_at": d.created_at.isoformat(), "updated_at": d.updated_at.isoformat(),
    }
    if detail:
        hist = (db.query(DealStageHistory).filter_by(deal_id=d.id)
                .order_by(DealStageHistory.created_at).all())
        out["history"] = [{"id": h.id, "from_stage_name": h.from_stage_name,
                           "to_stage_name": h.to_stage_name, "actor_user_id": h.actor_user_id,
                           "duration_seconds": h.duration_seconds, "note": h.note,
                           "created_at": h.created_at.isoformat()} for h in hist]
        notes = db.query(DealNote).filter_by(deal_id=d.id).order_by(DealNote.created_at.desc()).all()
        out["notes"] = [{"id": n.id, "body": n.body, "author_user_id": n.author_user_id,
                         "created_at": n.created_at.isoformat()} for n in notes]
        acts = db.query(DealActivity).filter_by(deal_id=d.id).order_by(DealActivity.created_at.desc()).all()
        out["activities"] = [{"id": a.id, "activity_type": a.activity_type, "title": a.title,
                              "due_at": aware(a.due_at).isoformat() if a.due_at else None,
                              "completed_at": aware(a.completed_at).isoformat() if a.completed_at else None,
                              "owner_user_id": a.owner_user_id,
                              "created_at": a.created_at.isoformat()} for a in acts]
        exits = db.query(DealExit).filter_by(deal_id=d.id).order_by(DealExit.created_at.desc()).all()
        out["exits"] = [{"id": e.id, "exit_type": e.exit_type, "exit_stage_name": e.exit_stage_name,
                         "reason_name": e.reason_name, "category": e.category, "note": e.note,
                         "competitor": e.competitor,
                         "follow_up_date": aware(e.follow_up_date).isoformat() if e.follow_up_date else None,
                         "actor_user_id": e.actor_user_id,
                         "created_at": e.created_at.isoformat()} for e in exits]
    return out


def build_line_items(db, business_id, currency, inputs: list[LineItemIn]) -> list[DealLineItem]:
    items = []
    for idx, li in enumerate(inputs):
        if li.product_id:
            p = get_product(db, business_id, li.product_id)
            if p.currency != currency:
                raise HTTPException(422, f"Product {p.name} currency {p.currency} does not match deal currency {currency}")
            name = li.name or p.name
            unit = p.price_minor if li.unit_price_minor is None else li.unit_price_minor
            interval = li.interval or p.pricing_model
            setup = p.setup_fee_minor if li.setup_fee_minor is None else li.setup_fee_minor
            trial = p.trial_days if li.trial_days is None else li.trial_days
        else:
            if not li.name:
                raise HTTPException(422, "Custom line item requires a name")
            name, unit = li.name, li.unit_price_minor or 0
            interval, setup, trial = li.interval or "one_time", li.setup_fee_minor or 0, li.trial_days or 0
        if interval not in INTERVALS:
            raise HTTPException(422, "Invalid line item interval")
        items.append(DealLineItem(business_id=business_id, product_id=li.product_id, name=name,
                                  quantity=li.quantity, unit_price_minor=unit, currency=currency,
                                  interval=interval, discount_percent=li.discount_percent,
                                  setup_fee_minor=setup, trial_days=trial, sort_order=idx))
    return items


def set_deal_tags(db, business_id, deal, tag_ids):
    valid = {t.id for t in db.query(Tag).filter(Tag.business_id == business_id,
                                                Tag.id.in_(tag_ids or ["-"])).all()}
    if set(tag_ids) - valid:
        raise HTTPException(422, "Tag not found in this business")
    db.query(DealTag).filter_by(deal_id=deal.id).delete()
    for tid in tag_ids:
        db.add(DealTag(business_id=business_id, deal_id=deal.id, tag_id=tid))


def record_history(db, deal, from_stage, to_stage, actor_id, note=None):
    entered = aware(deal.stage_entered_at)
    duration = int((now() - entered).total_seconds()) if from_stage and entered else None
    db.add(DealStageHistory(
        business_id=deal.business_id, deal_id=deal.id, pipeline_id=deal.pipeline_id,
        from_stage_id=from_stage.id if from_stage else None,
        to_stage_id=to_stage.id if to_stage else None,
        from_stage_name=from_stage.name if from_stage else None,
        to_stage_name=to_stage.name if to_stage else None,
        actor_user_id=actor_id, duration_seconds=duration, note=note))


def timeline(db, deal, actor_id, event_type, title, details=None):
    if deal.contact_business_id:
        event(db, deal.business_id, deal.contact_business_id, actor_id, event_type, title,
              details, company_id=deal.company_id)


def resolve_exit_reason(db, business_id, payload: ExitIn):
    """Exit requires a reason: a business exit-reason record or a category."""
    if payload.exit_type not in EXIT_TYPES:
        raise HTTPException(422, "Invalid exit_type")
    reason = None
    if payload.reason_id:
        reason = db.query(ExitReason).filter_by(id=payload.reason_id,
                                                 business_id=business_id).first()
        if not reason:
            raise HTTPException(422, "Exit reason not found in this business")
    category = payload.category or (reason.category if reason else None)
    if not category:
        raise HTTPException(422, "Exit reason is required: provide reason_id or category")
    if category not in EXIT_CATEGORIES:
        raise HTTPException(422, "Invalid exit reason category")
    return reason, category


def apply_exit(db, deal, payload: ExitIn, actor_id, from_stage=None):
    reason, category = resolve_exit_reason(db, deal.business_id, payload)
    if deal.status == "won":
        # Leaving Won via lost/disqualified/archived/deleted reverses any
        # won-deal payment (void + cancel subscriptions) first.
        reverse_deal_payment(db, deal, actor_id,
                             reason=f"Deal {payload.exit_type}")
    stage = from_stage or db.get(PipelineStage, deal.stage_id)
    db.add(DealExit(business_id=deal.business_id, deal_id=deal.id, exit_type=payload.exit_type,
                    exit_stage_id=stage.id if stage else deal.stage_id, exit_stage_name=stage.name if stage else None,
                    reason_id=reason.id if reason else None,
                    reason_name=reason.name if reason else category.replace("_", " ").title(),
                    category=category, note=payload.note, competitor=payload.competitor,
                    follow_up_date=aware(payload.follow_up_date), actor_user_id=actor_id))
    deal.exit_reason_id = reason.id if reason else None
    deal.exit_category = category
    deal.exit_note = payload.note
    if payload.exit_type == "deleted":
        deal.status = "archived"
        deal.deleted_at = now()
    else:
        deal.status = payload.exit_type
    timeline(db, deal, actor_id, f"deal_{payload.exit_type}",
             f"Deal {payload.exit_type}: {deal.title}",
             {"category": category, "note": payload.note, "competitor": payload.competitor})
    audit(db, business_id=deal.business_id, actor_id=actor_id, action=f"deal.{payload.exit_type}",
          entity_type="deal", entity_id=deal.id, details={"category": category})
    db.flush()
    emit_event(db, deal.business_id, "deal_lost",
               {"contact_business_id": deal.contact_business_id, "deal_id": deal.id,
                "pipeline_id": deal.pipeline_id, "stage_id": deal.stage_id,
                "exit_type": payload.exit_type, "exit_category": category},
               event_key=f"deal_lost:{deal.id}:{payload.exit_type}:{now().isoformat()}",
               actor_id=actor_id)


def apply_won(db, deal, actor_id, won_reason=None):
    deal.status = "won"
    deal.payment_status = getattr(deal, "payment_status", None) or "unpaid"
    deal.won_at = now()
    deal.probability = 100
    if won_reason:
        deal.won_reason = won_reason
    # Hooks for later phases; records themselves are created in Phase 5/10.
    if any(i.interval in ("monthly", "yearly") for i in deal.line_items):
        deal.subscription_status = "pending_setup"
    deal.project_status = "pending_setup"
    timeline(db, deal, actor_id, "deal_won", f"Deal won: {deal.title}")
    # Money already collected via a deal invoice (e.g. re-won after a
    # reopen) immediately reflects in payment_status; a fresh won deal
    # stays unpaid and no payment is created here.
    sync_deal_payment_status(db, deal, actor_id)
    audit(db, business_id=deal.business_id, actor_id=actor_id, action="deal.won",
          entity_type="deal", entity_id=deal.id)
    db.flush()
    emit_event(db, deal.business_id, "deal_won",
               {"contact_business_id": deal.contact_business_id, "deal_id": deal.id,
                "pipeline_id": deal.pipeline_id, "stage_id": deal.stage_id},
               event_key=f"deal_won:{deal.id}:{now().isoformat()}", actor_id=actor_id)

# ---------- products ----------
@router.get("/api/v1/businesses/{business_id}/products")
def list_products(business_id: str, include_inactive: bool = False,
                  m: Membership = Depends(require_permission("products.view")),
                  db: Session = Depends(get_db)):
    q = db.query(Product).filter_by(business_id=business_id).filter(Product.deleted_at.is_(None))
    if not include_inactive:
        q = q.filter(Product.is_active.is_(True))
    return [serialize_product(p) for p in q.order_by(Product.sort_order, Product.name).all()]


@router.post("/api/v1/businesses/{business_id}/products", status_code=201)
def create_product(business_id: str, payload: ProductIn,
                   m: Membership = Depends(require_permission("products.manage")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    validate_product_values(payload.model_dump())
    p = Product(business_id=business_id, **payload.model_dump())
    db.add(p); db.flush()
    audit(db, business_id=business_id, actor_id=user.id, action="product.created",
          entity_type="product", entity_id=p.id)
    db.commit(); db.refresh(p)
    return serialize_product(p)


@router.patch("/api/v1/businesses/{business_id}/products/{product_id}")
def patch_product(business_id: str, product_id: str, payload: ProductPatch,
                  m: Membership = Depends(require_permission("products.manage")),
                  db: Session = Depends(get_db)):
    p = get_product(db, business_id, product_id)
    data = payload.model_dump(exclude_unset=True)
    validate_product_values(data)
    for k, v in data.items():
        setattr(p, k, v)
    db.commit(); db.refresh(p)
    return serialize_product(p)


@router.delete("/api/v1/businesses/{business_id}/products/{product_id}")
def delete_product(business_id: str, product_id: str,
                   m: Membership = Depends(require_permission("products.manage")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = get_product(db, business_id, product_id)
    p.is_active = False; p.deleted_at = now()
    audit(db, business_id=business_id, actor_id=user.id, action="product.archived",
          entity_type="product", entity_id=p.id)
    db.commit()
    return {"ok": True}


# ---------- pipelines & stages ----------
@router.get("/api/v1/businesses/{business_id}/pipelines")
def list_pipelines(business_id: str, include_archived: bool = False,
                   m: Membership = Depends(require_permission("deals.view")),
                   db: Session = Depends(get_db)):
    q = db.query(Pipeline).filter_by(business_id=business_id).filter(Pipeline.deleted_at.is_(None))
    if not include_archived:
        q = q.filter(Pipeline.status == "active")
    return [serialize_pipeline(db, p) for p in
            q.order_by(Pipeline.sort_order, Pipeline.created_at).all()]


@router.post("/api/v1/businesses/{business_id}/pipelines", status_code=201)
def create_pipeline(business_id: str, payload: PipelineIn,
                    m: Membership = Depends(require_permission("pipelines.manage")),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    stages = payload.stages or [StageIn(name="New Lead", color="#9CA3AF", probability=10),
                                StageIn(name="Won", color="#00B14F", probability=100, is_won=True),
                                StageIn(name="Lost", color="#DC2626", probability=0, is_lost=True)]
    if payload.is_default:
        db.query(Pipeline).filter_by(business_id=business_id).update({"is_default": False})
    p = Pipeline(business_id=business_id, name=payload.name, description=payload.description,
                 is_default=payload.is_default)
    db.add(p); db.flush()
    for idx, s in enumerate(stages):
        db.add(PipelineStage(business_id=business_id, pipeline_id=p.id, sort_order=idx,
                             **s.model_dump()))
    audit(db, business_id=business_id, actor_id=user.id, action="pipeline.created",
          entity_type="pipeline", entity_id=p.id)
    db.commit(); db.refresh(p)
    return serialize_pipeline(db, p)


@router.patch("/api/v1/businesses/{business_id}/pipelines/{pipeline_id}")
def patch_pipeline(business_id: str, pipeline_id: str, payload: PipelinePatch,
                   m: Membership = Depends(require_permission("pipelines.manage")),
                   db: Session = Depends(get_db)):
    p = get_pipeline(db, business_id, pipeline_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("is_default"):
        db.query(Pipeline).filter_by(business_id=business_id).update({"is_default": False})
    for k, v in data.items():
        setattr(p, k, v)
    db.commit(); db.refresh(p)
    return serialize_pipeline(db, p)


@router.delete("/api/v1/businesses/{business_id}/pipelines/{pipeline_id}")
def delete_pipeline(business_id: str, pipeline_id: str,
                    m: Membership = Depends(require_permission("pipelines.manage")),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = get_pipeline(db, business_id, pipeline_id)
    open_deals = db.query(func.count(Deal.id)).filter_by(pipeline_id=p.id, status="open").filter(
        Deal.deleted_at.is_(None)).scalar()
    if open_deals:
        raise HTTPException(409, f"Pipeline has {open_deals} open deals; archive it or move deals first")
    p.status = "archived"; p.deleted_at = now()
    audit(db, business_id=business_id, actor_id=user.id, action="pipeline.archived",
          entity_type="pipeline", entity_id=p.id)
    db.commit()
    return {"ok": True}


@router.post("/api/v1/businesses/{business_id}/pipelines/{pipeline_id}/stages", status_code=201)
def create_stage(business_id: str, pipeline_id: str, payload: StageIn,
                 m: Membership = Depends(require_permission("pipelines.manage")),
                 db: Session = Depends(get_db)):
    p = get_pipeline(db, business_id, pipeline_id)
    next_order = (db.query(func.max(PipelineStage.sort_order))
                  .filter_by(pipeline_id=p.id).scalar() or 0) + 1
    s = PipelineStage(business_id=business_id, pipeline_id=p.id, sort_order=next_order,
                      **payload.model_dump())
    db.add(s); db.commit(); db.refresh(s)
    return serialize_stage(db, s)


@router.patch("/api/v1/businesses/{business_id}/pipelines/{pipeline_id}/stages/{stage_id}")
def patch_stage(business_id: str, pipeline_id: str, stage_id: str, payload: StagePatch,
                m: Membership = Depends(require_permission("pipelines.manage")),
                db: Session = Depends(get_db)):
    get_pipeline(db, business_id, pipeline_id)
    s = get_stage(db, business_id, pipeline_id, stage_id)
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(s, k, v)
    db.commit(); db.refresh(s)
    return serialize_stage(db, s)


@router.post("/api/v1/businesses/{business_id}/pipelines/{pipeline_id}/stages/reorder")
def reorder_stages(business_id: str, pipeline_id: str, payload: ReorderIn,
                   m: Membership = Depends(require_permission("pipelines.manage")),
                   db: Session = Depends(get_db)):
    p = get_pipeline(db, business_id, pipeline_id)
    stages = {s.id: s for s in p.stages}
    if set(payload.stage_ids) != set(stages):
        raise HTTPException(422, "stage_ids must contain exactly this pipeline's stages")
    for idx, sid in enumerate(payload.stage_ids):
        stages[sid].sort_order = idx
    db.commit(); db.refresh(p)
    return serialize_pipeline(db, p)


@router.delete("/api/v1/businesses/{business_id}/pipelines/{pipeline_id}/stages/{stage_id}")
def delete_stage(business_id: str, pipeline_id: str, stage_id: str,
                 move_to_stage_id: str | None = Query(default=None),
                 m: Membership = Depends(require_permission("pipelines.manage")),
                 user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = get_pipeline(db, business_id, pipeline_id)
    s = get_stage(db, business_id, pipeline_id, stage_id)
    if len(p.stages) <= 1:
        raise HTTPException(409, "Cannot delete the only stage in a pipeline")
    deals = db.query(Deal).filter_by(stage_id=s.id).filter(Deal.deleted_at.is_(None)).all()
    if deals and not move_to_stage_id:
        raise HTTPException(409, f"Stage has {len(deals)} deals; provide move_to_stage_id")
    if deals:
        target = get_stage(db, business_id, pipeline_id, move_to_stage_id)
        if target.id == s.id:
            raise HTTPException(422, "move_to_stage_id must be a different stage")
        for d in deals:
            record_history(db, d, s, target, user.id, note="Stage deleted; deal moved")
            d.stage_id = target.id; d.stage_entered_at = now()
            if target.is_won and d.status == "open":
                apply_won(db, d, user.id)
            elif not target.is_won and d.status == "won":
                reverse_deal_payment(db, d, user.id,
                                     reason="Deal moved out of Won")
                d.status = "open"; d.won_at = None
    db.delete(s)
    audit(db, business_id=business_id, actor_id=user.id, action="pipeline.stage_deleted",
          entity_type="pipeline", entity_id=p.id, details={"stage": s.name, "moved": len(deals)})
    db.commit()
    return {"ok": True, "moved_deals": len(deals)}


# ---------- exit reasons ----------
@router.get("/api/v1/businesses/{business_id}/exit-reasons")
def list_exit_reasons(business_id: str,
                      m: Membership = Depends(require_permission("deals.view")),
                      db: Session = Depends(get_db)):
    rows = (db.query(ExitReason).filter_by(business_id=business_id, is_active=True)
            .order_by(ExitReason.sort_order, ExitReason.name).all())
    if not rows:  # lazily seed defaults so every business has a usable list
        for idx, (name, cat) in enumerate(DEFAULT_EXIT_REASONS):
            db.add(ExitReason(business_id=business_id, name=name, category=cat, sort_order=idx))
        db.commit()
        rows = (db.query(ExitReason).filter_by(business_id=business_id, is_active=True)
                .order_by(ExitReason.sort_order).all())
    return [{"id": r.id, "name": r.name, "category": r.category,
             "is_active": r.is_active, "sort_order": r.sort_order} for r in rows]


@router.post("/api/v1/businesses/{business_id}/exit-reasons", status_code=201)
def create_exit_reason(business_id: str, payload: ExitReasonIn,
                       m: Membership = Depends(require_permission("pipelines.manage")),
                       db: Session = Depends(get_db)):
    if payload.category not in EXIT_CATEGORIES:
        raise HTTPException(422, "Invalid exit reason category")
    if db.query(ExitReason).filter_by(business_id=business_id, name=payload.name).first():
        raise HTTPException(409, "Exit reason with this name already exists")
    r = ExitReason(business_id=business_id, **payload.model_dump())
    db.add(r); db.commit(); db.refresh(r)
    return {"id": r.id, "name": r.name, "category": r.category,
            "is_active": r.is_active, "sort_order": r.sort_order}


@router.delete("/api/v1/businesses/{business_id}/exit-reasons/{reason_id}")
def delete_exit_reason(business_id: str, reason_id: str,
                       m: Membership = Depends(require_permission("pipelines.manage")),
                       db: Session = Depends(get_db)):
    r = db.query(ExitReason).filter_by(id=reason_id, business_id=business_id).first()
    if not r:
        raise HTTPException(404, "Exit reason not found")
    r.is_active = False
    db.commit()
    return {"ok": True}


# ---------- deals ----------
def deal_query(db, business_id, pipeline_id=None, status=None, owner_user_id=None,
               search=None, overdue=False, contact_business_id=None, company_id=None,
               source=None, product_id=None, stage_id=None, payment_status=None):
    """payment_status: unpaid|partial|paid (exact), won_unpaid (won +
    unpaid only), outstanding (won + unpaid/partial)."""
    q = db.query(Deal).filter_by(business_id=business_id).filter(Deal.deleted_at.is_(None))
    if pipeline_id:
        q = q.filter(Deal.pipeline_id == pipeline_id)
    if stage_id:
        q = q.filter(Deal.stage_id == stage_id)
    if status:
        q = q.filter(Deal.status == status)
    if payment_status:
        value = payment_status.strip().lower()
        if value == "won_unpaid":
            q = q.filter(Deal.status == "won",
                         Deal.payment_status == "unpaid")
        elif value == "outstanding":
            q = q.filter(Deal.status == "won",
                         Deal.payment_status != "paid")
        else:
            try:
                q = q.filter(Deal.payment_status == normalize_status(value))
            except DealPaymentError:
                raise HTTPException(
                    422, "payment_status must be unpaid, partial, paid, "
                         "won_unpaid or outstanding")
    if owner_user_id:
        q = q.filter(Deal.owner_user_id == owner_user_id)
    if contact_business_id:
        q = q.filter(Deal.contact_business_id == contact_business_id)
    if company_id:
        q = q.filter(Deal.company_id == company_id)
    if source:
        q = q.filter(Deal.source == source)
    if overdue:
        q = q.filter(Deal.status == "open", Deal.next_action_date.isnot(None),
                     Deal.next_action_date < now())
    if product_id:
        q = q.join(DealLineItem, DealLineItem.deal_id == Deal.id).filter(
            DealLineItem.product_id == product_id)
    if search:
        like = _like_pattern(search)
        q = q.outerjoin(Company, Company.id == Deal.company_id).filter(
            or_(func.lower(Deal.title).like(like, escape="\\"),
                func.lower(Deal.description).like(like, escape="\\"),
                func.lower(Company.name).like(like, escape="\\")))
    return q.distinct()


@router.get("/api/v1/businesses/{business_id}/deals")
def list_deals(business_id: str, pipeline_id: str | None = None, status: str | None = None,
               owner_user_id: str | None = None, search: str | None = None,
               overdue: bool = False, contact_business_id: str | None = None,
               company_id: str | None = None, source: str | None = None,
               product_id: str | None = None, stage_id: str | None = None,
               payment_status: str | None = None,
               page: int = Query(default=1, ge=1), page_size: int = Query(default=25),
               m: Membership = Depends(require_permission("deals.view")),
               db: Session = Depends(get_db)):
    page, page_size = page_params(page, page_size)
    q = deal_query(db, business_id, pipeline_id, status, owner_user_id, search, overdue,
                   contact_business_id, company_id, source, product_id, stage_id,
                   payment_status=payment_status)
    rows, total = paginate_query(
        q.order_by(Deal.updated_at.desc(), Deal.id), page, page_size)
    return envelope(serialize_deals(db, rows), total, page, page_size)


@router.get("/api/v1/businesses/{business_id}/pipelines/{pipeline_id}/board")
def board(business_id: str, pipeline_id: str, owner_user_id: str | None = None,
          search: str | None = None, overdue: bool = False, source: str | None = None,
          product_id: str | None = None, stage_id: str | None = None,
          payment_status: str | None = None,
          page: int = Query(default=1, ge=1), page_size: int = Query(default=25),
          m: Membership = Depends(require_permission("deals.view")),
          db: Session = Depends(get_db)):
    """Kanban board with per-stage pagination: each column carries one
    page of cards plus the full filtered count and MRR/one-time totals
    for the whole stage. Pass stage_id+page to load more of one column."""
    page, page_size = page_params(page, page_size)
    p = get_pipeline(db, business_id, pipeline_id)
    stages = [s for s in p.stages if not stage_id or s.id == stage_id]
    if stage_id and not stages:
        raise HTTPException(404, "Stage not found")
    base = deal_query(db, business_id, pipeline_id=p.id, owner_user_id=owner_user_id,
                      search=search, overdue=overdue, source=source,
                      product_id=product_id, payment_status=payment_status)
    # Full-stage totals from lightweight line-item columns (no card
    # serialization for deals outside the requested page).
    totals: dict[str, dict] = {s.id: {"count": 0, "mrr_minor": 0, "one_time_minor": 0}
                               for s in stages}
    deal_stage = dict(base.with_entities(Deal.id, Deal.stage_id).all())
    for sid in deal_stage.values():
        if sid in totals:
            totals[sid]["count"] += 1
    if deal_stage:
        items_by_deal: dict[str, list] = defaultdict(list)
        for row in (db.query(DealLineItem.deal_id, DealLineItem.quantity,
                             DealLineItem.unit_price_minor,
                             DealLineItem.discount_percent, DealLineItem.interval,
                             DealLineItem.setup_fee_minor)
                    .filter(DealLineItem.deal_id.in_(list(deal_stage))).all()):
            items_by_deal[row.deal_id].append(SimpleNamespace(
                quantity=row.quantity, unit_price_minor=row.unit_price_minor,
                discount_percent=row.discount_percent, interval=row.interval,
                setup_fee_minor=row.setup_fee_minor))
        for deal_id, sid in deal_stage.items():
            if sid not in totals:
                continue
            t = line_totals(items_by_deal.get(deal_id, []))
            totals[sid]["mrr_minor"] += t["mrr_minor"]
            totals[sid]["one_time_minor"] += t["one_time_minor"] + t["setup_fee_minor"]
    stage_dicts = {d["id"]: d for d in _serialize_stages(db, stages)}
    columns = []
    for s in stages:
        rows = (deal_query(db, business_id, pipeline_id=p.id, stage_id=s.id,
                           owner_user_id=owner_user_id, search=search,
                           overdue=overdue, source=source, product_id=product_id,
                           payment_status=payment_status)
                .order_by(Deal.created_at, Deal.id)
                .offset((page - 1) * page_size).limit(page_size).all())
        total = totals[s.id]["count"]
        columns.append({**stage_dicts[s.id], "deals": serialize_deals(db, rows),
                        "count": total, "total": total,
                        "page": page, "page_size": page_size,
                        "has_more": page * page_size < total,
                        "mrr_minor": totals[s.id]["mrr_minor"],
                        "one_time_minor": totals[s.id]["one_time_minor"]})
    return {"pipeline": serialize_pipeline(db, p), "columns": columns,
            "page": page, "page_size": page_size}


@router.post("/api/v1/businesses/{business_id}/deals", status_code=201)
def create_deal(business_id: str, payload: DealIn,
                m: Membership = Depends(require_permission("deals.edit")),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = get_pipeline(db, business_id, payload.pipeline_id)
    if not p.stages:
        raise HTTPException(422, "Pipeline has no stages")
    stage = get_stage(db, business_id, p.id, payload.stage_id) if payload.stage_id else p.stages[0]
    if payload.contact_business_id:
        get_cb(db, business_id, payload.contact_business_id)
    check_company(db, business_id, payload.company_id)
    check_owner(db, business_id, payload.owner_user_id)
    d = Deal(business_id=business_id, pipeline_id=p.id, stage_id=stage.id,
             contact_business_id=payload.contact_business_id, company_id=payload.company_id,
             owner_user_id=payload.owner_user_id or user.id, title=payload.title,
             description=(payload.description.strip() or None) if payload.description else None,
             currency=payload.currency,
             probability=payload.probability if payload.probability is not None else stage.probability,
             expected_close_date=aware(payload.expected_close_date), source=payload.source,
             next_action=payload.next_action, next_action_date=aware(payload.next_action_date),
             stage_entered_at=now())
    d.line_items = build_line_items(db, business_id, payload.currency, payload.line_items)
    db.add(d); db.flush()
    if payload.tag_ids:
        set_deal_tags(db, business_id, d, payload.tag_ids)
    record_history(db, d, None, stage, user.id, note="Deal created")
    timeline(db, d, user.id, "deal_created", f"Deal created: {d.title} ({stage.name})")
    emit_event(db, business_id, "deal_created",
               {"contact_business_id": d.contact_business_id, "deal_id": d.id,
                "pipeline_id": p.id, "stage_id": stage.id, "stage_name": stage.name},
               event_key=f"deal_created:{d.id}", actor_id=user.id)
    if stage.is_won:
        apply_won(db, d, user.id)
        _apply_payment_payload(db, d, user.id, payload)
    elif _payment_fields(payload)["status"] not in (None, "unpaid"):
        raise HTTPException(
            422, "payment_status can only be set on a won deal")
    elif stage.is_lost:
        raise HTTPException(422, "Create the deal in an open stage, then mark it lost with a reason")
    db.commit(); db.refresh(d)
    return serialize_deal(db, d, detail=True)


@router.get("/api/v1/businesses/{business_id}/deals/{deal_id}")
def get_one_deal(business_id: str, deal_id: str,
                 m: Membership = Depends(require_permission("deals.view")),
                 db: Session = Depends(get_db)):
    return serialize_deal(db, get_deal(db, business_id, deal_id), detail=True)


@router.patch("/api/v1/businesses/{business_id}/deals/{deal_id}")
def patch_deal(business_id: str, deal_id: str, payload: DealPatch,
               m: Membership = Depends(require_permission("deals.edit")),
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_deal(db, business_id, deal_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("contact_business_id"):
        get_cb(db, business_id, data["contact_business_id"])
    if "company_id" in data:
        check_company(db, business_id, data["company_id"])
    if data.get("owner_user_id"):
        check_owner(db, business_id, data["owner_user_id"])
    tag_ids = data.pop("tag_ids", None)
    line_items = data.pop("line_items", None)
    for k, v in data.items():
        setattr(d, k, aware(v) if isinstance(v, datetime) else v)
    if line_items is not None:
        d.line_items = build_line_items(
            db, business_id, d.currency, [LineItemIn(**li) for li in line_items])
    if tag_ids is not None:
        set_deal_tags(db, business_id, d, tag_ids)
    if d.status == "won" and line_items is not None:
        # Due changed: payment status follows the real paid amount.
        db.flush()
        sync_deal_payment_status(db, d, user.id)
    timeline(db, d, user.id, "deal_updated", f"Deal updated: {d.title}")
    db.commit(); db.refresh(d)
    return serialize_deal(db, d, detail=True)


@router.post("/api/v1/businesses/{business_id}/deals/{deal_id}/move")
def move_deal(business_id: str, deal_id: str, payload: MoveIn,
              m: Membership = Depends(require_permission("deals.edit")),
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_deal(db, business_id, deal_id)
    target = get_stage(db, business_id, d.pipeline_id, payload.stage_id)
    current = db.get(PipelineStage, d.stage_id)
    if target.id == d.stage_id:
        if _payment_fields(payload)["status"]:
            if d.status != "won":
                raise HTTPException(
                    422, "payment_status can only be set on a won deal")
            _apply_payment_payload(db, d, user.id, payload)
            db.commit(); db.refresh(d)
        return serialize_deal(db, d, detail=True)
    if target.is_lost and not payload.exit:
        raise HTTPException(422, "Moving to a lost stage requires an exit reason")
    record_history(db, d, current, target, user.id)
    d.stage_id = target.id
    d.stage_entered_at = now()
    d.probability = target.probability
    timeline(db, d, user.id, "deal_stage_changed",
             f"Deal moved: {d.title} → {target.name}")
    emit_event(db, business_id, "deal_stage_changed",
               {"contact_business_id": d.contact_business_id, "deal_id": d.id,
                "pipeline_id": d.pipeline_id, "stage_id": target.id,
                "stage_name": target.name,
                "from_stage_id": current.id if current else None,
                "to_stage_id": target.id},
               event_key=f"deal_stage:{d.id}:{current.id if current else '-'}->{target.id}:{now().isoformat()}",
               actor_id=user.id)
    if target.is_won:
        apply_won(db, d, user.id, payload.won_reason)
        _apply_payment_payload(db, d, user.id, payload)
    elif target.is_lost:
        exit_payload = payload.exit or ExitIn()
        exit_payload.exit_type = "lost"
        apply_exit(db, d, exit_payload, user.id, from_stage=current)
    elif d.status in ("won", "lost", "disqualified", "archived"):
        if d.status == "won":
            # Moving out of Won safely reverses the deal payment.
            reverse_deal_payment(db, d, user.id,
                                 reason="Deal moved out of Won")
        d.status = "open"; d.won_at = None
    db.commit(); db.refresh(d)
    return serialize_deal(db, d, detail=True)


# Permission choice: marking a won deal paid creates finance records, but
# the workflow owner is sales (deals.edit, no finance.edit), so these
# endpoints require deals.edit only. Every change is audited with the
# actor, amounts and voided/created payment ids.
@router.post("/api/v1/businesses/{business_id}/deals/bulk-payment-status")
def bulk_deal_payment_status(business_id: str, payload: BulkPaymentStatusIn,
                             m: Membership = Depends(require_permission("deals.edit")),
                             user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    """Bulk mark existing won deals paid/unpaid/partial (amount defaults
    to each deal's amount due for paid). Non-won/missing deals are
    skipped with a per-deal result; the rest still apply."""
    fields = _payment_fields(payload)
    if not fields["status"]:
        raise HTTPException(422, "payment_status is required")
    try:
        normalize_status(fields["status"])
    except DealPaymentError as exc:
        raise HTTPException(422, str(exc))
    results = []
    seen: set[str] = set()
    for deal_id in payload.deal_ids:
        if deal_id in seen:
            continue
        seen.add(deal_id)
        deal = (db.query(Deal).filter_by(id=deal_id, business_id=business_id)
                .filter(Deal.deleted_at.is_(None)).first())
        if deal is None:
            results.append({"deal_id": deal_id, "ok": False,
                            "error": "Deal not found"})
            continue
        if deal.status != "won":
            results.append({"deal_id": deal_id, "ok": False,
                            "error": f"Deal is {deal.status}, not won"})
            continue
        try:
            with db.begin_nested():
                result = set_deal_payment(
                    db, deal, user.id, fields["status"],
                    amount_minor=fields["amount_minor"],
                    paid_at=aware(fields["paid_at"]),
                    method=fields["method"])
            results.append({"deal_id": deal_id, "ok": True, **result})
        except DealPaymentError as exc:
            results.append({"deal_id": deal_id, "ok": False,
                            "error": str(exc)})
    db.commit()
    return {"results": results,
            "updated": sum(1 for r in results if r["ok"]),
            "skipped": sum(1 for r in results if not r["ok"])}


@router.post("/api/v1/businesses/{business_id}/deals/{deal_id}/payment-status")
def deal_payment_status(business_id: str, deal_id: str,
                        payload: PaymentStatusIn,
                        m: Membership = Depends(require_permission("deals.edit")),
                        user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    d = get_deal(db, business_id, deal_id)
    fields = _payment_fields(payload)
    if not fields["status"]:
        raise HTTPException(422, "payment_status is required")
    try:
        result = set_deal_payment(db, d, user.id, fields["status"],
                                  amount_minor=fields["amount_minor"],
                                  paid_at=aware(fields["paid_at"]),
                                  method=fields["method"])
    except DealPaymentError as exc:
        db.rollback()
        raise HTTPException(422, str(exc))
    db.commit(); db.refresh(d)
    out = serialize_deal(db, d, detail=True)
    out["payment"] = result
    return out


@router.post("/api/v1/businesses/{business_id}/deals/{deal_id}/exit")
def exit_deal(business_id: str, deal_id: str, payload: ExitIn,
              m: Membership = Depends(require_permission("deals.edit")),
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    if payload.exit_type == "deleted" and m.role not in ("owner", "admin", "manager"):
        raise HTTPException(403, "Missing permission: deals.delete")
    d = get_deal(db, business_id, deal_id)
    apply_exit(db, d, payload, user.id)
    db.commit(); db.refresh(d)
    return serialize_deal(db, d, detail=True)


@router.delete("/api/v1/businesses/{business_id}/deals/{deal_id}")
def delete_deal(business_id: str, deal_id: str,
                category: str | None = Query(default=None),
                reason_id: str | None = Query(default=None),
                note: str | None = Query(default=None, max_length=5000),
                m: Membership = Depends(require_permission("deals.delete")),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_deal(db, business_id, deal_id)
    apply_exit(db, d, ExitIn(exit_type="deleted", category=category,
                             reason_id=reason_id, note=note), user.id)
    db.commit()
    return {"ok": True}


@router.post("/api/v1/businesses/{business_id}/deals/{deal_id}/reopen")
def reopen_deal(business_id: str, deal_id: str, payload: ReopenIn,
                m: Membership = Depends(require_permission("deals.edit")),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_deal(db, business_id, deal_id, include_deleted=True)
    p = get_pipeline(db, business_id, d.pipeline_id)
    open_stages = [s for s in p.stages if not s.is_won and not s.is_lost]
    target = (get_stage(db, business_id, p.id, payload.stage_id) if payload.stage_id
              else (open_stages[0] if open_stages else p.stages[0]))
    current = db.get(PipelineStage, d.stage_id)
    record_history(db, d, current, target, user.id, note="Deal reopened")
    if d.status == "won" or (getattr(d, "payment_status", None) or "unpaid") != "unpaid":
        reverse_deal_payment(db, d, user.id, reason="Deal reopened")
    d.stage_id = target.id; d.stage_entered_at = now(); d.probability = target.probability
    d.status = "open"; d.deleted_at = None; d.won_at = None
    d.exit_reason_id = None; d.exit_category = None; d.exit_note = None
    timeline(db, d, user.id, "deal_reopened", f"Deal reopened: {d.title}")
    db.commit(); db.refresh(d)
    return serialize_deal(db, d, detail=True)


@router.post("/api/v1/businesses/{business_id}/deals/{deal_id}/notes", status_code=201)
def add_deal_note(business_id: str, deal_id: str, payload: NoteIn,
                  m: Membership = Depends(require_permission("deals.edit")),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = get_deal(db, business_id, deal_id)
    n = DealNote(business_id=business_id, deal_id=d.id, author_user_id=user.id, body=payload.body)
    db.add(n)
    timeline(db, d, user.id, "deal_note", f"Note on deal: {d.title}")
    db.commit(); db.refresh(n)
    return {"id": n.id, "body": n.body, "author_user_id": n.author_user_id,
            "created_at": n.created_at.isoformat()}


@router.post("/api/v1/businesses/{business_id}/deals/{deal_id}/activities", status_code=201)
def add_deal_activity(business_id: str, deal_id: str, payload: ActivityIn,
                      m: Membership = Depends(require_permission("deals.edit")),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    if payload.activity_type not in {"call", "email", "meeting", "follow_up", "task", "other"}:
        raise HTTPException(422, "Invalid activity_type")
    d = get_deal(db, business_id, deal_id)
    check_owner(db, business_id, payload.owner_user_id)
    a = DealActivity(business_id=business_id, deal_id=d.id, activity_type=payload.activity_type,
                     title=payload.title, due_at=aware(payload.due_at),
                     owner_user_id=payload.owner_user_id or user.id)
    db.add(a)
    d.next_action = payload.title
    d.next_action_date = aware(payload.due_at)
    db.commit(); db.refresh(a)
    return {"id": a.id, "activity_type": a.activity_type, "title": a.title,
            "due_at": aware(a.due_at).isoformat() if a.due_at else None,
            "completed_at": None, "owner_user_id": a.owner_user_id,
            "created_at": a.created_at.isoformat()}


@router.post("/api/v1/businesses/{business_id}/deals/{deal_id}/activities/{activity_id}/complete")
def complete_activity(business_id: str, deal_id: str, activity_id: str,
                      m: Membership = Depends(require_permission("deals.edit")),
                      db: Session = Depends(get_db)):
    d = get_deal(db, business_id, deal_id)
    a = db.query(DealActivity).filter_by(id=activity_id, deal_id=d.id,
                                          business_id=business_id).first()
    if not a:
        raise HTTPException(404, "Activity not found")
    a.completed_at = now()
    if d.next_action == a.title:
        d.next_action = None; d.next_action_date = None
    db.commit()
    return {"ok": True}
