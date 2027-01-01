"""Phase 5: subscriptions, invoices, payments, expenses, contact finance.

Money is integer minor units + currency. Payments are the source of truth for
collected revenue (collected = succeeded - refunded). Price snapshots on
subscriptions/invoice lines. Every query business-scoped + permission-checked:
finance.view to read, finance.edit to write (Sales/Viewer have neither).
No fake FX conversion: multi-currency amounts are grouped by currency.
"""
import calendar
import io
import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from ..audit import audit
from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..models import (Business, Company, ContactBusiness, Deal, Expense, Invoice,
                      InvoiceLineItem, InvoiceSequence, Membership, Payment, Product,
                      Subscription, SubscriptionEvent, User)
from ..permissions import has_permission
from .contacts import check_company, check_owner, event, get_cb
from .deals import get_deal, get_product
from ..automation_service import emit_event

router = APIRouter(tags=["finance"])
SUB_STATUSES = {"trial", "active", "past_due", "paused", "cancelled"}
SUB_INTERVALS = {"monthly", "yearly"}
PAYMENT_METHODS = {"card", "bank_transfer", "cash", "stripe", "manual"}
PAYMENT_STATUSES = {"succeeded", "failed", "pending"}
EXPENSE_INTERVALS = {"none", "monthly", "yearly"}
CURRENCY = Field(default="EUR", min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime | None) -> str | None:
    dt = aware(dt)
    return dt.isoformat() if dt else None


def add_interval(dt: datetime, interval: str) -> datetime:
    """Add one month/year, clamping the day (Jan 31 -> Feb 28)."""
    dt = aware(dt)
    months = 12 if interval == "yearly" else 1
    month = dt.month - 1 + months
    year = dt.year + month // 12
    month = month % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def net_amount(quantity: int, unit_price_minor: int, discount_percent: int) -> int:
    gross = quantity * unit_price_minor
    return (gross * (100 - discount_percent) + 50) // 100


def subscription_period_amount(sub: Subscription) -> int:
    return net_amount(sub.quantity, sub.unit_price_minor, sub.discount_percent)


def subscription_mrr(sub: Subscription) -> int:
    """MRR contribution: yearly normalized; trials/paused/cancelled count 0."""
    if sub.status not in {"active", "past_due"}:
        return 0
    amount = subscription_period_amount(sub)
    return (amount + 6) // 12 if sub.interval == "yearly" else amount


# ---------- schemas ----------
class SubscriptionIn(BaseModel):
    contact_business_id: str | None = None
    company_id: str | None = None
    product_id: str | None = None
    deal_id: str | None = None
    owner_user_id: str | None = None
    name: str | None = Field(default=None, max_length=240)
    interval: str | None = None
    unit_price_minor: int | None = Field(default=None, ge=0, le=10**12)
    quantity: int = Field(default=1, ge=1, le=100000)
    discount_percent: int = Field(default=0, ge=0, le=100)
    currency: str | None = Field(default=None, min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    vat_rate_bps: int | None = Field(default=None, ge=0, le=10000)
    trial_days: int | None = Field(default=None, ge=0, le=365)
    start_at: datetime | None = None
    external_subscription_id: str | None = Field(default=None, max_length=160)
    create_invoice: bool = False


class SubscriptionPatch(BaseModel):
    owner_user_id: str | None = None
    quantity: int | None = Field(default=None, ge=1, le=100000)
    discount_percent: int | None = Field(default=None, ge=0, le=100)
    external_subscription_id: str | None = Field(default=None, max_length=160)


class CancelIn(BaseModel):
    at_period_end: bool = False
    reason: str | None = Field(default=None, max_length=500)


class ChangePlanIn(BaseModel):
    product_id: str | None = None
    name: str | None = Field(default=None, max_length=240)
    interval: str | None = None
    unit_price_minor: int | None = Field(default=None, ge=0, le=10**12)
    quantity: int | None = Field(default=None, ge=1, le=100000)
    discount_percent: int | None = Field(default=None, ge=0, le=100)
    vat_rate_bps: int | None = Field(default=None, ge=0, le=10000)


class InvoiceLineIn(BaseModel):
    product_id: str | None = None
    subscription_id: str | None = None
    name: str | None = Field(default=None, max_length=300)
    quantity: int = Field(default=1, ge=1, le=100000)
    unit_price_minor: int | None = Field(default=None, ge=0, le=10**12)
    discount_percent: int = Field(default=0, ge=0, le=100)
    vat_rate_bps: int | None = Field(default=None, ge=0, le=10000)


class InvoiceIn(BaseModel):
    contact_business_id: str | None = None
    company_id: str | None = None
    subscription_id: str | None = None
    deal_id: str | None = None
    owner_user_id: str | None = None
    currency: str = CURRENCY
    issue_date: datetime | None = None
    due_date: datetime | None = None
    notes: str | None = Field(default=None, max_length=5000)
    line_items: list[InvoiceLineIn] = Field(min_length=1, max_length=100)


class InvoicePatch(BaseModel):
    due_date: datetime | None = None
    notes: str | None = Field(default=None, max_length=5000)
    line_items: list[InvoiceLineIn] | None = Field(default=None, min_length=1, max_length=100)


class PaymentIn(BaseModel):
    invoice_id: str | None = None
    subscription_id: str | None = None
    contact_business_id: str | None = None
    company_id: str | None = None
    owner_user_id: str | None = None
    amount_minor: int = Field(gt=0, le=10**12)
    currency: str = CURRENCY
    method: str = "manual"
    status: str = "succeeded"
    paid_at: datetime | None = None
    external_id: str | None = Field(default=None, max_length=160)
    description: str | None = Field(default=None, max_length=500)


class RefundIn(BaseModel):
    amount_minor: int | None = Field(default=None, gt=0, le=10**12)
    reason: str | None = Field(default=None, max_length=500)


class ExpenseIn(BaseModel):
    category: str = Field(min_length=1, max_length=120)
    vendor: str | None = Field(default=None, max_length=200)
    amount_minor: int = Field(gt=0, le=10**12)
    currency: str = CURRENCY
    expense_date: datetime | None = None
    recurring_interval: str = "none"
    receipt_note: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=5000)
    project_id: str | None = None  # Phase 10 profitability link


class ExpensePatch(BaseModel):
    category: str | None = Field(default=None, min_length=1, max_length=120)
    vendor: str | None = Field(default=None, max_length=200)
    amount_minor: int | None = Field(default=None, gt=0, le=10**12)
    currency: str | None = Field(default=None, min_length=3, max_length=3, pattern=r"^[A-Z]{3}$")
    expense_date: datetime | None = None
    recurring_interval: str | None = None
    receipt_note: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=5000)
    project_id: str | None = None


# ---------- helpers ----------
def contact_name(db: Session, cb_id: str | None) -> str | None:
    if not cb_id:
        return None
    cb = db.get(ContactBusiness, cb_id)
    if not cb or not cb.contact:
        return None
    c = cb.contact
    return f"{c.first_name} {c.last_name}".strip() or c.email


def company_name(db: Session, company_id: str | None) -> str | None:
    if not company_id:
        return None
    company = db.get(Company, company_id)
    return company.name if company else None


def user_name(db: Session, user_id: str | None) -> str | None:
    if not user_id:
        return None
    user = db.get(User, user_id)
    return user.name if user else None


def get_subscription(db, business_id, sub_id) -> Subscription:
    sub = (db.query(Subscription).filter_by(id=sub_id, business_id=business_id)
           .filter(Subscription.deleted_at.is_(None)).first())
    if not sub:
        raise HTTPException(404, "Subscription not found")
    return sub


def get_invoice(db, business_id, invoice_id) -> Invoice:
    inv = (db.query(Invoice).filter_by(id=invoice_id, business_id=business_id)
           .filter(Invoice.deleted_at.is_(None)).first())
    if not inv:
        raise HTTPException(404, "Invoice not found")
    return inv


def get_payment(db, business_id, payment_id) -> Payment:
    pay = (db.query(Payment).filter_by(id=payment_id, business_id=business_id)
           .filter(Payment.deleted_at.is_(None)).first())
    if not pay:
        raise HTTPException(404, "Payment not found")
    return pay


def get_expense(db, business_id, expense_id) -> Expense:
    exp = (db.query(Expense).filter_by(id=expense_id, business_id=business_id)
           .filter(Expense.deleted_at.is_(None)).first())
    if not exp:
        raise HTTPException(404, "Expense not found")
    return exp


def sub_event(db, sub: Subscription, event_type: str, actor_id=None, details=None):
    db.add(SubscriptionEvent(business_id=sub.business_id, subscription_id=sub.id,
                             event_type=event_type, actor_user_id=actor_id,
                             details=json.dumps(details) if details is not None else None))


def finance_timeline(db, business_id, cb_id, company_id, actor_id, event_type, title, details=None):
    if cb_id:
        event(db, business_id, cb_id, actor_id, event_type, title, details, company_id=company_id)


def serialize_subscription(db, sub: Subscription, detail: bool = False) -> dict:
    business = db.get(Business, sub.business_id)
    out = {
        "id": sub.id, "business_id": sub.business_id,
        "business_name": business.name if business else None,
        "contact_business_id": sub.contact_business_id,
        "contact_name": contact_name(db, sub.contact_business_id),
        "company_id": sub.company_id, "company_name": company_name(db, sub.company_id),
        "product_id": sub.product_id, "deal_id": sub.deal_id,
        "owner_user_id": sub.owner_user_id, "owner_name": user_name(db, sub.owner_user_id),
        "name": sub.name, "status": sub.status, "interval": sub.interval,
        "unit_price_minor": sub.unit_price_minor, "quantity": sub.quantity,
        "discount_percent": sub.discount_percent, "currency": sub.currency,
        "vat_rate_bps": sub.vat_rate_bps,
        "period_amount_minor": subscription_period_amount(sub),
        "mrr_minor": subscription_mrr(sub),
        "start_at": iso(sub.start_at), "trial_end_at": iso(sub.trial_end_at),
        "current_period_start": iso(sub.current_period_start),
        "current_period_end": iso(sub.current_period_end),
        "next_billing_at": iso(sub.next_billing_at),
        "cancel_at_period_end": sub.cancel_at_period_end,
        "cancelled_at": iso(sub.cancelled_at), "cancel_reason": sub.cancel_reason,
        "external_subscription_id": sub.external_subscription_id, "source": sub.source,
        "created_at": iso(sub.created_at),
    }
    if detail:
        events = (db.query(SubscriptionEvent).filter_by(subscription_id=sub.id)
                  .order_by(SubscriptionEvent.created_at.desc()).limit(100).all())
        out["events"] = [{"id": e.id, "event_type": e.event_type,
                          "details": json.loads(e.details) if e.details else None,
                          "actor_user_id": e.actor_user_id,
                          "created_at": iso(e.created_at)} for e in events]
    return out


def invoice_balance(inv: Invoice) -> int:
    return max(0, inv.total_minor - inv.amount_paid_minor)


def invoice_is_overdue(inv: Invoice) -> bool:
    return bool(inv.due_date and aware(inv.due_date) < now()
                and inv.status in {"sent", "partially_paid", "overdue"}
                and invoice_balance(inv) > 0)


def serialize_invoice(db, inv: Invoice, detail: bool = False) -> dict:
    business = db.get(Business, inv.business_id)
    out = {
        "id": inv.id, "business_id": inv.business_id,
        "business_name": business.name if business else None,
        "contact_business_id": inv.contact_business_id,
        "contact_name": contact_name(db, inv.contact_business_id),
        "company_id": inv.company_id, "company_name": company_name(db, inv.company_id),
        "subscription_id": inv.subscription_id, "deal_id": inv.deal_id,
        "owner_user_id": inv.owner_user_id, "owner_name": user_name(db, inv.owner_user_id),
        "number": inv.number, "status": inv.status, "currency": inv.currency,
        "issue_date": iso(inv.issue_date), "due_date": iso(inv.due_date),
        "sent_at": iso(inv.sent_at), "paid_at": iso(inv.paid_at),
        "is_overdue": invoice_is_overdue(inv),
        "subtotal_minor": inv.subtotal_minor, "vat_minor": inv.vat_minor,
        "total_minor": inv.total_minor, "amount_paid_minor": inv.amount_paid_minor,
        "balance_minor": invoice_balance(inv),
        "notes": inv.notes, "source": inv.source, "created_at": iso(inv.created_at),
        "line_items": [{
            "id": li.id, "product_id": li.product_id, "subscription_id": li.subscription_id,
            "name": li.name, "quantity": li.quantity, "unit_price_minor": li.unit_price_minor,
            "discount_percent": li.discount_percent, "vat_rate_bps": li.vat_rate_bps,
            "line_subtotal_minor": li.line_subtotal_minor, "line_vat_minor": li.line_vat_minor,
            "line_total_minor": li.line_total_minor,
        } for li in sorted(inv.line_items, key=lambda x: x.sort_order)],
    }
    if detail:
        payments = (db.query(Payment).filter_by(invoice_id=inv.id)
                    .filter(Payment.deleted_at.is_(None))
                    .order_by(Payment.paid_at.desc()).all())
        out["payments"] = [serialize_payment(db, p) for p in payments]
    return out


def serialize_payment(db, pay: Payment) -> dict:
    business = db.get(Business, pay.business_id)
    inv = db.get(Invoice, pay.invoice_id) if pay.invoice_id else None
    sub = db.get(Subscription, pay.subscription_id) if pay.subscription_id else None
    return {
        "id": pay.id, "business_id": pay.business_id,
        "business_name": business.name if business else None,
        "invoice_id": pay.invoice_id, "invoice_number": inv.number if inv else None,
        "subscription_id": pay.subscription_id,
        "subscription_name": sub.name if sub else None,
        "contact_business_id": pay.contact_business_id,
        "contact_name": contact_name(db, pay.contact_business_id),
        "company_id": pay.company_id, "company_name": company_name(db, pay.company_id),
        "owner_user_id": pay.owner_user_id, "owner_name": user_name(db, pay.owner_user_id),
        "amount_minor": pay.amount_minor, "currency": pay.currency,
        "method": pay.method, "status": pay.status, "paid_at": iso(pay.paid_at),
        "external_id": pay.external_id, "refund_of_payment_id": pay.refund_of_payment_id,
        "description": pay.description, "source": pay.source,
        "created_at": iso(pay.created_at),
    }


def serialize_expense(db, exp: Expense) -> dict:
    business = db.get(Business, exp.business_id)
    return {
        "id": exp.id, "business_id": exp.business_id,
        "business_name": business.name if business else None,
        "category": exp.category, "vendor": exp.vendor,
        "amount_minor": exp.amount_minor, "currency": exp.currency,
        "expense_date": iso(exp.expense_date),
        "recurring_interval": exp.recurring_interval,
        "receipt_note": exp.receipt_note, "notes": exp.notes, "source": exp.source,
        "project_id": exp.project_id,
        "created_at": iso(exp.created_at),
    }


def build_invoice_lines(db, business_id, inputs: list[InvoiceLineIn]) -> list[InvoiceLineItem]:
    lines = []
    for idx, item in enumerate(inputs):
        name, price, vat = item.name, item.unit_price_minor, item.vat_rate_bps
        if item.product_id:
            product = get_product(db, business_id, item.product_id)
            name = name or product.name
            price = product.price_minor if price is None else price
            vat = product.vat_rate_bps if vat is None else vat
        if item.subscription_id:
            get_subscription(db, business_id, item.subscription_id)
        if not name:
            raise HTTPException(422, "Invoice line needs a name or product")
        price = price or 0
        vat = vat or 0
        subtotal = net_amount(item.quantity, price, item.discount_percent)
        vat_amount = (subtotal * vat + 5000) // 10000
        lines.append(InvoiceLineItem(
            business_id=business_id, product_id=item.product_id,
            subscription_id=item.subscription_id, name=name, quantity=item.quantity,
            unit_price_minor=price, discount_percent=item.discount_percent,
            vat_rate_bps=vat, line_subtotal_minor=subtotal,
            line_vat_minor=vat_amount, line_total_minor=subtotal + vat_amount,
            sort_order=idx))
    return lines


def allocate_invoice_number(db, business_id: str, issue_date: datetime) -> str:
    seq = db.get(InvoiceSequence, business_id)
    if not seq:
        seq = InvoiceSequence(business_id=business_id, next_number=1)
        db.add(seq)
        db.flush()
    number = seq.next_number
    seq.next_number += 1
    db.flush()
    return f"INV-{aware(issue_date).year}-{number:04d}"


def create_invoice(db, business_id, *, lines: list[InvoiceLineItem], currency="EUR",
                   contact_business_id=None, company_id=None, subscription_id=None,
                   deal_id=None, owner_user_id=None, issue_date=None, due_date=None,
                   notes=None, source="manual", period_start=None,
                   status="draft") -> Invoice:
    issue = aware(issue_date) or now()
    inv = Invoice(
        business_id=business_id, contact_business_id=contact_business_id,
        company_id=company_id, subscription_id=subscription_id, deal_id=deal_id,
        owner_user_id=owner_user_id,
        number=allocate_invoice_number(db, business_id, issue),
        status=status, currency=currency, issue_date=issue,
        due_date=aware(due_date) or (issue + timedelta(days=14)),
        notes=notes, source=source, period_start=aware(period_start),
        subtotal_minor=sum(li.line_subtotal_minor for li in lines),
        vat_minor=sum(li.line_vat_minor for li in lines),
        total_minor=sum(li.line_total_minor for li in lines))
    inv.line_items = lines
    db.add(inv)
    db.flush()
    return inv


def recompute_invoice(db, inv: Invoice):
    """Refresh cached amount_paid + status from payments (net of refunds)."""
    payments = (db.query(Payment).filter_by(invoice_id=inv.id)
                .filter(Payment.deleted_at.is_(None)).all())
    succeeded = sum(p.amount_minor for p in payments if p.status == "succeeded")
    refunded = sum(p.amount_minor for p in payments if p.status == "refunded")
    inv.amount_paid_minor = succeeded - refunded
    if inv.status == "void":
        return
    if refunded > 0 and inv.amount_paid_minor <= 0 and succeeded > 0:
        inv.status = "refunded"
        inv.paid_at = None
    elif inv.total_minor > 0 and inv.amount_paid_minor >= inv.total_minor:
        inv.status = "paid"
        paid_dates = [aware(p.paid_at) for p in payments if p.status == "succeeded"]
        inv.paid_at = max(paid_dates) if paid_dates else now()
    elif inv.amount_paid_minor > 0:
        inv.status = "partially_paid"
        inv.paid_at = None
    elif inv.status in {"paid", "partially_paid", "refunded"}:
        inv.status = "sent" if inv.sent_at else "draft"
        inv.paid_at = None
    if inv.status == "sent" and invoice_is_overdue(inv):
        inv.status = "overdue"
    elif inv.status == "overdue" and not invoice_is_overdue(inv):
        inv.status = "sent"


def create_subscription_record(db, business_id, *, name, interval, unit_price_minor,
                               quantity=1, discount_percent=0, currency="EUR",
                               vat_rate_bps=0, contact_business_id=None, company_id=None,
                               product_id=None, deal_id=None, owner_user_id=None,
                               trial_days=0, start_at=None,
                               external_subscription_id=None, source="manual",
                               actor_id=None) -> Subscription:
    start = aware(start_at) or now()
    trial_end = start + timedelta(days=trial_days) if trial_days else None
    first_billing = trial_end or start
    sub = Subscription(
        business_id=business_id, contact_business_id=contact_business_id,
        company_id=company_id, product_id=product_id, deal_id=deal_id,
        owner_user_id=owner_user_id, name=name,
        status="trial" if trial_days else "active", interval=interval,
        unit_price_minor=unit_price_minor, quantity=quantity,
        discount_percent=discount_percent, currency=currency, vat_rate_bps=vat_rate_bps,
        start_at=start, trial_end_at=trial_end,
        current_period_start=first_billing,
        current_period_end=add_interval(first_billing, interval),
        next_billing_at=first_billing,
        external_subscription_id=external_subscription_id, source=source)
    db.add(sub)
    db.flush()
    sub_event(db, sub, "created", actor_id,
              {"name": name, "interval": interval, "unit_price_minor": unit_price_minor,
               "mrr_minor": subscription_mrr(sub), "trial_days": trial_days})
    return sub


def subscription_invoice_line(sub: Subscription, period_start: datetime) -> InvoiceLineItem:
    subtotal = subscription_period_amount(sub)
    vat = (subtotal * sub.vat_rate_bps + 5000) // 10000
    return InvoiceLineItem(
        business_id=sub.business_id, product_id=sub.product_id, subscription_id=sub.id,
        name=f"{sub.name} ({aware(period_start).strftime('%Y-%m-%d')} – "
             f"{add_interval(period_start, sub.interval).strftime('%Y-%m-%d')})",
        quantity=sub.quantity, unit_price_minor=sub.unit_price_minor,
        discount_percent=sub.discount_percent, vat_rate_bps=sub.vat_rate_bps,
        line_subtotal_minor=subtotal, line_vat_minor=vat,
        line_total_minor=subtotal + vat, sort_order=0)


# ---------- revenue / summary math ----------
def collected_amount(pay: Payment) -> int:
    if pay.status == "succeeded":
        return pay.amount_minor
    if pay.status == "refunded":
        return -pay.amount_minor
    return 0


def finance_summary(db, business_ids: list[str]) -> dict:
    """Summary across the given (already authorized) businesses, grouped by
    currency. Top-level fields mirror the primary currency (EUR if present)."""
    moment = now()
    month_start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    subs = (db.query(Subscription).filter(Subscription.business_id.in_(business_ids))
            .filter(Subscription.deleted_at.is_(None)).all()) if business_ids else []
    invoices = (db.query(Invoice).filter(Invoice.business_id.in_(business_ids))
                .filter(Invoice.deleted_at.is_(None)).all()) if business_ids else []
    payments = (db.query(Payment).filter(Payment.business_id.in_(business_ids))
                .filter(Payment.deleted_at.is_(None)).all()) if business_ids else []
    expenses = (db.query(Expense).filter(Expense.business_id.in_(business_ids))
                .filter(Expense.deleted_at.is_(None)).all()) if business_ids else []

    currencies: dict[str, dict] = defaultdict(lambda: {
        "mrr_minor": 0, "arr_minor": 0, "collected_total_minor": 0,
        "collected_month_minor": 0, "outstanding_minor": 0, "overdue_minor": 0,
        "expenses_total_minor": 0, "expenses_month_minor": 0,
        "profit_total_minor": 0, "profit_month_minor": 0,
        "active_subscriptions": 0, "trial_subscriptions": 0,
        "past_due_subscriptions": 0, "cancelled_last_30d": 0,
        "churn_rate_percent": 0, "expansion_mrr_month_minor": 0,
        "contraction_mrr_month_minor": 0, "monthly_series": []})
    for sub in subs:
        bucket = currencies[sub.currency]
        bucket["mrr_minor"] += subscription_mrr(sub)
        if sub.status in {"active", "past_due"}:
            bucket["active_subscriptions"] += 1
        if sub.status == "trial":
            bucket["trial_subscriptions"] += 1
        if sub.status == "past_due":
            bucket["past_due_subscriptions"] += 1
        if sub.cancelled_at and aware(sub.cancelled_at) >= moment - timedelta(days=30):
            bucket["cancelled_last_30d"] += 1
    for inv in invoices:
        if inv.status in {"sent", "partially_paid", "overdue"}:
            currencies[inv.currency]["outstanding_minor"] += invoice_balance(inv)
            if invoice_is_overdue(inv):
                currencies[inv.currency]["overdue_minor"] += invoice_balance(inv)
    for pay in payments:
        amount = collected_amount(pay)
        if amount == 0:
            continue
        bucket = currencies[pay.currency]
        bucket["collected_total_minor"] += amount
        if aware(pay.paid_at) >= month_start:
            bucket["collected_month_minor"] += amount
    for exp in expenses:
        bucket = currencies[exp.currency]
        bucket["expenses_total_minor"] += exp.amount_minor
        if aware(exp.expense_date) >= month_start:
            bucket["expenses_month_minor"] += exp.amount_minor
    # Expansion/contraction from plan-change events this month.
    if business_ids:
        events = (db.query(SubscriptionEvent)
                  .filter(SubscriptionEvent.business_id.in_(business_ids))
                  .filter_by(event_type="plan_changed")
                  .filter(SubscriptionEvent.created_at >= month_start).all())
        sub_currency = {s.id: s.currency for s in subs}
        for ev in events:
            try:
                delta = int(json.loads(ev.details or "{}").get("mrr_delta_minor", 0))
            except (ValueError, TypeError):
                delta = 0
            bucket = currencies[sub_currency.get(ev.subscription_id, "EUR")]
            if delta > 0:
                bucket["expansion_mrr_month_minor"] += delta
            elif delta < 0:
                bucket["contraction_mrr_month_minor"] += -delta
    # Last-6-months collected series per currency.
    for currency, bucket in currencies.items():
        series = []
        for offset in range(5, -1, -1):
            start = month_start
            for _ in range(offset):
                start = (start - timedelta(days=1)).replace(day=1)
            end = add_interval(start, "monthly")
            total = sum(collected_amount(p) for p in payments
                        if p.currency == currency and start <= aware(p.paid_at) < end)
            series.append({"month": start.strftime("%Y-%m"), "collected_minor": total})
        bucket["monthly_series"] = series
        bucket["arr_minor"] = bucket["mrr_minor"] * 12
        bucket["profit_total_minor"] = bucket["collected_total_minor"] - bucket["expenses_total_minor"]
        bucket["profit_month_minor"] = bucket["collected_month_minor"] - bucket["expenses_month_minor"]
        base = bucket["active_subscriptions"] + bucket["cancelled_last_30d"]
        bucket["churn_rate_percent"] = round(
            bucket["cancelled_last_30d"] * 100 / base, 1) if base else 0

    # Revenue by product: allocate each collected payment across its invoice
    # lines by line-total share; subscription payments go to that product.
    by_product: dict[tuple, dict] = {}
    invoice_by_id = {inv.id: inv for inv in invoices}
    sub_by_id = {s.id: s for s in subs}
    for pay in payments:
        amount = collected_amount(pay)
        if amount == 0:
            continue
        allocations: list[tuple[str | None, str, int]] = []
        inv = invoice_by_id.get(pay.invoice_id) if pay.invoice_id else None
        if inv and inv.line_items and inv.total_minor > 0:
            allocated = 0
            lines = sorted(inv.line_items, key=lambda x: x.sort_order)
            for idx, li in enumerate(lines):
                if idx == len(lines) - 1:
                    share = amount - allocated
                else:
                    share = amount * li.line_total_minor // inv.total_minor
                    allocated += share
                allocations.append((li.product_id, li.name, share))
        elif pay.subscription_id and sub_by_id.get(pay.subscription_id):
            sub = sub_by_id[pay.subscription_id]
            allocations.append((sub.product_id, sub.name, amount))
        else:
            allocations.append((None, "Unattributed", amount))
        for product_id, name, share in allocations:
            key = (product_id, pay.currency)
            row = by_product.setdefault(key, {
                "product_id": product_id, "name": name, "currency": pay.currency,
                "amount_minor": 0})
            row["amount_minor"] += share
    by_person: dict[tuple, dict] = {}
    for pay in payments:
        amount = collected_amount(pay)
        if amount == 0:
            continue
        key = (pay.owner_user_id, pay.currency)
        row = by_person.setdefault(key, {
            "user_id": pay.owner_user_id,
            "name": user_name(db, pay.owner_user_id) or "Unassigned",
            "currency": pay.currency, "amount_minor": 0})
        row["amount_minor"] += amount
    by_business: dict[tuple, dict] = {}
    for pay in payments:
        amount = collected_amount(pay)
        if amount == 0:
            continue
        business = db.get(Business, pay.business_id)
        key = (pay.business_id, pay.currency)
        row = by_business.setdefault(key, {
            "business_id": pay.business_id,
            "business_name": business.name if business else None,
            "currency": pay.currency, "amount_minor": 0, "mrr_minor": 0})
        row["amount_minor"] += amount
    for sub in subs:
        business = db.get(Business, sub.business_id)
        key = (sub.business_id, sub.currency)
        row = by_business.setdefault(key, {
            "business_id": sub.business_id,
            "business_name": business.name if business else None,
            "currency": sub.currency, "amount_minor": 0, "mrr_minor": 0})
        row["mrr_minor"] += subscription_mrr(sub)
    # Revenue per contact (LTV) top list, per currency.
    per_contact: dict[tuple, dict] = {}
    for pay in payments:
        amount = collected_amount(pay)
        if amount == 0 or not pay.contact_business_id:
            continue
        key = (pay.contact_business_id, pay.currency)
        row = per_contact.setdefault(key, {
            "contact_business_id": pay.contact_business_id, "business_id": pay.business_id,
            "contact_name": contact_name(db, pay.contact_business_id),
            "company_name": company_name(db, pay.company_id),
            "currency": pay.currency, "ltv_minor": 0, "mrr_minor": 0})
        row["ltv_minor"] += amount
    for sub in subs:
        if not sub.contact_business_id:
            continue
        key = (sub.contact_business_id, sub.currency)
        row = per_contact.setdefault(key, {
            "contact_business_id": sub.contact_business_id, "business_id": sub.business_id,
            "contact_name": contact_name(db, sub.contact_business_id),
            "company_name": company_name(db, sub.company_id),
            "currency": sub.currency, "ltv_minor": 0, "mrr_minor": 0})
        row["mrr_minor"] += subscription_mrr(sub)

    primary = "EUR" if "EUR" in currencies else (next(iter(currencies)) if currencies else "EUR")
    if primary not in currencies:
        currencies[primary]  # ensure zero bucket exists
    sample = any(getattr(r, "source", None) == "sample_seed"
                 for r in subs + invoices + payments + expenses)
    return {
        "primary_currency": primary,
        "currencies": dict(currencies),
        **currencies[primary],
        "revenue_by_product": sorted(by_product.values(),
                                      key=lambda r: -r["amount_minor"]),
        "revenue_by_person": sorted(by_person.values(),
                                     key=lambda r: -r["amount_minor"]),
        "revenue_by_business": sorted(by_business.values(),
                                       key=lambda r: -r["amount_minor"]),
        "revenue_per_contact": sorted(per_contact.values(),
                                       key=lambda r: -r["ltv_minor"])[:50],
        "sample_data_present": sample,
        "note": "Amounts grouped by currency; no FX conversion applied.",
    }


def contact_finance(db, business_id, cb_id) -> dict:
    cb = get_cb(db, business_id, cb_id)
    subs = (db.query(Subscription).filter_by(business_id=business_id,
                                             contact_business_id=cb_id)
            .filter(Subscription.deleted_at.is_(None))
            .order_by(Subscription.created_at.desc()).all())
    invoices = (db.query(Invoice).filter_by(business_id=business_id,
                                            contact_business_id=cb_id)
                .filter(Invoice.deleted_at.is_(None))
                .order_by(Invoice.issue_date.desc()).all())
    payments = (db.query(Payment).filter_by(business_id=business_id,
                                            contact_business_id=cb_id)
                .filter(Payment.deleted_at.is_(None))
                .order_by(Payment.paid_at.desc()).all())
    per_currency: dict[str, dict] = defaultdict(lambda: {
        "ltv_minor": 0, "total_paid_minor": 0, "mrr_minor": 0,
        "outstanding_minor": 0, "last_payment_at": None, "next_billing_at": None})
    for pay in payments:
        amount = collected_amount(pay)
        bucket = per_currency[pay.currency]
        bucket["ltv_minor"] += amount
        bucket["total_paid_minor"] += amount
        if pay.status == "succeeded" and (
                bucket["last_payment_at"] is None
                or aware(pay.paid_at) > aware(bucket["last_payment_at"])):
            bucket["last_payment_at"] = aware(pay.paid_at)
    for sub in subs:
        bucket = per_currency[sub.currency]
        bucket["mrr_minor"] += subscription_mrr(sub)
        if sub.status in {"trial", "active", "past_due"} and sub.next_billing_at:
            if (bucket["next_billing_at"] is None
                    or aware(sub.next_billing_at) < aware(bucket["next_billing_at"])):
                bucket["next_billing_at"] = aware(sub.next_billing_at)
    for inv in invoices:
        if inv.status in {"sent", "partially_paid", "overdue"}:
            per_currency[inv.currency]["outstanding_minor"] += invoice_balance(inv)
    primary = "EUR" if "EUR" in per_currency else (
        next(iter(per_currency)) if per_currency else "EUR")
    if primary not in per_currency:
        per_currency[primary]
    first_payment = min((aware(p.paid_at) for p in payments if p.status == "succeeded"),
                        default=None)
    bucket = per_currency[primary]
    return {
        "contact_business_id": cb_id, "business_id": business_id,
        "contact_name": contact_name(db, cb_id),
        "company_name": company_name(db, cb.company_id),
        "primary_currency": primary,
        "currencies": {cur: {**vals,
                             "last_payment_at": iso(vals["last_payment_at"]),
                             "next_billing_at": iso(vals["next_billing_at"])}
                       for cur, vals in per_currency.items()},
        "ltv_minor": bucket["ltv_minor"], "total_paid_minor": bucket["total_paid_minor"],
        "mrr_minor": bucket["mrr_minor"], "outstanding_minor": bucket["outstanding_minor"],
        "last_payment_at": iso(bucket["last_payment_at"]),
        "next_billing_at": iso(bucket["next_billing_at"]),
        "customer_since": iso(first_payment or cb.created_at),
        "subscriptions": [serialize_subscription(db, s) for s in subs],
        "invoices": [serialize_invoice(db, i) for i in invoices],
        "payments": [serialize_payment(db, p) for p in payments],
    }


def run_renewals(db, business_id: str, actor_id=None) -> dict:
    """Worker-ready renewal job (idempotent): invoice due subscriptions,
    end trials, apply cancel-at-period-end, mark overdue invoices."""
    moment = now()
    created, trials_ended, cancelled, overdue_marked = 0, 0, 0, 0
    subs = (db.query(Subscription).filter_by(business_id=business_id)
            .filter(Subscription.deleted_at.is_(None))
            .filter(Subscription.status.in_(["trial", "active", "past_due"])).all())
    for sub in subs:
        guard = 0
        while (sub.next_billing_at and aware(sub.next_billing_at) <= moment
               and sub.status in {"trial", "active", "past_due"} and guard < 24):
            guard += 1
            period_start = aware(sub.next_billing_at)
            if sub.cancel_at_period_end and sub.status != "trial":
                sub.status = "cancelled"
                sub.cancelled_at = period_start
                sub.next_billing_at = None
                sub_event(db, sub, "cancelled", actor_id,
                          {"at_period_end": True, "reason": sub.cancel_reason})
                cancelled += 1
                break
            existing = (db.query(Invoice)
                        .filter_by(business_id=business_id, subscription_id=sub.id,
                                   period_start=period_start)
                        .filter(Invoice.deleted_at.is_(None)).first())
            if not existing:
                inv = create_invoice(
                    db, business_id, lines=[subscription_invoice_line(sub, period_start)],
                    currency=sub.currency, contact_business_id=sub.contact_business_id,
                    company_id=sub.company_id, subscription_id=sub.id, deal_id=sub.deal_id,
                    owner_user_id=sub.owner_user_id, issue_date=period_start,
                    due_date=period_start + timedelta(days=14),
                    source="renewal", period_start=period_start, status="sent")
                inv.sent_at = moment
                created += 1
                finance_timeline(db, business_id, sub.contact_business_id, sub.company_id,
                                 actor_id, "invoice_created",
                                 f"Renewal invoice {inv.number} created for {sub.name}",
                                 {"invoice_id": inv.id, "total_minor": inv.total_minor,
                                  "currency": inv.currency})
            if sub.status == "trial":
                sub.status = "active"
                trials_ended += 1
                sub_event(db, sub, "trial_ended", actor_id, {})
            sub.current_period_start = period_start
            sub.current_period_end = add_interval(period_start, sub.interval)
            sub.next_billing_at = sub.current_period_end
            sub_event(db, sub, "renewed", actor_id,
                      {"period_start": period_start.isoformat()})
    invoices = (db.query(Invoice).filter_by(business_id=business_id, status="sent")
                .filter(Invoice.deleted_at.is_(None)).all())
    for inv in invoices:
        if invoice_is_overdue(inv):
            inv.status = "overdue"
            overdue_marked += 1
    db.commit()
    return {"invoices_created": created, "trials_ended": trials_ended,
            "subscriptions_cancelled": cancelled, "invoices_marked_overdue": overdue_marked}


# ---------- subscriptions ----------
@router.get("/api/v1/businesses/{business_id}/subscriptions")
def list_subscriptions(business_id: str, status: str | None = None,
                       contact_business_id: str | None = None,
                       m: Membership = Depends(require_permission("finance.view")),
                       db: Session = Depends(get_db)):
    q = (db.query(Subscription).filter_by(business_id=business_id)
         .filter(Subscription.deleted_at.is_(None)))
    if status:
        q = q.filter_by(status=status)
    if contact_business_id:
        q = q.filter_by(contact_business_id=contact_business_id)
    rows = q.order_by(Subscription.created_at.desc()).limit(500).all()
    return [serialize_subscription(db, s) for s in rows]


@router.post("/api/v1/businesses/{business_id}/subscriptions", status_code=201)
def create_subscription(business_id: str, payload: SubscriptionIn,
                        user: User = Depends(current_user),
                        m: Membership = Depends(require_permission("finance.edit")),
                        db: Session = Depends(get_db)):
    if payload.interval and payload.interval not in SUB_INTERVALS:
        raise HTTPException(422, "Subscription interval must be monthly or yearly")
    name, interval, price = payload.name, payload.interval, payload.unit_price_minor
    currency, vat, trial = payload.currency, payload.vat_rate_bps, payload.trial_days
    if payload.product_id:
        product = get_product(db, business_id, payload.product_id)
        if product.pricing_model not in SUB_INTERVALS:
            raise HTTPException(422, "Product is not a recurring plan")
        name = name or product.name
        interval = interval or product.pricing_model
        price = product.price_minor if price is None else price
        currency = currency or product.currency
        vat = product.vat_rate_bps if vat is None else vat
        trial = product.trial_days if trial is None else trial
    if not name or not interval or price is None:
        raise HTTPException(422, "Subscription needs a product or name, interval and price")
    if payload.contact_business_id:
        get_cb(db, business_id, payload.contact_business_id)
    check_company(db, business_id, payload.company_id)
    check_owner(db, business_id, payload.owner_user_id)
    if payload.deal_id:
        get_deal(db, business_id, payload.deal_id)
    sub = create_subscription_record(
        db, business_id, name=name, interval=interval, unit_price_minor=price,
        quantity=payload.quantity, discount_percent=payload.discount_percent,
        currency=currency or "EUR", vat_rate_bps=vat or 0,
        contact_business_id=payload.contact_business_id, company_id=payload.company_id,
        product_id=payload.product_id, deal_id=payload.deal_id,
        owner_user_id=payload.owner_user_id, trial_days=trial or 0,
        start_at=payload.start_at,
        external_subscription_id=payload.external_subscription_id,
        source="manual", actor_id=user.id)
    invoice = None
    if payload.create_invoice and sub.status == "active":
        invoice = create_invoice(
            db, business_id,
            lines=[subscription_invoice_line(sub, aware(sub.current_period_start))],
            currency=sub.currency, contact_business_id=sub.contact_business_id,
            company_id=sub.company_id, subscription_id=sub.id, deal_id=sub.deal_id,
            owner_user_id=sub.owner_user_id, source="manual",
            period_start=sub.current_period_start)
    finance_timeline(db, business_id, sub.contact_business_id, sub.company_id, user.id,
                     "subscription_created", f"Subscription started: {sub.name}",
                     {"subscription_id": sub.id, "status": sub.status})
    audit(db, business_id=business_id, actor_id=user.id, action="finance.subscription_created",
          entity_type="subscription", entity_id=sub.id)
    db.commit()
    out = serialize_subscription(db, sub, detail=True)
    out["invoice"] = serialize_invoice(db, invoice) if invoice else None
    return out


@router.get("/api/v1/businesses/{business_id}/subscriptions/{sub_id}")
def get_one_subscription(business_id: str, sub_id: str,
                         m: Membership = Depends(require_permission("finance.view")),
                         db: Session = Depends(get_db)):
    return serialize_subscription(db, get_subscription(db, business_id, sub_id), detail=True)


@router.patch("/api/v1/businesses/{business_id}/subscriptions/{sub_id}")
def patch_subscription(business_id: str, sub_id: str, payload: SubscriptionPatch,
                       user: User = Depends(current_user),
                       m: Membership = Depends(require_permission("finance.edit")),
                       db: Session = Depends(get_db)):
    sub = get_subscription(db, business_id, sub_id)
    check_owner(db, business_id, payload.owner_user_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(sub, field, value)
    audit(db, business_id=business_id, actor_id=user.id, action="finance.subscription_updated",
          entity_type="subscription", entity_id=sub.id)
    db.commit()
    return serialize_subscription(db, sub, detail=True)


@router.post("/api/v1/businesses/{business_id}/subscriptions/{sub_id}/pause")
def pause_subscription(business_id: str, sub_id: str,
                       user: User = Depends(current_user),
                       m: Membership = Depends(require_permission("finance.edit")),
                       db: Session = Depends(get_db)):
    sub = get_subscription(db, business_id, sub_id)
    if sub.status not in {"active", "past_due", "trial"}:
        raise HTTPException(422, f"Cannot pause a {sub.status} subscription")
    sub.status = "paused"
    sub_event(db, sub, "paused", user.id, {})
    finance_timeline(db, business_id, sub.contact_business_id, sub.company_id, user.id,
                     "subscription_paused", f"Subscription paused: {sub.name}")
    audit(db, business_id=business_id, actor_id=user.id, action="finance.subscription_paused",
          entity_type="subscription", entity_id=sub.id)
    db.commit()
    return serialize_subscription(db, sub, detail=True)


@router.post("/api/v1/businesses/{business_id}/subscriptions/{sub_id}/resume")
def resume_subscription(business_id: str, sub_id: str,
                        user: User = Depends(current_user),
                        m: Membership = Depends(require_permission("finance.edit")),
                        db: Session = Depends(get_db)):
    sub = get_subscription(db, business_id, sub_id)
    if sub.status != "paused":
        raise HTTPException(422, "Only a paused subscription can resume")
    moment = now()
    sub.status = "active"
    sub.current_period_start = moment
    sub.current_period_end = add_interval(moment, sub.interval)
    sub.next_billing_at = sub.current_period_end
    sub_event(db, sub, "resumed", user.id, {})
    finance_timeline(db, business_id, sub.contact_business_id, sub.company_id, user.id,
                     "subscription_resumed", f"Subscription resumed: {sub.name}")
    audit(db, business_id=business_id, actor_id=user.id, action="finance.subscription_resumed",
          entity_type="subscription", entity_id=sub.id)
    db.commit()
    return serialize_subscription(db, sub, detail=True)


@router.post("/api/v1/businesses/{business_id}/subscriptions/{sub_id}/cancel")
def cancel_subscription(business_id: str, sub_id: str, payload: CancelIn,
                        user: User = Depends(current_user),
                        m: Membership = Depends(require_permission("finance.edit")),
                        db: Session = Depends(get_db)):
    sub = get_subscription(db, business_id, sub_id)
    if sub.status == "cancelled":
        raise HTTPException(422, "Subscription already cancelled")
    sub.cancel_reason = payload.reason
    if payload.at_period_end and sub.status in {"active", "past_due"}:
        sub.cancel_at_period_end = True
        sub_event(db, sub, "cancel_scheduled", user.id, {"reason": payload.reason})
        title = f"Subscription will cancel at period end: {sub.name}"
    else:
        sub.status = "cancelled"
        sub.cancelled_at = now()
        sub.cancel_at_period_end = False
        sub.next_billing_at = None
        sub_event(db, sub, "cancelled", user.id, {"reason": payload.reason})
        title = f"Subscription cancelled: {sub.name}"
    finance_timeline(db, business_id, sub.contact_business_id, sub.company_id, user.id,
                     "subscription_cancelled", title, {"reason": payload.reason})
    audit(db, business_id=business_id, actor_id=user.id, action="finance.subscription_cancelled",
          entity_type="subscription", entity_id=sub.id,
          details={"at_period_end": payload.at_period_end})
    db.commit()
    return serialize_subscription(db, sub, detail=True)


@router.post("/api/v1/businesses/{business_id}/subscriptions/{sub_id}/change-plan")
def change_plan(business_id: str, sub_id: str, payload: ChangePlanIn,
                user: User = Depends(current_user),
                m: Membership = Depends(require_permission("finance.edit")),
                db: Session = Depends(get_db)):
    sub = get_subscription(db, business_id, sub_id)
    if sub.status == "cancelled":
        raise HTTPException(422, "Cannot change a cancelled subscription")
    if payload.interval and payload.interval not in SUB_INTERVALS:
        raise HTTPException(422, "Interval must be monthly or yearly")
    old = {"name": sub.name, "interval": sub.interval,
           "unit_price_minor": sub.unit_price_minor, "quantity": sub.quantity,
           "discount_percent": sub.discount_percent, "mrr_minor": subscription_mrr(sub)}
    if payload.product_id:
        product = get_product(db, business_id, payload.product_id)
        if product.pricing_model not in SUB_INTERVALS:
            raise HTTPException(422, "Product is not a recurring plan")
        sub.product_id = product.id
        sub.name = payload.name or product.name
        sub.interval = payload.interval or product.pricing_model
        sub.unit_price_minor = (product.price_minor if payload.unit_price_minor is None
                                else payload.unit_price_minor)
        sub.vat_rate_bps = (product.vat_rate_bps if payload.vat_rate_bps is None
                            else payload.vat_rate_bps)
    else:
        if payload.name:
            sub.name = payload.name
        if payload.interval:
            sub.interval = payload.interval
        if payload.unit_price_minor is not None:
            sub.unit_price_minor = payload.unit_price_minor
        if payload.vat_rate_bps is not None:
            sub.vat_rate_bps = payload.vat_rate_bps
    if payload.quantity is not None:
        sub.quantity = payload.quantity
    if payload.discount_percent is not None:
        sub.discount_percent = payload.discount_percent
    new_mrr = subscription_mrr(sub)
    sub_event(db, sub, "plan_changed", user.id,
              {"from": old, "to": {"name": sub.name, "interval": sub.interval,
                                   "unit_price_minor": sub.unit_price_minor,
                                   "quantity": sub.quantity,
                                   "discount_percent": sub.discount_percent,
                                   "mrr_minor": new_mrr},
               "mrr_delta_minor": new_mrr - old["mrr_minor"]})
    finance_timeline(db, business_id, sub.contact_business_id, sub.company_id, user.id,
                     "subscription_plan_changed",
                     f"Subscription changed: {old['name']} → {sub.name}")
    audit(db, business_id=business_id, actor_id=user.id, action="finance.subscription_plan_changed",
          entity_type="subscription", entity_id=sub.id)
    db.commit()
    return serialize_subscription(db, sub, detail=True)


@router.post("/api/v1/businesses/{business_id}/deals/{deal_id}/create-finance", status_code=201)
def create_finance_from_deal(business_id: str, deal_id: str,
                             user: User = Depends(current_user),
                             m: Membership = Depends(require_permission("finance.edit")),
                             db: Session = Depends(get_db)):
    """Won deal -> subscriptions (recurring lines) + draft invoice
    (setup fees, one-time lines, first period of non-trial subscriptions)."""
    deal = get_deal(db, business_id, deal_id)
    if deal.status != "won":
        raise HTTPException(422, "Only a won deal can create subscriptions/invoices")
    existing = (db.query(Subscription).filter_by(business_id=business_id, deal_id=deal.id)
                .filter(Subscription.deleted_at.is_(None)).all())
    if existing:
        raise HTTPException(409, "Finance already created for this deal")
    subscriptions, invoice_lines = [], []
    for item in sorted(deal.line_items, key=lambda x: x.sort_order):
        product = db.get(Product, item.product_id) if item.product_id else None
        vat = product.vat_rate_bps if product else 0
        if item.interval in SUB_INTERVALS:
            sub = create_subscription_record(
                db, business_id, name=item.name, interval=item.interval,
                unit_price_minor=item.unit_price_minor, quantity=item.quantity,
                discount_percent=item.discount_percent, currency=deal.currency,
                vat_rate_bps=vat, contact_business_id=deal.contact_business_id,
                company_id=deal.company_id, product_id=item.product_id,
                deal_id=deal.id, owner_user_id=deal.owner_user_id,
                trial_days=item.trial_days, source="won_deal", actor_id=user.id)
            subscriptions.append(sub)
            if item.setup_fee_minor:
                invoice_lines.append(InvoiceLineIn(
                    product_id=item.product_id, subscription_id=sub.id,
                    name=f"{item.name} — setup fee", quantity=item.quantity,
                    unit_price_minor=item.setup_fee_minor, vat_rate_bps=vat))
            if sub.status == "active":
                invoice_lines.append(InvoiceLineIn(
                    product_id=item.product_id, subscription_id=sub.id,
                    name=f"{item.name} — first {item.interval} period",
                    quantity=item.quantity, unit_price_minor=item.unit_price_minor,
                    discount_percent=item.discount_percent, vat_rate_bps=vat))
                sub.next_billing_at = sub.current_period_end
        else:
            invoice_lines.append(InvoiceLineIn(
                product_id=item.product_id, name=item.name, quantity=item.quantity,
                unit_price_minor=item.unit_price_minor,
                discount_percent=item.discount_percent, vat_rate_bps=vat))
            if item.setup_fee_minor:
                invoice_lines.append(InvoiceLineIn(
                    product_id=item.product_id, name=f"{item.name} — setup fee",
                    quantity=item.quantity, unit_price_minor=item.setup_fee_minor,
                    vat_rate_bps=vat))
    invoice = None
    if invoice_lines:
        invoice = create_invoice(
            db, business_id, lines=build_invoice_lines(db, business_id, invoice_lines),
            currency=deal.currency, contact_business_id=deal.contact_business_id,
            company_id=deal.company_id,
            subscription_id=subscriptions[0].id if subscriptions else None,
            deal_id=deal.id, owner_user_id=deal.owner_user_id, source="won_deal")
    if subscriptions:
        deal.subscription_status = "created"
    finance_timeline(db, business_id, deal.contact_business_id, deal.company_id, user.id,
                     "finance_created",
                     f"Won deal converted: {len(subscriptions)} subscription(s)"
                     + (f", invoice {invoice.number}" if invoice else ""),
                     {"deal_id": deal.id})
    audit(db, business_id=business_id, actor_id=user.id, action="finance.created_from_deal",
          entity_type="deal", entity_id=deal.id,
          details={"subscriptions": len(subscriptions),
                   "invoice_id": invoice.id if invoice else None})
    db.commit()
    return {"subscriptions": [serialize_subscription(db, s) for s in subscriptions],
            "invoice": serialize_invoice(db, invoice) if invoice else None}


# ---------- invoices ----------
@router.get("/api/v1/businesses/{business_id}/invoices")
def list_invoices(business_id: str, status: str | None = None,
                  contact_business_id: str | None = None,
                  m: Membership = Depends(require_permission("finance.view")),
                  db: Session = Depends(get_db)):
    q = (db.query(Invoice).filter_by(business_id=business_id)
         .filter(Invoice.deleted_at.is_(None)))
    if status:
        q = q.filter_by(status=status)
    if contact_business_id:
        q = q.filter_by(contact_business_id=contact_business_id)
    rows = q.order_by(Invoice.issue_date.desc()).limit(500).all()
    return [serialize_invoice(db, i) for i in rows]


@router.post("/api/v1/businesses/{business_id}/invoices", status_code=201)
def create_invoice_endpoint(business_id: str, payload: InvoiceIn,
                            user: User = Depends(current_user),
                            m: Membership = Depends(require_permission("finance.edit")),
                            db: Session = Depends(get_db)):
    if payload.contact_business_id:
        get_cb(db, business_id, payload.contact_business_id)
    check_company(db, business_id, payload.company_id)
    check_owner(db, business_id, payload.owner_user_id)
    if payload.subscription_id:
        get_subscription(db, business_id, payload.subscription_id)
    if payload.deal_id:
        get_deal(db, business_id, payload.deal_id)
    inv = create_invoice(
        db, business_id, lines=build_invoice_lines(db, business_id, payload.line_items),
        currency=payload.currency, contact_business_id=payload.contact_business_id,
        company_id=payload.company_id, subscription_id=payload.subscription_id,
        deal_id=payload.deal_id, owner_user_id=payload.owner_user_id,
        issue_date=payload.issue_date, due_date=payload.due_date,
        notes=payload.notes, source="manual")
    finance_timeline(db, business_id, inv.contact_business_id, inv.company_id, user.id,
                     "invoice_created", f"Invoice {inv.number} created",
                     {"invoice_id": inv.id, "total_minor": inv.total_minor,
                      "currency": inv.currency})
    audit(db, business_id=business_id, actor_id=user.id, action="finance.invoice_created",
          entity_type="invoice", entity_id=inv.id)
    db.commit()
    return serialize_invoice(db, inv, detail=True)


@router.get("/api/v1/businesses/{business_id}/invoices/{invoice_id}")
def get_one_invoice(business_id: str, invoice_id: str,
                    m: Membership = Depends(require_permission("finance.view")),
                    db: Session = Depends(get_db)):
    return serialize_invoice(db, get_invoice(db, business_id, invoice_id), detail=True)


@router.patch("/api/v1/businesses/{business_id}/invoices/{invoice_id}")
def patch_invoice(business_id: str, invoice_id: str, payload: InvoicePatch,
                  user: User = Depends(current_user),
                  m: Membership = Depends(require_permission("finance.edit")),
                  db: Session = Depends(get_db)):
    inv = get_invoice(db, business_id, invoice_id)
    if inv.status != "draft":
        raise HTTPException(422, "Only draft invoices can be edited")
    if payload.due_date is not None:
        inv.due_date = aware(payload.due_date)
    if payload.notes is not None:
        inv.notes = payload.notes
    if payload.line_items is not None:
        inv.line_items = build_invoice_lines(db, business_id, payload.line_items)
        inv.subtotal_minor = sum(li.line_subtotal_minor for li in inv.line_items)
        inv.vat_minor = sum(li.line_vat_minor for li in inv.line_items)
        inv.total_minor = sum(li.line_total_minor for li in inv.line_items)
    audit(db, business_id=business_id, actor_id=user.id, action="finance.invoice_updated",
          entity_type="invoice", entity_id=inv.id)
    db.commit()
    return serialize_invoice(db, inv, detail=True)


@router.post("/api/v1/businesses/{business_id}/invoices/{invoice_id}/send")
def send_invoice(business_id: str, invoice_id: str,
                 user: User = Depends(current_user),
                 m: Membership = Depends(require_permission("finance.edit")),
                 db: Session = Depends(get_db)):
    """Mark sent. Actual email delivery arrives with Phase 7 email engine."""
    inv = get_invoice(db, business_id, invoice_id)
    if inv.status != "draft":
        raise HTTPException(422, f"Cannot send a {inv.status} invoice")
    inv.status = "sent"
    inv.sent_at = now()
    recompute_invoice(db, inv)
    finance_timeline(db, business_id, inv.contact_business_id, inv.company_id, user.id,
                     "invoice_sent", f"Invoice {inv.number} marked sent")
    audit(db, business_id=business_id, actor_id=user.id, action="finance.invoice_sent",
          entity_type="invoice", entity_id=inv.id)
    db.commit()
    out = serialize_invoice(db, inv, detail=True)
    out["email_delivery"] = "pending_phase_7"
    return out


@router.post("/api/v1/businesses/{business_id}/invoices/{invoice_id}/void")
def void_invoice(business_id: str, invoice_id: str,
                 user: User = Depends(current_user),
                 m: Membership = Depends(require_permission("finance.edit")),
                 db: Session = Depends(get_db)):
    inv = get_invoice(db, business_id, invoice_id)
    if inv.amount_paid_minor > 0:
        raise HTTPException(422, "Cannot void an invoice with payments; refund first")
    if inv.status in {"void", "paid"}:
        raise HTTPException(422, f"Cannot void a {inv.status} invoice")
    inv.status = "void"
    audit(db, business_id=business_id, actor_id=user.id, action="finance.invoice_voided",
          entity_type="invoice", entity_id=inv.id)
    db.commit()
    return serialize_invoice(db, inv, detail=True)


def money_text(minor: int, currency: str) -> str:
    return f"{minor / 100:,.2f} {currency}"


@router.get("/api/v1/businesses/{business_id}/invoices/{invoice_id}/pdf")
def invoice_pdf(business_id: str, invoice_id: str,
                m: Membership = Depends(require_permission("finance.view")),
                db: Session = Depends(get_db)):
    inv = get_invoice(db, business_id, invoice_id)
    business = db.get(Business, business_id)
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    font, bold = "Helvetica", "Helvetica-Bold"
    dejavu = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    dejavu_bold = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    if os.path.exists(dejavu) and os.path.exists(dejavu_bold):
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        if "DejaVu" not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont("DejaVu", dejavu))
            pdfmetrics.registerFont(TTFont("DejaVu-Bold", dejavu_bold))
        font, bold = "DejaVu", "DejaVu-Bold"
    width, height = A4
    y = height - 56
    pdf.setFont(bold, 20)
    pdf.drawString(48, y, business.name if business else "Invoice")
    pdf.setFont(font, 11)
    pdf.drawRightString(width - 48, y, f"Invoice {inv.number}")
    y -= 22
    pdf.drawRightString(width - 48, y, f"Issued: {aware(inv.issue_date).strftime('%Y-%m-%d')}")
    if inv.due_date:
        y -= 16
        pdf.drawRightString(width - 48, y, f"Due: {aware(inv.due_date).strftime('%Y-%m-%d')}")
    y -= 8
    billed = company_name(db, inv.company_id) or contact_name(db, inv.contact_business_id)
    if billed:
        pdf.setFont(bold, 11)
        pdf.drawString(48, y, "Billed to")
        pdf.setFont(font, 11)
        pdf.drawString(48, y - 16, billed)
        y -= 40
    y -= 16
    pdf.setFont(bold, 10)
    pdf.drawString(48, y, "Description")
    pdf.drawRightString(width - 220, y, "Qty")
    pdf.drawRightString(width - 130, y, "Unit")
    pdf.drawRightString(width - 48, y, "Total")
    pdf.line(48, y - 6, width - 48, y - 6)
    y -= 24
    pdf.setFont(font, 10)
    for li in sorted(inv.line_items, key=lambda x: x.sort_order):
        pdf.drawString(48, y, li.name[:64])
        pdf.drawRightString(width - 220, y, str(li.quantity))
        pdf.drawRightString(width - 130, y, money_text(li.unit_price_minor, inv.currency))
        pdf.drawRightString(width - 48, y, money_text(li.line_total_minor, inv.currency))
        y -= 18
        if y < 140:
            pdf.showPage()
            y = height - 56
            pdf.setFont(font, 10)
    y -= 8
    pdf.line(width - 260, y, width - 48, y)
    for label, amount in [("Subtotal", inv.subtotal_minor), ("VAT", inv.vat_minor),
                          ("Total", inv.total_minor), ("Paid", inv.amount_paid_minor),
                          ("Balance", invoice_balance(inv))]:
        y -= 18
        pdf.setFont(bold if label in {"Total", "Balance"} else font, 11)
        pdf.drawString(width - 260, y, label)
        pdf.drawRightString(width - 48, y, money_text(amount, inv.currency))
    if inv.notes:
        y -= 36
        pdf.setFont(font, 10)
        pdf.drawString(48, y, inv.notes[:110])
    pdf.setFont(font, 9)
    pdf.drawString(48, 40, f"Status: {inv.status}")
    pdf.showPage()
    pdf.save()
    return Response(content=buffer.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition":
                             f'attachment; filename="{inv.number}.pdf"'})


# ---------- payments ----------
@router.get("/api/v1/businesses/{business_id}/payments")
def list_payments(business_id: str, status: str | None = None,
                  contact_business_id: str | None = None,
                  m: Membership = Depends(require_permission("finance.view")),
                  db: Session = Depends(get_db)):
    q = (db.query(Payment).filter_by(business_id=business_id)
         .filter(Payment.deleted_at.is_(None)))
    if status:
        q = q.filter_by(status=status)
    if contact_business_id:
        q = q.filter_by(contact_business_id=contact_business_id)
    rows = q.order_by(Payment.paid_at.desc()).limit(500).all()
    return [serialize_payment(db, p) for p in rows]


@router.post("/api/v1/businesses/{business_id}/payments", status_code=201)
def create_payment(business_id: str, payload: PaymentIn,
                   user: User = Depends(current_user),
                   m: Membership = Depends(require_permission("finance.edit")),
                   db: Session = Depends(get_db)):
    if payload.method not in PAYMENT_METHODS:
        raise HTTPException(422, "Invalid payment method")
    if payload.status not in PAYMENT_STATUSES:
        raise HTTPException(422, "Invalid payment status")
    if payload.external_id:
        existing = (db.query(Payment)
                    .filter_by(business_id=business_id, external_id=payload.external_id)
                    .filter(Payment.deleted_at.is_(None)).first())
        if existing:
            return serialize_payment(db, existing)  # idempotent replay
    inv = get_invoice(db, business_id, payload.invoice_id) if payload.invoice_id else None
    sub = (get_subscription(db, business_id, payload.subscription_id)
           if payload.subscription_id else None)
    if inv and inv.status == "void":
        raise HTTPException(422, "Cannot pay a void invoice")
    if inv and payload.currency != inv.currency:
        raise HTTPException(422, "Payment currency must match invoice currency")
    if sub and payload.currency != sub.currency:
        raise HTTPException(422, "Payment currency must match subscription currency")
    if inv and payload.status == "succeeded" and payload.amount_minor > invoice_balance(inv):
        raise HTTPException(422, "Payment exceeds invoice balance")
    cb_id = payload.contact_business_id or (inv.contact_business_id if inv else None) \
        or (sub.contact_business_id if sub else None)
    company_id = payload.company_id or (inv.company_id if inv else None) \
        or (sub.company_id if sub else None)
    owner_id = payload.owner_user_id or (inv.owner_user_id if inv else None) \
        or (sub.owner_user_id if sub else None)
    if cb_id:
        get_cb(db, business_id, cb_id)
    check_company(db, business_id, company_id)
    check_owner(db, business_id, owner_id)
    pay = Payment(
        business_id=business_id, invoice_id=payload.invoice_id,
        subscription_id=payload.subscription_id or (inv.subscription_id if inv else None),
        contact_business_id=cb_id, company_id=company_id, owner_user_id=owner_id,
        amount_minor=payload.amount_minor, currency=payload.currency,
        method=payload.method, status=payload.status,
        paid_at=aware(payload.paid_at) or now(), external_id=payload.external_id,
        description=payload.description, source="manual")
    db.add(pay)
    db.flush()
    linked_sub = sub or (get_subscription(db, business_id, pay.subscription_id)
                         if pay.subscription_id else None)
    if payload.status == "failed" and linked_sub:
        linked_sub.status = "past_due"
        attempts = (db.query(Payment)
                    .filter_by(subscription_id=linked_sub.id, status="failed").count())
        sub_event(db, linked_sub, "payment_failed", user.id,
                  {"payment_id": pay.id, "amount_minor": pay.amount_minor})
        from ..notification_service import notify_business_role
        notify_business_role(db, business_id, {"manager", "finance"},
            notification_type="payment_failed",
            title=f"Payment failed: {linked_sub.name}",
            body=f"{money_text(pay.amount_minor, pay.currency)} failed; subscription is past due.",
            entity_type="subscription", entity_id=linked_sub.id,
            link_url="/finance", dedupe_key=f"payment-failed:{pay.id}")
        sub_event(db, linked_sub, "dunning", user.id,
                  {"attempt": attempts, "next_action": "retry_payment",
                   "note": "Automated dunning emails arrive with Phase 7/9"})
    if payload.status == "succeeded" and linked_sub and linked_sub.status == "past_due":
        linked_sub.status = "active"
        sub_event(db, linked_sub, "payment_recovered", user.id, {"payment_id": pay.id})
    if inv:
        recompute_invoice(db, inv)
    title = (f"Payment {payload.status}: {money_text(pay.amount_minor, pay.currency)}"
             + (f" for {inv.number}" if inv else ""))
    finance_timeline(db, business_id, cb_id, company_id, user.id,
                     f"payment_{payload.status}", title, {"payment_id": pay.id})
    audit(db, business_id=business_id, actor_id=user.id, action="finance.payment_created",
          entity_type="payment", entity_id=pay.id,
          details={"status": pay.status, "amount_minor": pay.amount_minor,
                   "currency": pay.currency})
    if pay.status == "failed" and not linked_sub:
        from ..notification_service import notify_business_role
        notify_business_role(db, business_id, {"manager", "finance"},
            notification_type="payment_failed",
            title="Payment failed",
            body=f"{money_text(pay.amount_minor, pay.currency)} failed.",
            entity_type="payment", entity_id=pay.id, link_url="/finance",
            dedupe_key=f"payment-failed:{pay.id}")
    if pay.status in ("succeeded", "failed"):
        emit_event(db, business_id, f"payment_{pay.status}",
                   {"contact_business_id": cb_id, "deal_id": inv.deal_id if inv else (linked_sub.deal_id if linked_sub else None),
                    "payment_id": pay.id, "invoice_id": pay.invoice_id,
                    "subscription_id": pay.subscription_id,
                    "product_id": linked_sub.product_id if linked_sub else None},
                   event_key=f"payment_{pay.status}:{pay.id}", actor_id=user.id)
    db.commit()
    return serialize_payment(db, pay)


@router.post("/api/v1/businesses/{business_id}/payments/{payment_id}/refund", status_code=201)
def refund_payment(business_id: str, payment_id: str, payload: RefundIn,
                   user: User = Depends(current_user),
                   m: Membership = Depends(require_permission("finance.edit")),
                   db: Session = Depends(get_db)):
    original = get_payment(db, business_id, payment_id)
    if original.status != "succeeded":
        raise HTTPException(422, "Only a succeeded payment can be refunded")
    already = sum(p.amount_minor for p in
                  db.query(Payment).filter_by(refund_of_payment_id=original.id,
                                              status="refunded")
                  .filter(Payment.deleted_at.is_(None)).all())
    amount = payload.amount_minor or (original.amount_minor - already)
    if amount <= 0 or amount > original.amount_minor - already:
        raise HTTPException(422, "Refund exceeds refundable amount")
    refund = Payment(
        business_id=business_id, invoice_id=original.invoice_id,
        subscription_id=original.subscription_id,
        contact_business_id=original.contact_business_id,
        company_id=original.company_id, owner_user_id=original.owner_user_id,
        amount_minor=amount, currency=original.currency, method=original.method,
        status="refunded", paid_at=now(), refund_of_payment_id=original.id,
        description=payload.reason or "Refund", source="manual")
    db.add(refund)
    db.flush()
    if original.invoice_id:
        recompute_invoice(db, get_invoice(db, business_id, original.invoice_id))
    finance_timeline(db, business_id, original.contact_business_id, original.company_id,
                     user.id, "payment_refunded",
                     f"Refund: {money_text(amount, original.currency)}",
                     {"payment_id": refund.id, "refund_of": original.id})
    audit(db, business_id=business_id, actor_id=user.id, action="finance.payment_refunded",
          entity_type="payment", entity_id=refund.id,
          details={"refund_of": original.id, "amount_minor": amount})
    db.commit()
    return serialize_payment(db, refund)


# ---------- expenses ----------
@router.get("/api/v1/businesses/{business_id}/expenses")
def list_expenses(business_id: str, category: str | None = None,
                  m: Membership = Depends(require_permission("finance.view")),
                  db: Session = Depends(get_db)):
    q = (db.query(Expense).filter_by(business_id=business_id)
         .filter(Expense.deleted_at.is_(None)))
    if category:
        q = q.filter_by(category=category)
    rows = q.order_by(Expense.expense_date.desc()).limit(500).all()
    return [serialize_expense(db, e) for e in rows]


@router.post("/api/v1/businesses/{business_id}/expenses", status_code=201)
def create_expense(business_id: str, payload: ExpenseIn,
                   user: User = Depends(current_user),
                   m: Membership = Depends(require_permission("finance.edit")),
                   db: Session = Depends(get_db)):
    if payload.recurring_interval not in EXPENSE_INTERVALS:
        raise HTTPException(422, "Invalid recurring interval")
    if payload.project_id:
        from ..models import Project as _Project
        if not db.query(_Project).filter_by(id=payload.project_id,
                                            business_id=business_id).first():
            raise HTTPException(422, "project_id not found in this business")
    exp = Expense(business_id=business_id, category=payload.category,
                  vendor=payload.vendor, amount_minor=payload.amount_minor,
                  currency=payload.currency,
                  expense_date=aware(payload.expense_date) or now(),
                  recurring_interval=payload.recurring_interval,
                  receipt_note=payload.receipt_note, notes=payload.notes,
                  project_id=payload.project_id, source="manual", created_by_user_id=user.id)
    db.add(exp)
    db.flush()
    audit(db, business_id=business_id, actor_id=user.id, action="finance.expense_created",
          entity_type="expense", entity_id=exp.id)
    db.commit()
    return serialize_expense(db, exp)


@router.patch("/api/v1/businesses/{business_id}/expenses/{expense_id}")
def patch_expense(business_id: str, expense_id: str, payload: ExpensePatch,
                  user: User = Depends(current_user),
                  m: Membership = Depends(require_permission("finance.edit")),
                  db: Session = Depends(get_db)):
    exp = get_expense(db, business_id, expense_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("recurring_interval") and data["recurring_interval"] not in EXPENSE_INTERVALS:
        raise HTTPException(422, "Invalid recurring interval")
    if data.get("project_id"):
        from ..models import Project as _Project
        if not db.query(_Project).filter_by(id=data["project_id"],
                                            business_id=business_id).first():
            raise HTTPException(422, "project_id not found in this business")
    for field, value in data.items():
        setattr(exp, field, aware(value) if field == "expense_date" else value)
    audit(db, business_id=business_id, actor_id=user.id, action="finance.expense_updated",
          entity_type="expense", entity_id=exp.id)
    db.commit()
    return serialize_expense(db, exp)


@router.delete("/api/v1/businesses/{business_id}/expenses/{expense_id}")
def delete_expense(business_id: str, expense_id: str,
                   user: User = Depends(current_user),
                   m: Membership = Depends(require_permission("finance.edit")),
                   db: Session = Depends(get_db)):
    exp = get_expense(db, business_id, expense_id)
    exp.deleted_at = now()
    audit(db, business_id=business_id, actor_id=user.id, action="finance.expense_deleted",
          entity_type="expense", entity_id=exp.id)
    db.commit()
    return {"deleted": True, "id": exp.id}


# ---------- summary / contact finance / renewals ----------
@router.get("/api/v1/businesses/{business_id}/finance/summary")
def business_finance_summary(business_id: str,
                             m: Membership = Depends(require_permission("finance.view")),
                             db: Session = Depends(get_db)):
    business = db.get(Business, business_id)
    out = finance_summary(db, [business_id])
    out.update({"business_id": business_id,
                "business_name": business.name if business else None})
    return out


@router.get("/api/v1/businesses/{business_id}/contacts/{cb_id}/finance")
def contact_finance_endpoint(business_id: str, cb_id: str,
                             m: Membership = Depends(require_permission("finance.view")),
                             db: Session = Depends(get_db)):
    return contact_finance(db, business_id, cb_id)


@router.post("/api/v1/businesses/{business_id}/finance/run-renewals")
def run_renewals_endpoint(business_id: str,
                          user: User = Depends(current_user),
                          m: Membership = Depends(require_permission("finance.edit")),
                          db: Session = Depends(get_db)):
    result = run_renewals(db, business_id, actor_id=user.id)
    audit(db, business_id=business_id, actor_id=user.id, action="finance.renewals_run",
          entity_type="business", entity_id=business_id, details=result)
    db.commit()
    return result


def authorized_finance_business_ids(db, user) -> list[str]:
    memberships = (db.query(Membership).filter_by(user_id=user.id)
                   .join(Business, Business.id == Membership.business_id)
                   .filter(Business.deleted_at.is_(None)).all())
    return [m.business_id for m in memberships
            if has_permission(m.role, "finance.view")]


@router.get("/api/v1/finance/summary")
def all_finance_summary(user: User = Depends(current_user),
                        db: Session = Depends(get_db)):
    return finance_summary(db, authorized_finance_business_ids(db, user))


@router.get("/api/v1/finance/{collection}")
def all_finance_collection(collection: str, user: User = Depends(current_user),
                           db: Session = Depends(get_db)):
    """All-businesses aggregate lists (only finance.view businesses)."""
    business_ids = authorized_finance_business_ids(db, user)
    if not business_ids:
        return []
    models = {"subscriptions": (Subscription, serialize_subscription,
                                Subscription.created_at),
              "invoices": (Invoice, serialize_invoice, Invoice.issue_date),
              "payments": (Payment, serialize_payment, Payment.paid_at),
              "expenses": (Expense, serialize_expense, Expense.expense_date)}
    if collection not in models:
        raise HTTPException(404, "Unknown finance collection")
    model, serializer, order = models[collection]
    rows = (db.query(model).filter(model.business_id.in_(business_ids))
            .filter(model.deleted_at.is_(None))
            .order_by(order.desc()).limit(500).all())
    return [serializer(db, row) for row in rows]
