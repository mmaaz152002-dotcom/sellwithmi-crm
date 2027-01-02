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
from typing import Any
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload, selectinload
from ..audit import audit
from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..finance_import import MAX_FILE_BYTES, parse_import_file
from ..finance_ledger import (CURRENCIES as LEDGER_CURRENCIES, RECURRING_INTERVALS,
                              derived_payment_category, ensure_category,
                              ensure_default_categories, expense_display_status,
                              expense_item, is_manual_payment, ledger_query,
                              normalize_name, payment_item, serialize_category)
from ..models import (Business, Company, Contact, ContactBusiness, Deal, Expense, FinanceCategory,
                      Invoice, InvoiceLineItem, InvoiceSequence, Membership, Payment,
                      Product, Subscription, SubscriptionEvent, User)
from ..permissions import has_permission
from ..deal_payments import (deal_outstanding_by_currency,
                             reconcile_deal_payments_to_invoice,
                             sync_deal_payment_status)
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
    deal_id: str | None = None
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
    category: str | None = Field(default=None, max_length=120)
    account: str | None = Field(default=None, max_length=200)
    counterparty: str | None = Field(default=None, max_length=200)
    recurring_interval: str = "none"


class RefundIn(BaseModel):
    amount_minor: int | None = Field(default=None, gt=0, le=10**12)
    reason: str | None = Field(default=None, max_length=500)


class ExpenseIn(BaseModel):
    category: str = Field(min_length=1, max_length=120)
    title: str | None = Field(default=None, max_length=500)
    vendor: str | None = Field(default=None, max_length=200)
    account: str | None = Field(default=None, max_length=200)
    status: str = "paid"  # paid|pending|overdue
    due_date: datetime | None = None
    paid_at: datetime | None = None
    method: str | None = Field(default=None, max_length=30)
    amount_minor: int = Field(gt=0, le=10**12)
    currency: str = CURRENCY
    expense_date: datetime | None = None
    recurring_interval: str = "none"
    receipt_note: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=5000)
    project_id: str | None = None  # Phase 10 profitability link


class ExpensePatch(BaseModel):
    category: str | None = Field(default=None, min_length=1, max_length=120)
    title: str | None = Field(default=None, max_length=500)
    vendor: str | None = Field(default=None, max_length=200)
    account: str | None = Field(default=None, max_length=200)
    status: str | None = None
    due_date: datetime | None = None
    paid_at: datetime | None = None
    method: str | None = Field(default=None, max_length=30)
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
        "deal_id": getattr(pay, "deal_id", None),
        "contact_business_id": pay.contact_business_id,
        "contact_name": contact_name(db, pay.contact_business_id),
        "company_id": pay.company_id, "company_name": company_name(db, pay.company_id),
        "owner_user_id": pay.owner_user_id, "owner_name": user_name(db, pay.owner_user_id),
        "amount_minor": pay.amount_minor, "currency": pay.currency,
        "method": pay.method, "status": pay.status, "paid_at": iso(pay.paid_at),
        "external_id": pay.external_id, "refund_of_payment_id": pay.refund_of_payment_id,
        "description": pay.description, "source": pay.source,
        "category": derived_payment_category(pay), "account": pay.account,
        "counterparty": pay.counterparty,
        "recurring_interval": pay.recurring_interval or "none",
        "created_at": iso(pay.created_at),
    }


def serialize_expense(db, exp: Expense) -> dict:
    business = db.get(Business, exp.business_id)
    return {
        "id": exp.id, "business_id": exp.business_id,
        "business_name": business.name if business else None,
        "category": exp.category, "title": exp.title, "vendor": exp.vendor,
        "account": exp.account, "status": expense_display_status(exp),
        "due_date": iso(exp.due_date), "paid_at": iso(exp.paid_at),
        "method": exp.method,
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


def finance_summary(db, business_ids: list[str], preloaded: dict | None = None) -> dict:
    """Summary across the given (already authorized) businesses, grouped by
    currency. Top-level fields mirror the primary currency (EUR if present)."""
    moment = now()
    month_start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if preloaded is not None:
        # Dashboard passes its already-loaded column rows so the same
        # tables are not hydrated three times per request.
        subs, invoices = preloaded["subs"], preloaded["invoices"]
        payments, expenses = preloaded["payments"], preloaded["expenses"]
    else:
        subs = (db.query(Subscription).filter(Subscription.business_id.in_(business_ids))
                .filter(Subscription.deleted_at.is_(None)).all()) if business_ids else []
        invoices = (db.query(Invoice).options(selectinload(Invoice.line_items))
                    .filter(Invoice.business_id.in_(business_ids))
                    .filter(Invoice.deleted_at.is_(None)).all()) if business_ids else []
        payments = (db.query(Payment).filter(Payment.business_id.in_(business_ids))
                    .filter(Payment.deleted_at.is_(None)).all()) if business_ids else []
        expenses = (db.query(Expense).filter(Expense.business_id.in_(business_ids))
                    .filter(Expense.deleted_at.is_(None)).all()) if business_ids else []
    # Display names preloaded in bulk (per-payment db.get was an N+1).
    _cb_ids = list({pay.contact_business_id for pay in payments
                    if pay.contact_business_id} |
                   {sub.contact_business_id for sub in subs if sub.contact_business_id})
    _contact_names = {}
    for cb_id, first, last, email in (
            db.query(ContactBusiness.id, Contact.first_name,
                     Contact.last_name, Contact.email)
            .outerjoin(Contact, Contact.id == ContactBusiness.contact_id)
            .filter(ContactBusiness.id.in_(_cb_ids or ["-"]))):
        _contact_names[cb_id] = (f"{first or ''} {last or ''}".strip() or email)
    _company_ids = list({pay.company_id for pay in payments if pay.company_id} |
                        {sub.company_id for sub in subs if sub.company_id})
    _company_names = {c.id: c.name for c in db.query(Company).filter(
        Company.id.in_(_company_ids or ["-"])).all()}
    _user_ids = list({pay.owner_user_id for pay in payments if pay.owner_user_id})
    _user_names = {u.id: u.name for u in db.query(User).filter(
        User.id.in_(_user_ids or ["-"])).all()}
    _business_names = {b.id: b.name for b in db.query(Business).filter(
        Business.id.in_(business_ids or ["-"])).all()}

    currencies: dict[str, dict] = defaultdict(lambda: {
        "mrr_minor": 0, "arr_minor": 0, "collected_total_minor": 0,
        "collected_month_minor": 0, "outstanding_minor": 0, "overdue_minor": 0,
        "won_deal_outstanding_minor": 0,
        "expenses_total_minor": 0, "expenses_month_minor": 0,
        "pending_income_minor": 0, "pending_income_month_minor": 0,
        "pending_expenses_minor": 0, "pending_expenses_month_minor": 0,
        "overdue_expenses_minor": 0, "overdue_expenses_month_minor": 0,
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
    # Won-but-unpaid deals are outstanding too, unless an open invoice
    # for the deal already counts that balance above (no double count).
    for currency, amount in deal_outstanding_by_currency(
            db, business_ids).items():
        currencies[currency]["outstanding_minor"] += amount
        currencies[currency]["won_deal_outstanding_minor"] += amount
    for pay in payments:
        bucket = currencies[pay.currency]
        if pay.status == "pending":
            bucket["pending_income_minor"] += pay.amount_minor
            if aware(pay.paid_at) >= month_start:
                bucket["pending_income_month_minor"] += pay.amount_minor
            continue
        amount = collected_amount(pay)
        if amount == 0:
            continue
        bucket["collected_total_minor"] += amount
        if aware(pay.paid_at) >= month_start:
            bucket["collected_month_minor"] += amount
    for exp in expenses:
        # Only paid expenses count toward expenses/profit; pending and
        # overdue are reported separately (never silently in profit).
        bucket = currencies[exp.currency]
        status = expense_display_status(exp, moment)
        in_month = aware(exp.expense_date) >= month_start
        if status == "paid":
            bucket["expenses_total_minor"] += exp.amount_minor
            if in_month:
                bucket["expenses_month_minor"] += exp.amount_minor
        elif status == "pending":
            bucket["pending_expenses_minor"] += exp.amount_minor
            if in_month:
                bucket["pending_expenses_month_minor"] += exp.amount_minor
        elif status == "overdue":
            bucket["overdue_expenses_minor"] += exp.amount_minor
            if in_month:
                bucket["overdue_expenses_month_minor"] += exp.amount_minor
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
    # Last-6-months collected series per currency (single-pass buckets).
    _collected_by_month: dict[tuple, int] = defaultdict(int)
    for p in payments:
        if p.paid_at:
            _d = aware(p.paid_at)
            _collected_by_month[((_d.year, _d.month), p.currency)] += collected_amount(p)
    _spent_by_month: dict[tuple, int] = defaultdict(int)
    for e in expenses:
        if e.expense_date and expense_display_status(e, moment) == "paid":
            _d = aware(e.expense_date)
            _spent_by_month[((_d.year, _d.month), e.currency)] += e.amount_minor
    for currency, bucket in currencies.items():
        series = []
        for offset in range(5, -1, -1):
            start = month_start
            for _ in range(offset):
                start = (start - timedelta(days=1)).replace(day=1)
            total = _collected_by_month.get(((start.year, start.month), currency), 0)
            spent = _spent_by_month.get(((start.year, start.month), currency), 0)
            series.append({"month": start.strftime("%Y-%m"),
                           "collected_minor": total, "income_minor": total,
                           "expenses_minor": spent, "net_minor": total - spent})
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
            "name": _user_names.get(pay.owner_user_id) or "Unassigned",
            "currency": pay.currency, "amount_minor": 0})
        row["amount_minor"] += amount
    by_business: dict[tuple, dict] = {}
    for pay in payments:
        amount = collected_amount(pay)
        if amount == 0:
            continue
        key = (pay.business_id, pay.currency)
        row = by_business.setdefault(key, {
            "business_id": pay.business_id,
            "business_name": _business_names.get(pay.business_id),
            "currency": pay.currency, "amount_minor": 0, "mrr_minor": 0})
        row["amount_minor"] += amount
    for sub in subs:
        key = (sub.business_id, sub.currency)
        row = by_business.setdefault(key, {
            "business_id": sub.business_id,
            "business_name": _business_names.get(sub.business_id),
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
            "contact_name": _contact_names.get(pay.contact_business_id),
            "company_name": _company_names.get(pay.company_id),
            "currency": pay.currency, "ltv_minor": 0, "mrr_minor": 0})
        row["ltv_minor"] += amount
    for sub in subs:
        if not sub.contact_business_id:
            continue
        key = (sub.contact_business_id, sub.currency)
        row = per_contact.setdefault(key, {
            "contact_business_id": sub.contact_business_id, "business_id": sub.business_id,
            "contact_name": _contact_names.get(sub.contact_business_id),
            "company_name": _company_names.get(sub.company_id),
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
        "outstanding_minor": 0, "won_deal_outstanding_minor": 0,
        "last_payment_at": None, "next_billing_at": None})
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
    for currency, amount in deal_outstanding_by_currency(
            db, [business_id], contact_business_id=cb_id).items():
        per_currency[currency]["outstanding_minor"] += amount
        per_currency[currency]["won_deal_outstanding_minor"] += amount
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
        "won_deal_outstanding_minor": bucket["won_deal_outstanding_minor"],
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
    (setup fees, one-time lines, first period of non-trial subscriptions).

    Subscriptions already created by marking the deal paid are reused
    (only the invoice is created then; paying it reconciles against the
    deal payment instead of double-counting). A second invoice for the
    deal is still a 409."""
    deal = get_deal(db, business_id, deal_id)
    if deal.status != "won":
        raise HTTPException(422, "Only a won deal can create subscriptions/invoices")
    existing = (db.query(Subscription).filter_by(business_id=business_id, deal_id=deal.id)
                .filter(Subscription.deleted_at.is_(None)).all())
    existing_invoice = (db.query(Invoice).filter_by(business_id=business_id,
                                                     deal_id=deal.id)
                        .filter(Invoice.deleted_at.is_(None),
                                Invoice.status != "void").first())
    if existing_invoice:
        raise HTTPException(409, "Finance already created for this deal")
    subscriptions, invoice_lines = [], []
    _used_sub_ids: set[str] = set()
    for item in sorted(deal.line_items, key=lambda x: x.sort_order):
        product = db.get(Product, item.product_id) if item.product_id else None
        vat = product.vat_rate_bps if product else 0
        if item.interval in SUB_INTERVALS:
            sub = next((cand for cand in existing
                        if cand.id not in _used_sub_ids
                        and cand.status != "cancelled"
                        and cand.product_id == item.product_id
                        and cand.interval == item.interval
                        and cand.name == item.name
                        and cand.unit_price_minor == item.unit_price_minor
                        and cand.quantity == item.quantity
                        and cand.discount_percent == item.discount_percent),
                       None)
            if sub is None:
                sub = create_subscription_record(
                    db, business_id, name=item.name, interval=item.interval,
                    unit_price_minor=item.unit_price_minor, quantity=item.quantity,
                    discount_percent=item.discount_percent, currency=deal.currency,
                    vat_rate_bps=vat, contact_business_id=deal.contact_business_id,
                    company_id=deal.company_id, product_id=item.product_id,
                    deal_id=deal.id, owner_user_id=deal.owner_user_id,
                    trial_days=item.trial_days, source="won_deal", actor_id=user.id)
            _used_sub_ids.add(sub.id)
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
        deal.subscription_status = (
            "active" if (getattr(deal, "payment_status", None)
                         in ("partial", "paid")) else "created")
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
    if payload.currency not in LEDGER_CURRENCIES:
        raise HTTPException(422, "Currency must be HUF, EUR or USD")
    if payload.recurring_interval not in RECURRING_INTERVALS:
        raise HTTPException(422, "Invalid recurring interval")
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
    deal = None
    deal_id = payload.deal_id or (inv.deal_id if inv else None) \
        or (sub.deal_id if sub else None)
    if deal_id:
        deal = get_deal(db, business_id, deal_id)
        if payload.currency != deal.currency:
            raise HTTPException(422, "Payment currency must match deal currency")
    # Double-count guard: if this invoice belongs to a deal that was
    # already marked paid, the existing source='deal' payment is linked
    # to the invoice (reconciled) instead of collecting the money again.
    # Only the uncovered remainder becomes a new payment.
    reconciled_minor = 0
    reconciled_payment_ids: list[str] = []
    if inv and deal and inv.deal_id == deal.id and payload.status == "succeeded":
        rec = reconcile_deal_payments_to_invoice(
            db, deal, inv, payload.amount_minor, actor_id=user.id)
        reconciled_minor = rec["covered_minor"]
        reconciled_payment_ids = rec["payment_ids"]
        if reconciled_minor >= payload.amount_minor:
            sync_deal_payment_status(db, deal, user.id)
            linked = db.get(Payment, reconciled_payment_ids[0])
            if payload.external_id and not linked.external_id:
                # Keep external-id replay idempotent for reconciled pays.
                linked.external_id = payload.external_id
            db.commit()
            out = serialize_payment(db, linked)
            out["reconciled_minor"] = reconciled_minor
            out["requested_amount_minor"] = payload.amount_minor
            return out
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
    ensure_default_categories(db, business_id)
    category = (payload.category or "").strip() or None
    if category:
        category = ensure_category(db, business_id, category, "income").name
    pay = Payment(
        business_id=business_id, invoice_id=payload.invoice_id,
        subscription_id=payload.subscription_id or (inv.subscription_id if inv else None),
        deal_id=deal_id,
        contact_business_id=cb_id, company_id=company_id, owner_user_id=owner_id,
        amount_minor=payload.amount_minor - reconciled_minor,
        currency=payload.currency,
        method=payload.method, status=payload.status,
        paid_at=aware(payload.paid_at) or now(), external_id=payload.external_id,
        description=payload.description, source="manual",
        category=category,
        account=(payload.account or "").strip() or
                ("Stripe" if payload.method == "stripe" else None),
        counterparty=(payload.counterparty or "").strip() or None,
        recurring_interval=payload.recurring_interval)
    if not pay.category:
        pay.category = derived_payment_category(pay)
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
    if deal and payload.status == "succeeded":
        # Invoice/manual money moves the won deal's payment status too
        # (and starts its subscriptions once collected).
        sync_deal_payment_status(db, deal, user.id)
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
    out = serialize_payment(db, pay)
    if reconciled_minor:
        out["reconciled_minor"] = reconciled_minor
        out["requested_amount_minor"] = payload.amount_minor
    return out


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
        deal_id=getattr(original, "deal_id", None),
        contact_business_id=original.contact_business_id,
        company_id=original.company_id, owner_user_id=original.owner_user_id,
        amount_minor=amount, currency=original.currency, method=original.method,
        status="refunded", paid_at=now(), refund_of_payment_id=original.id,
        description=payload.reason or "Refund", source="manual",
        category=derived_payment_category(original), account=original.account,
        counterparty=original.counterparty,
        recurring_interval=original.recurring_interval or "none")
    db.add(refund)
    db.flush()
    if original.invoice_id:
        recompute_invoice(db, get_invoice(db, business_id, original.invoice_id))
    _refund_deal_id = getattr(original, "deal_id", None)
    if not _refund_deal_id and original.invoice_id:
        _inv = db.get(Invoice, original.invoice_id)
        _refund_deal_id = _inv.deal_id if _inv else None
    if _refund_deal_id:
        _deal = db.query(Deal).filter_by(id=_refund_deal_id,
                                         business_id=business_id).first()
        if _deal is not None:
            refund.deal_id = _deal.id
            sync_deal_payment_status(db, _deal, user.id)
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
    if payload.currency not in LEDGER_CURRENCIES:
        raise HTTPException(422, "Currency must be HUF, EUR or USD")
    if payload.status not in {"paid", "pending", "overdue"}:
        raise HTTPException(422, "Expense status must be paid, pending or overdue")
    if payload.project_id:
        from ..models import Project as _Project
        if not db.query(_Project).filter_by(id=payload.project_id,
                                            business_id=business_id).first():
            raise HTTPException(422, "project_id not found in this business")
    ensure_default_categories(db, business_id)
    category = ensure_category(db, business_id, payload.category, "expense").name
    expense_date = aware(payload.expense_date) or now()
    exp = Expense(business_id=business_id, category=category,
                  title=(payload.title or "").strip() or payload.vendor or category,
                  vendor=payload.vendor,
                  account=(payload.account or "").strip() or None,
                  status=payload.status, due_date=aware(payload.due_date),
                  paid_at=(aware(payload.paid_at) or expense_date)
                          if payload.status == "paid" else None,
                  method=payload.method,
                  amount_minor=payload.amount_minor,
                  currency=payload.currency,
                  expense_date=expense_date,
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
    if data.get("currency") and data["currency"] not in LEDGER_CURRENCIES:
        raise HTTPException(422, "Currency must be HUF, EUR or USD")
    if data.get("status") and data["status"] not in {"paid", "pending", "overdue"}:
        raise HTTPException(422, "Expense status must be paid, pending or overdue")
    if data.get("category"):
        ensure_default_categories(db, business_id)
        data["category"] = ensure_category(db, business_id, data["category"],
                                           "expense").name
    if data.get("project_id"):
        from ..models import Project as _Project
        if not db.query(_Project).filter_by(id=data["project_id"],
                                            business_id=business_id).first():
            raise HTTPException(422, "project_id not found in this business")
    for field, value in data.items():
        setattr(exp, field, aware(value) if field in
                {"expense_date", "due_date", "paid_at"} else value)
    if exp.status == "paid" and not exp.paid_at:
        exp.paid_at = aware(exp.expense_date)
    elif exp.status != "paid" and "status" in data:
        exp.paid_at = None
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



# ---------- ledger: categories, unified entries, import ----------
# NOTE: these routes must stay ABOVE the /api/v1/finance/{collection}
# catch-all at the bottom of this file.
class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str  # income|expense
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    sort_order: int | None = Field(default=None, ge=0, le=100000)


class CategoryPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    kind: str | None = None
    color: str | None = Field(default=None, pattern=r"^#[0-9A-Fa-f]{6}$")
    sort_order: int | None = Field(default=None, ge=0, le=100000)


class LedgerIn(BaseModel):
    entry_type: str  # income|expense
    date: datetime
    category: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    counterparty: str | None = Field(default=None, max_length=200)
    account: str | None = Field(default=None, max_length=200)
    amount_minor: int = Field(gt=0, le=10**12)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    status: str = "paid"  # paid|pending|overdue
    recurring_interval: str = "none"
    method: str | None = Field(default=None, max_length=30)
    due_date: datetime | None = None


class LedgerPatch(BaseModel):
    entry_type: str | None = None
    date: datetime | None = None
    category: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    counterparty: str | None = Field(default=None, max_length=200)
    account: str | None = Field(default=None, max_length=200)
    amount_minor: int | None = Field(default=None, gt=0, le=10**12)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    status: str | None = None
    recurring_interval: str | None = None
    method: str | None = Field(default=None, max_length=30)
    due_date: datetime | None = None


# Bulk (Finance Sheet) payloads are deliberately loose at the schema level:
# value validation happens in the endpoint so every bad row can be reported
# as {client_id, field, message} and nothing is applied (atomic save).
class LedgerBulkCreate(BaseModel):
    client_id: Any = None
    business_id: Any = None
    entry_type: Any = None
    date: Any = None
    category: Any = None
    description: Any = None
    counterparty: Any = None
    account: Any = None
    amount_minor: Any = None
    currency: Any = None
    status: Any = None
    recurring_interval: Any = None
    method: Any = None


class LedgerBulkUpdate(BaseModel):
    client_id: Any = None
    business_id: Any = None
    record_type: Any = None
    record_id: Any = None
    entry_type: Any = None
    date: Any = None
    category: Any = None
    description: Any = None
    counterparty: Any = None
    account: Any = None
    amount_minor: Any = None
    currency: Any = None
    status: Any = None
    recurring_interval: Any = None
    method: Any = None


class LedgerBulkDelete(BaseModel):
    client_id: Any = None
    business_id: Any = None
    record_type: Any = None
    record_id: Any = None


class LedgerBulkIn(BaseModel):
    creates: list[LedgerBulkCreate] = Field(default_factory=list)
    updates: list[LedgerBulkUpdate] = Field(default_factory=list)
    deletes: list[LedgerBulkDelete] = Field(default_factory=list)


def authorized_business_ids(db, user, permission: str) -> list[str]:
    memberships = (db.query(Membership).filter_by(user_id=user.id)
                   .join(Business, Business.id == Membership.business_id)
                   .filter(Business.deleted_at.is_(None)).all())
    return [m.business_id for m in memberships
            if has_permission(m.role, permission)]


def _validate_ledger_values(entry_type, currency, status, recurring, method):
    if entry_type not in {"income", "expense"}:
        raise HTTPException(422, "entry_type must be income or expense")
    if currency is not None and currency.upper() not in LEDGER_CURRENCIES:
        raise HTTPException(422, "Currency must be HUF, EUR or USD")
    if status is not None and status not in {"paid", "pending", "overdue"}:
        raise HTTPException(422, "Status must be paid, pending or overdue")
    if recurring is not None and recurring not in RECURRING_INTERVALS:
        raise HTTPException(422, "recurring_interval must be none, monthly or yearly")
    if method is not None and method not in PAYMENT_METHODS:
        raise HTTPException(422, "Invalid payment method")


def _create_ledger_entry(db, business_id, data: dict, *, source: str,
                         user_id=None):
    """Create a manual/imported ledger entry as Expense or Payment.
    Returns (record_type, row). Caller commits."""
    ensure_default_categories(db, business_id)
    entry_type = data["entry_type"]
    category_name = (data.get("category") or "").strip() or (
        "Other income" if entry_type == "income" else "Other")
    category = ensure_category(db, business_id, category_name, entry_type,
                               source="import" if source == "ledger_import"
                               else "ledger").name
    description = (data.get("description") or "").strip() or category
    counterparty = (data.get("counterparty") or "").strip() or None
    account = (data.get("account") or "").strip() or None
    date = aware(data["date"])
    status = data.get("status") or "paid"
    currency = (data.get("currency") or "HUF").upper()
    recurring = data.get("recurring_interval") or "none"
    if entry_type == "expense":
        row = Expense(
            business_id=business_id, category=category, title=description,
            vendor=counterparty, account=account, status=status,
            due_date=aware(data.get("due_date")),
            paid_at=date if status == "paid" else None,
            method=data.get("method"), amount_minor=data["amount_minor"],
            currency=currency, expense_date=date, recurring_interval=recurring,
            source=source, created_by_user_id=user_id)
        db.add(row)
        db.flush()
        return "expense", row
    row = Payment(
        business_id=business_id, amount_minor=data["amount_minor"],
        currency=currency, method=data.get("method") or "manual",
        status="succeeded" if status == "paid" else "pending",
        paid_at=date, description=description, source=source,
        category=category, account=account, counterparty=counterparty,
        recurring_interval=recurring)
    db.add(row)
    db.flush()
    return "payment", row


def _ledger_item_for(db, record_type: str, row) -> dict:
    business = db.get(Business, row.business_id)
    name = business.name if business else None
    return (payment_item(row, name) if record_type == "payment"
            else expense_item(row, name))


def _automatic_core_fields(pay: Payment, data: dict) -> list[str]:
    """Core fields an update tries to change on an automatic payment.
    Only category/account/description (annotations) may change; values
    identical to the stored ones are not changes. `data` is exclude_unset."""
    current_status = {"succeeded": "paid", "pending": "pending"}.get(
        pay.status, pay.status)
    checks = {
        "amount_minor": (data.get("amount_minor"), pay.amount_minor),
        "currency": ((data.get("currency") or "").upper() or None, pay.currency),
        "status": (data.get("status"), current_status),
        "counterparty": ((data.get("counterparty") or "").strip() or None,
                         (pay.counterparty or "").strip() or None),
        "recurring_interval": (data.get("recurring_interval"),
                               pay.recurring_interval or "none"),
        "method": (data.get("method"), pay.method),
    }
    changed = [field for field, (new, old) in checks.items()
               if field in data and new is not None and new != old]
    if "date" in data and data["date"] and \
            aware(data["date"]).date() != aware(pay.paid_at).date():
        changed.append("date")
    return changed


def _apply_ledger_update(db, business_id, record_type: str, row, data: dict):
    """Apply an already-validated ledger patch (exclude_unset dict) to an
    Expense/Payment row. Caller commits. Automatic payments reach here only
    with annotation fields (category/account/description) changed."""
    if record_type == "expense":
        exp = row
        if "category" in data and data["category"]:
            exp.category = ensure_category(
                db, business_id, data["category"], "expense").name
        if "description" in data:
            exp.title = (data["description"] or "").strip() or exp.category
        if "counterparty" in data:
            exp.vendor = (data["counterparty"] or "").strip() or None
        if "account" in data:
            exp.account = (data["account"] or "").strip() or None
        if "amount_minor" in data and data["amount_minor"] is not None:
            exp.amount_minor = data["amount_minor"]
        if "currency" in data and data["currency"]:
            exp.currency = data["currency"].upper()
        if "date" in data and data["date"]:
            exp.expense_date = aware(data["date"])
        if "due_date" in data:
            exp.due_date = aware(data["due_date"])
        if "recurring_interval" in data and data["recurring_interval"]:
            exp.recurring_interval = data["recurring_interval"]
        if "method" in data:
            exp.method = data["method"]
        if "status" in data and data["status"]:
            exp.status = data["status"]
            exp.paid_at = (aware(exp.expense_date)
                           if exp.status == "paid" else None)
        elif exp.status == "paid" and "date" in data and data["date"]:
            exp.paid_at = aware(exp.expense_date)
        return exp
    pay = row
    if is_manual_payment(pay):
        if "amount_minor" in data and data["amount_minor"] is not None:
            pay.amount_minor = data["amount_minor"]
        if "currency" in data and data["currency"]:
            pay.currency = data["currency"].upper()
        if "date" in data and data["date"]:
            pay.paid_at = aware(data["date"])
        if "counterparty" in data:
            pay.counterparty = (data["counterparty"] or "").strip() or None
        if "recurring_interval" in data and data["recurring_interval"]:
            pay.recurring_interval = data["recurring_interval"]
        if "method" in data and data["method"]:
            pay.method = data["method"]
        if "status" in data and data["status"]:
            pay.status = "succeeded" if data["status"] == "paid" else "pending"
    if "category" in data and data["category"]:
        pay.category = ensure_category(
            db, business_id, data["category"], "income").name
    if "account" in data:
        pay.account = (data["account"] or "").strip() or None
    if "description" in data:
        pay.description = (data["description"] or "").strip() or None
    return pay


def _ledger_range(date_from, date_to, month):
    """Parse ledger date filters; date_to is inclusive for date-only input,
    month=YYYY-MM selects that calendar month. Returns [from, to)."""
    start = end = None
    try:
        if month:
            parsed = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
            start, end = parsed, add_interval(parsed, "monthly")
        if date_from:
            start = aware(datetime.fromisoformat(date_from))
        if date_to:
            end = aware(datetime.fromisoformat(date_to))
            if len(date_to.strip()) == 10:  # date only -> include that day
                end = end + timedelta(days=1)
    except ValueError:
        raise HTTPException(422, "Invalid date filter (use YYYY-MM-DD or month=YYYY-MM)")
    if start and end and end <= start:
        raise HTTPException(422, "date_to must be after date_from")
    return start, end


def _ledger_response(db, business_ids, *, date_from, date_to, month, type,
                     category, account, status, currency, search, limit, offset):
    if type is not None and type not in {"income", "expense"}:
        raise HTTPException(422, "type must be income or expense")
    if status is not None and status not in {
            "paid", "pending", "overdue", "refunded", "failed"}:
        raise HTTPException(422, "Invalid status filter")
    if currency is not None and currency.upper() not in LEDGER_CURRENCIES:
        raise HTTPException(422, "Currency must be HUF, EUR or USD")
    for bid in business_ids:
        ensure_default_categories(db, bid)
    db.commit()
    start, end = _ledger_range(date_from, date_to, month)
    return ledger_query(
        db, business_ids, date_from=start, date_to=end, entry_type=type,
        category=category, account=account, status=status,
        currency=currency.upper() if currency else None, search=search,
        limit=max(1, min(limit, 1000)), offset=max(0, offset))


@router.get("/api/v1/businesses/{business_id}/finance/ledger")
def business_ledger(business_id: str, date_from: str | None = None,
                    date_to: str | None = None, month: str | None = None,
                    type: str | None = None, category: str | None = None,
                    account: str | None = None, status: str | None = None,
                    currency: str | None = None, search: str | None = None,
                    limit: int = 200, offset: int = 0,
                    m: Membership = Depends(require_permission("finance.view")),
                    db: Session = Depends(get_db)):
    return _ledger_response(db, [business_id], date_from=date_from,
                            date_to=date_to, month=month, type=type,
                            category=category, account=account, status=status,
                            currency=currency, search=search, limit=limit,
                            offset=offset)


@router.get("/api/v1/finance/ledger")
def all_ledger(business_id: str | None = None, date_from: str | None = None,
               date_to: str | None = None, month: str | None = None,
               type: str | None = None, category: str | None = None,
               account: str | None = None, status: str | None = None,
               currency: str | None = None, search: str | None = None,
               limit: int = 200, offset: int = 0,
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    authorized = authorized_business_ids(db, user, "finance.view")
    # Optional business filter intersects with authorized businesses; an
    # unauthorized id yields an empty ledger, never another business's rows.
    scope = [business_id] if business_id in authorized else (
        [] if business_id else authorized)
    return _ledger_response(db, scope, date_from=date_from, date_to=date_to,
                            month=month, type=type, category=category,
                            account=account, status=status, currency=currency,
                            search=search, limit=limit, offset=offset)


@router.post("/api/v1/businesses/{business_id}/finance/ledger", status_code=201)
def create_ledger_entry(business_id: str, payload: LedgerIn,
                        user: User = Depends(current_user),
                        m: Membership = Depends(require_permission("finance.edit")),
                        db: Session = Depends(get_db)):
    business = db.get(Business, business_id)
    currency = (payload.currency or
                (business.currency if business and
                 business.currency in LEDGER_CURRENCIES else "HUF"))
    _validate_ledger_values(payload.entry_type, currency, payload.status,
                            payload.recurring_interval, payload.method)
    data = payload.model_dump()
    data["currency"] = currency
    record_type, row = _create_ledger_entry(
        db, business_id, data, source="ledger_manual", user_id=user.id)
    audit(db, business_id=business_id, actor_id=user.id,
          action="finance.ledger_created", entity_type=record_type,
          entity_id=row.id, details={"entry_type": payload.entry_type,
                                     "amount_minor": payload.amount_minor,
                                     "currency": currency})
    db.commit()
    return _ledger_item_for(db, record_type, row)


@router.patch("/api/v1/businesses/{business_id}/finance/ledger/{record_type}/{record_id}")
def patch_ledger_entry(business_id: str, record_type: str, record_id: str,
                       payload: LedgerPatch,
                       user: User = Depends(current_user),
                       m: Membership = Depends(require_permission("finance.edit")),
                       db: Session = Depends(get_db)):
    if record_type not in {"payment", "expense"}:
        raise HTTPException(404, "Ledger entry not found")
    data = payload.model_dump(exclude_unset=True)
    expected_type = "income" if record_type == "payment" else "expense"
    if data.get("entry_type") and data["entry_type"] != expected_type:
        raise HTTPException(422, "entry_type cannot be changed")
    _validate_ledger_values(expected_type, data.get("currency"),
                            data.get("status"), data.get("recurring_interval"),
                            data.get("method"))
    ensure_default_categories(db, business_id)
    if record_type == "expense":
        row = get_expense(db, business_id, record_id)
    else:
        row = get_payment(db, business_id, record_id)
        if not is_manual_payment(row) and _automatic_core_fields(row, data):
            raise HTTPException(
                422, "Automatic payments can only be annotated "
                     "(category, account, description)")
    _apply_ledger_update(db, business_id, record_type, row, data)
    audit(db, business_id=business_id, actor_id=user.id,
          action="finance.ledger_updated", entity_type=record_type,
          entity_id=row.id)
    db.commit()
    return _ledger_item_for(db, record_type, row)


@router.delete("/api/v1/businesses/{business_id}/finance/ledger/{record_type}/{record_id}")
def delete_ledger_entry(business_id: str, record_type: str, record_id: str,
                        user: User = Depends(current_user),
                        m: Membership = Depends(require_permission("finance.edit")),
                        db: Session = Depends(get_db)):
    if record_type == "expense":
        row = get_expense(db, business_id, record_id)
    elif record_type == "payment":
        row = get_payment(db, business_id, record_id)
        if not is_manual_payment(row):
            raise HTTPException(
                422, "Automatic payments cannot be deleted from the ledger")
    else:
        raise HTTPException(404, "Ledger entry not found")
    row.deleted_at = now()
    audit(db, business_id=business_id, actor_id=user.id,
          action="finance.ledger_deleted", entity_type=record_type,
          entity_id=row.id)
    db.commit()
    return {"deleted": True, "id": f"{record_type}:{row.id}",
            "record_id": row.id, "record_type": record_type}


BULK_MAX_OPS = 2000


def _bulk_parse_date(value) -> datetime | None:
    if isinstance(value, datetime):
        return aware(value)
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        return aware(datetime.fromisoformat(text))
    except ValueError:
        return None


@router.post("/api/v1/finance/ledger/bulk")
def bulk_ledger(payload: LedgerBulkIn, user: User = Depends(current_user),
                db: Session = Depends(get_db)):
    """Finance Sheet save: creates + updates + deletes across businesses in
    ONE transaction. Everything is validated first (finance.edit per
    business, record belongs to that business, automatic payments
    annotation-only, entry_type immutable, amounts/currency/status/
    recurring/date); any error applies nothing and returns
    {detail: {message, errors: [{client_id, field, message}]}}."""
    total_ops = len(payload.creates) + len(payload.updates) + len(payload.deletes)
    if total_ops > BULK_MAX_OPS:
        # JSONResponse (not HTTPException): the global handler stringifies
        # dict details, and the sheet needs the structured error list.
        return JSONResponse({"detail": {
            "message": f"Bulk save is limited to {BULK_MAX_OPS} operations",
            "errors": [{"client_id": None, "field": "creates",
                        "message": f"Too many operations ({total_ops})"}]}},
            status_code=422)
    errors: list[dict] = []
    permission_denied = False
    authorized = set(authorized_business_ids(db, user, "finance.edit"))
    seen_clients: set = set()
    seen_targets: set = set()

    def err(client_id, field, message):
        errors.append({"client_id": client_id, "field": field,
                       "message": message})

    def check_client(op) -> None:
        cid = op.client_id
        if isinstance(cid, bool) or not isinstance(cid, (str, int)) \
                or (isinstance(cid, str) and not cid.strip()):
            err(cid if isinstance(cid, (str, int)) else None, "client_id",
                "client_id is required")
            return
        key = (type(cid).__name__, cid)
        if key in seen_clients:
            err(cid, "client_id", "client_id must be unique in a bulk save")
        seen_clients.add(key)

    def check_business(op) -> bool:
        nonlocal permission_denied
        if not isinstance(op.business_id, str) or not op.business_id:
            err(op.client_id, "business_id", "business_id is required")
            return False
        if op.business_id not in authorized:
            # Same answer for unknown and unauthorized businesses: no leak.
            permission_denied = True
            err(op.client_id, "business_id",
                "No finance.edit permission for this business")
            return False
        return True

    def validate_values(op, data: dict, *, require_core: bool,
                        expected_type: str | None = None) -> dict:
        data = dict(data)
        for field, max_len in (("category", 120), ("description", 500),
                               ("counterparty", 200), ("account", 200),
                               ("method", 30)):
            value = data.get(field)
            if value is not None and not isinstance(value, str):
                err(op.client_id, field, f"{field} must be text")
            elif value is not None and len(value) > max_len:
                err(op.client_id, field, f"{field} is too long")
        entry_type = data.get("entry_type")
        if require_core and entry_type not in ("income", "expense"):
            err(op.client_id, "entry_type",
                "entry_type must be income or expense")
        elif expected_type and entry_type and entry_type != expected_type:
            err(op.client_id, "entry_type", "entry_type cannot be changed")
        if "date" in data or require_core:
            if data.get("date") is None:
                if require_core:
                    err(op.client_id, "date", "date is required")
            else:
                parsed = _bulk_parse_date(data["date"])
                if parsed is None:
                    err(op.client_id, "date", "date must be an ISO date/datetime")
                else:
                    data["date"] = parsed
        if "amount_minor" in data or require_core:
            amount = data.get("amount_minor")
            if amount is None:
                if require_core:
                    err(op.client_id, "amount_minor", "amount_minor is required")
            elif isinstance(amount, bool) or not isinstance(amount, int):
                err(op.client_id, "amount_minor",
                    "amount_minor must be a positive integer (minor units)")
            elif amount <= 0 or amount > 10**12:
                err(op.client_id, "amount_minor",
                    "amount_minor must be greater than 0")
        currency = data.get("currency")
        if currency and not isinstance(currency, str):
            err(op.client_id, "currency", "Currency must be HUF, EUR or USD")
        elif currency:
            if currency.upper() not in LEDGER_CURRENCIES:
                err(op.client_id, "currency", "Currency must be HUF, EUR or USD")
            else:
                data["currency"] = currency.upper()
        status = data.get("status")
        if status and status not in ("paid", "pending", "overdue"):
            err(op.client_id, "status",
                "Status must be paid, pending or overdue")
        recurring = data.get("recurring_interval")
        if recurring and recurring not in tuple(RECURRING_INTERVALS):
            err(op.client_id, "recurring_interval",
                "recurring_interval must be none, monthly or yearly")
        method = data.get("method")
        if method and method not in tuple(PAYMENT_METHODS):
            err(op.client_id, "method", "Invalid payment method")
        return data

    def load_record(op, allowed: bool):
        """Validate record_type/record_id + duplicate target; return the row
        (scoped to the op's business) or None. Never loads rows from a
        business the user cannot finance.edit."""
        if op.record_type not in ("payment", "expense"):
            err(op.client_id, "record_type",
                "record_type must be payment or expense")
            return None
        if not isinstance(op.record_id, str) or not op.record_id:
            err(op.client_id, "record_id", "record_id is required")
            return None
        target = (op.record_type, op.record_id)
        if target in seen_targets:
            err(op.client_id, "record_id",
                "Record appears more than once in this bulk save")
        seen_targets.add(target)
        if not allowed:
            return None
        model = Payment if op.record_type == "payment" else Expense
        row = (db.query(model)
               .filter_by(id=op.record_id, business_id=op.business_id)
               .filter(model.deleted_at.is_(None)).first())
        if row is None:
            err(op.client_id, "record_id", "Ledger entry not found")
        return row

    creates, updates, deletes = [], [], []
    for op in payload.creates:
        check_client(op)
        allowed = check_business(op)
        data = validate_values(op, op.model_dump(), require_core=True)
        if allowed and not data.get("currency"):
            business = db.get(Business, op.business_id)
            data["currency"] = (business.currency if business and
                                business.currency in LEDGER_CURRENCIES
                                else "HUF")
        data["status"] = data.get("status") or "paid"
        data["recurring_interval"] = data.get("recurring_interval") or "none"
        creates.append((op, data))
    for op in payload.updates:
        check_client(op)
        allowed = check_business(op)
        row = load_record(op, allowed)
        expected = ("income" if op.record_type == "payment" else "expense") \
            if op.record_type in ("payment", "expense") else None
        raw = op.model_dump(exclude_unset=True)
        for key in ("client_id", "business_id", "record_type", "record_id"):
            raw.pop(key, None)
        errors_before = len(errors)
        data = validate_values(op, raw, require_core=False,
                               expected_type=expected)
        if row is not None and op.record_type == "payment" \
                and not is_manual_payment(row) \
                and len(errors) == errors_before:
            for field in _automatic_core_fields(row, data):
                err(op.client_id, field,
                    "Automatic payments can only be annotated "
                    "(category, account, description)")
        updates.append((op, row, data))
    for op in payload.deletes:
        check_client(op)
        allowed = check_business(op)
        row = load_record(op, allowed)
        if row is not None and op.record_type == "payment" \
                and not is_manual_payment(row):
            err(op.client_id, "record_id",
                "Automatic payments cannot be deleted from the ledger")
        deletes.append((op, row))

    if errors:
        return JSONResponse({"detail": {
            "message": "Bulk save failed validation; no changes were applied",
            "errors": errors}},
            status_code=403 if permission_denied else 422)

    counts_by_business: dict[str, dict] = {}

    def bump(business_id: str, kind: str) -> None:
        counts_by_business.setdefault(
            business_id, {"created": 0, "updated": 0, "deleted": 0})[kind] += 1

    created, updated, deleted = [], [], []
    try:
        touched = list(dict.fromkeys(
            [op.business_id for op, _ in creates]
            + [op.business_id for op, _, _ in updates]
            + [op.business_id for op, _ in deletes]))
        for business_id in touched:
            ensure_default_categories(db, business_id)
        for op, data in creates:
            record_type, row = _create_ledger_entry(
                db, op.business_id, data, source="ledger_manual",
                user_id=user.id)
            bump(op.business_id, "created")
            created.append({"client_id": op.client_id,
                            "item": _ledger_item_for(db, record_type, row)})
        for op, row, data in updates:
            _apply_ledger_update(db, op.business_id, op.record_type, row, data)
            db.flush()
            bump(op.business_id, "updated")
            updated.append({"client_id": op.client_id,
                            "item": _ledger_item_for(db, op.record_type, row)})
        for op, row in deletes:
            row.deleted_at = now()
            bump(op.business_id, "deleted")
            deleted.append({"client_id": op.client_id,
                            "record_type": op.record_type,
                            "record_id": op.record_id})
        for business_id, counts in counts_by_business.items():
            audit(db, business_id=business_id, actor_id=user.id,
                  action="finance.ledger_bulk_saved", entity_type="business",
                  entity_id=business_id, details=counts)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"created": created, "updated": updated, "deleted": deleted,
            "counts": {"created": len(created), "updated": len(updated),
                       "deleted": len(deleted)}}


# ---------- finance categories ----------
def _category_list(db, business_ids, kind=None):
    for bid in business_ids:
        ensure_default_categories(db, bid)
    db.commit()
    q = (db.query(FinanceCategory)
         .filter(FinanceCategory.business_id.in_(business_ids))
         .filter(FinanceCategory.deleted_at.is_(None))) if business_ids else None
    rows = q.all() if q is not None else []
    if kind:
        rows = [r for r in rows if r.kind == kind]
    rows.sort(key=lambda c: (c.business_id, c.kind, c.sort_order, c.name.lower()))
    return [serialize_category(db, c) for c in rows]


@router.get("/api/v1/businesses/{business_id}/finance/categories")
def business_categories(business_id: str, kind: str | None = None,
                        m: Membership = Depends(require_permission("finance.view")),
                        db: Session = Depends(get_db)):
    if kind is not None and kind not in {"income", "expense"}:
        raise HTTPException(422, "kind must be income or expense")
    return _category_list(db, [business_id], kind)


@router.get("/api/v1/finance/categories")
def all_categories(business_id: str | None = None, kind: str | None = None,
                   user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    if kind is not None and kind not in {"income", "expense"}:
        raise HTTPException(422, "kind must be income or expense")
    authorized = authorized_business_ids(db, user, "finance.view")
    scope = [business_id] if business_id in authorized else (
        [] if business_id else authorized)
    return _category_list(db, scope, kind)


@router.post("/api/v1/businesses/{business_id}/finance/categories", status_code=201)
def create_category(business_id: str, payload: CategoryIn,
                    user: User = Depends(current_user),
                    m: Membership = Depends(require_permission("finance.edit")),
                    db: Session = Depends(get_db)):
    if payload.kind not in {"income", "expense"}:
        raise HTTPException(422, "kind must be income or expense")
    ensure_default_categories(db, business_id)
    existing = (db.query(FinanceCategory)
                .filter_by(business_id=business_id, kind=payload.kind,
                           name_normalized=normalize_name(payload.name)).first())
    if existing and existing.deleted_at is None:
        raise HTTPException(409, "Category already exists for this business")
    cat = ensure_category(db, business_id, payload.name.strip(), payload.kind,
                          source="manual")
    if payload.color:
        cat.color = payload.color
    if payload.sort_order is not None:
        cat.sort_order = payload.sort_order
    audit(db, business_id=business_id, actor_id=user.id,
          action="finance.category_created", entity_type="finance_category",
          entity_id=cat.id, details={"name": cat.name, "kind": cat.kind})
    db.commit()
    return serialize_category(db, cat)


def _get_category(db, business_id, category_id) -> FinanceCategory:
    cat = (db.query(FinanceCategory)
           .filter_by(id=category_id, business_id=business_id)
           .filter(FinanceCategory.deleted_at.is_(None)).first())
    if not cat:
        raise HTTPException(404, "Category not found")
    return cat


@router.patch("/api/v1/businesses/{business_id}/finance/categories/{category_id}")
def patch_category(business_id: str, category_id: str, payload: CategoryPatch,
                   user: User = Depends(current_user),
                   m: Membership = Depends(require_permission("finance.edit")),
                   db: Session = Depends(get_db)):
    cat = _get_category(db, business_id, category_id)
    data = payload.model_dump(exclude_unset=True)
    if data.get("kind") and data["kind"] != cat.kind:
        raise HTTPException(422, "Category kind cannot be changed")
    if data.get("name"):
        clash = (db.query(FinanceCategory)
                 .filter_by(business_id=business_id, kind=cat.kind,
                            name_normalized=normalize_name(data["name"]))
                 .filter(FinanceCategory.id != cat.id)
                 .filter(FinanceCategory.deleted_at.is_(None)).first())
        if clash:
            raise HTTPException(409, "Category already exists for this business")
        # Entries keep their text category; renaming does not rewrite history.
        cat.name = data["name"].strip()
        cat.name_normalized = normalize_name(data["name"])
    if "color" in data:
        cat.color = data["color"]
    if data.get("sort_order") is not None:
        cat.sort_order = data["sort_order"]
    audit(db, business_id=business_id, actor_id=user.id,
          action="finance.category_updated", entity_type="finance_category",
          entity_id=cat.id)
    db.commit()
    return serialize_category(db, cat)


@router.delete("/api/v1/businesses/{business_id}/finance/categories/{category_id}")
def delete_category(business_id: str, category_id: str,
                    user: User = Depends(current_user),
                    m: Membership = Depends(require_permission("finance.edit")),
                    db: Session = Depends(get_db)):
    cat = _get_category(db, business_id, category_id)
    cat.deleted_at = now()
    cat.is_default = False  # explicit delete: lazy seeding must not revive it
    audit(db, business_id=business_id, actor_id=user.id,
          action="finance.category_deleted", entity_type="finance_category",
          entity_id=cat.id)
    db.commit()
    return {"deleted": True, "id": cat.id}


# ---------- ledger import (CSV/XLSX) ----------
def _json_form(raw: str | None, field: str) -> dict:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise HTTPException(422, f"{field} must be a JSON object")
    if not isinstance(parsed, dict):
        raise HTTPException(422, f"{field} must be a JSON object")
    return parsed


async def _read_upload(file: UploadFile) -> bytes:
    content = await file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise HTTPException(422, "File is larger than 5 MB")
    return content


def _duplicate_key(business_id, entry_type, date_value, amount_minor,
                   description, account, category, currency):
    day = aware(date_value).date().isoformat() if isinstance(
        date_value, datetime) else str(date_value)[:10]
    return (business_id, entry_type, day, abs(amount_minor),
            normalize_name(description or ""), normalize_name(account or ""),
            normalize_name(category or ""), currency)


def _prepare_import(db, user, content: bytes, filename: str, mapping: dict,
                    options: dict, fixed_business_id: str | None) -> dict:
    """Parse + resolve businesses + flag duplicates. Raises HTTPException for
    whole-file problems; per-row problems land in row['errors']."""
    default_currency = str(options.get("default_currency") or "HUF").upper()
    try:
        parsed = parse_import_file(content, filename, mapping or None,
                                   default_currency)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    edit_ids = authorized_business_ids(db, user, "finance.edit")
    if fixed_business_id:
        if fixed_business_id not in edit_ids:
            raise HTTPException(403, "Missing permission: finance.edit")
        edit_ids = [fixed_business_id]
    elif not edit_ids:
        raise HTTPException(403, "Missing permission: finance.edit")
    businesses = {b.id: b for b in db.query(Business)
                  .filter(Business.id.in_(edit_ids)).all()}
    by_key = {}
    for business in businesses.values():
        by_key[normalize_name(business.name)] = business
        by_key[normalize_name(business.slug)] = business
        by_key[business.id] = business
    default_business_id = options.get("default_business_id") or fixed_business_id
    if default_business_id and default_business_id not in businesses:
        raise HTTPException(422, "default_business_id is not a business you "
                                 "can edit finance for")
    if not fixed_business_id and "business" not in parsed["mapping"] \
            and not default_business_id:
        raise HTTPException(
            422, "All-business import needs a Business column or "
                 "default_business_id")
    for row in parsed["rows"]:
        business = None
        if row["business"]:
            business = by_key.get(normalize_name(row["business"])) or \
                by_key.get(row["business"])
            if business is None:
                row["errors"].append(
                    f"Business not found or not editable: {row['business']}")
            elif fixed_business_id and business.id != fixed_business_id:
                row["errors"].append(
                    "Business column does not match this business")
                business = None
        elif default_business_id:
            business = businesses[default_business_id]
        else:
            row["errors"].append("No business for this row")
        row["business_id"] = business.id if business else None
        row["business_name"] = business.name if business else None
        row["valid"] = not row["errors"]
    # Duplicates: existing entries + earlier rows in the same file.
    involved = sorted({r["business_id"] for r in parsed["rows"]
                       if r["business_id"]})
    seen = set()
    if involved:
        for pay in (db.query(Payment)
                    .filter(Payment.business_id.in_(involved))
                    .filter(Payment.deleted_at.is_(None)).all()):
            seen.add(_duplicate_key(
                pay.business_id, "income", pay.paid_at, pay.amount_minor,
                pay.description, pay.account, derived_payment_category(pay),
                pay.currency))
        for exp in (db.query(Expense)
                    .filter(Expense.business_id.in_(involved))
                    .filter(Expense.deleted_at.is_(None)).all()):
            seen.add(_duplicate_key(
                exp.business_id, "expense", exp.expense_date, exp.amount_minor,
                exp.title or exp.vendor or exp.category, exp.account,
                exp.category, exp.currency))
    duplicates = 0
    for row in parsed["rows"]:
        if not row["valid"]:
            continue
        key = _duplicate_key(row["business_id"], row["entry_type"], row["date"],
                             row["amount_minor"], row["description"],
                             row["account"], row["category"], row["currency"])
        if key in seen:
            row["duplicate"] = True
            duplicates += 1
        else:
            seen.add(key)
    valid = sum(1 for r in parsed["rows"] if r["valid"])
    parsed["summary"] = {"total": len(parsed["rows"]), "valid": valid,
                         "invalid": len(parsed["rows"]) - valid,
                         "duplicates": duplicates}
    return parsed


@router.post("/api/v1/businesses/{business_id}/finance/ledger/import/preview")
async def business_import_preview(business_id: str, file: UploadFile = File(...),
                                  mapping: str | None = Form(default=None),
                                  options: str | None = Form(default=None),
                                  default_currency: str | None = Form(default=None),
                                  user: User = Depends(current_user),
                                  m: Membership = Depends(
                                      require_permission("finance.edit")),
                                  db: Session = Depends(get_db)):
    opts = _json_form(options, "options")
    if default_currency:
        opts.setdefault("default_currency", default_currency)
    content = await _read_upload(file)
    return _prepare_import(db, user, content, file.filename or "",
                           _json_form(mapping, "mapping"), opts, business_id)


@router.post("/api/v1/finance/ledger/import/preview")
async def all_import_preview(file: UploadFile = File(...),
                             mapping: str | None = Form(default=None),
                             options: str | None = Form(default=None),
                             default_currency: str | None = Form(default=None),
                             default_business_id: str | None = Form(default=None),
                             user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    opts = _json_form(options, "options")
    if default_currency:
        opts.setdefault("default_currency", default_currency)
    if default_business_id:
        opts.setdefault("default_business_id", default_business_id)
    content = await _read_upload(file)
    return _prepare_import(db, user, content, file.filename or "",
                           _json_form(mapping, "mapping"), opts, None)


def _run_import(db, user, parsed: dict, options: dict) -> dict:
    skip_duplicates = options.get("skip_duplicates", True)
    created = skipped = errors = 0
    results = []
    touched: set[str] = set()
    for row in parsed["rows"]:
        if not row["valid"]:
            errors += 1
            results.append({"row_number": row["row_number"], "outcome": "error",
                            "errors": row["errors"]})
            continue
        if row["duplicate"] and skip_duplicates:
            skipped += 1
            results.append({"row_number": row["row_number"],
                            "outcome": "skipped_duplicate", "errors": []})
            continue
        try:
            with db.begin_nested():
                record_type, entry = _create_ledger_entry(db, row["business_id"], {
                    "entry_type": row["entry_type"],
                    "date": datetime.fromisoformat(row["date"]),
                    "category": row["category"],
                    "description": row["description"],
                    "counterparty": row["counterparty"],
                    "account": row["account"],
                    "amount_minor": row["amount_minor"],
                    "currency": row["currency"], "status": row["status"],
                    "recurring_interval": row["recurring_interval"],
                }, source="ledger_import", user_id=user.id)
        except Exception as exc:  # per-row failure must not sink the file
            errors += 1
            results.append({"row_number": row["row_number"], "outcome": "error",
                            "errors": [str(exc)[:300]]})
            continue
        created += 1
        touched.add(row["business_id"])
        results.append({"row_number": row["row_number"], "outcome": "created",
                        "record_type": record_type, "record_id": entry.id,
                        "business_id": row["business_id"], "errors": []})
    for bid in touched:
        audit(db, business_id=bid, actor_id=user.id,
              action="finance.ledger_imported", entity_type="business",
              entity_id=bid, details={"created": created, "skipped": skipped,
                                      "errors": errors})
    db.commit()
    summary = {"created": created, "skipped": skipped, "errors": errors,
               "duplicates": parsed["summary"]["duplicates"],
               "total": parsed["summary"]["total"],
               "valid": parsed["summary"]["valid"],
               "invalid": parsed["summary"]["invalid"]}
    return {**summary, "summary": summary, "rows": results,
            "note": parsed["note"]}


@router.post("/api/v1/businesses/{business_id}/finance/ledger/import")
async def business_import(business_id: str, file: UploadFile = File(...),
                          mapping: str | None = Form(default=None),
                          options: str | None = Form(default=None),
                          default_currency: str | None = Form(default=None),
                          user: User = Depends(current_user),
                          m: Membership = Depends(
                              require_permission("finance.edit")),
                          db: Session = Depends(get_db)):
    opts = _json_form(options, "options")
    if default_currency:
        opts.setdefault("default_currency", default_currency)
    content = await _read_upload(file)
    parsed = _prepare_import(db, user, content, file.filename or "",
                             _json_form(mapping, "mapping"), opts, business_id)
    return _run_import(db, user, parsed, opts)


@router.post("/api/v1/finance/ledger/import")
async def all_import(file: UploadFile = File(...),
                     mapping: str | None = Form(default=None),
                     options: str | None = Form(default=None),
                     default_currency: str | None = Form(default=None),
                     default_business_id: str | None = Form(default=None),
                     user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    opts = _json_form(options, "options")
    if default_currency:
        opts.setdefault("default_currency", default_currency)
    if default_business_id:
        opts.setdefault("default_business_id", default_business_id)
    content = await _read_upload(file)
    parsed = _prepare_import(db, user, content, file.filename or "",
                             _json_form(mapping, "mapping"), opts, None)
    return _run_import(db, user, parsed, opts)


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
