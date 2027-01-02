"""Won-deal payment status service (Unpaid / Partially paid / Paid).

A won deal carries payment_status ('unpaid' default | 'partial' | 'paid'),
payment_method and paid_at. Marking it paid/partial creates a REAL succeeded
Payment (source='deal', deal_id set) so collected revenue, profit, the
ledger and contact finance all move through the existing payment math
(collected = succeeded - refunded; 'void' rows count for nothing).
Recurring line items additionally get an active Subscription
(source='won_deal') so MRR starts; the first recurring period is part of
the amount due and therefore of the first collected payment.

Double-count safety: money already collected through an invoice for the
same deal counts toward the deal's paid amount. Marking the deal paid then
only tops up the difference (never a second full payment), and paying an
invoice for an already-paid deal reconciles by linking the existing deal
payment to the invoice instead of creating new collected money (see
routers/finance.create_payment).

Editing/reversing adjusts by voiding the prior source='deal' payment(s)
and creating one replacement; invoice/manual payments are never touched.
If invoice money alone already covers more than the requested target, the
effective status is derived from the real paid amount rather than
pretending the invoice payment did not happen.

Caller commits. Every effective change writes audit + contact timeline.
"""
import calendar
import json
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import or_
from sqlalchemy.orm import Session

from .audit import audit
from .finance_ledger import ensure_default_categories
from .models import (Deal, DealLineItem, Invoice, Payment, Product,
                     Subscription, SubscriptionEvent, TimelineEvent)

PAYMENT_STATUSES = {"unpaid", "partial", "paid"}
_STATUS_ALIASES = {
    "unpaid": "unpaid",
    "partial": "partial",
    "partially_paid": "partial",
    "partially-paid": "partial",
    "paid": "paid",
}
# User-facing method names -> Payment.method values. Both forms accepted.
METHOD_ALIASES = {
    "bank": "bank_transfer",
    "bank_transfer": "bank_transfer",
    "cash": "cash",
    "card": "card",
    "other": "manual",
    "manual": "manual",
    "stripe": "stripe",
}
RECURRING_INTERVALS = {"monthly", "yearly"}
# Invoice statuses that already count toward outstanding in finance
# summary / dashboard; a won deal with such an invoice is excluded from
# deal outstanding so the same money is never counted twice.
OPEN_INVOICE_STATUSES = {"sent", "partially_paid", "overdue"}


class DealPaymentError(ValueError):
    """422-style validation error for deal payment changes."""

    status_code = 422


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def add_interval(dt: datetime, interval: str) -> datetime:
    """Add one month/year, clamping the day (Jan 31 -> Feb 28). Mirrors
    routers.finance.add_interval (kept local to avoid an import cycle)."""
    dt = aware(dt)
    months = 12 if interval == "yearly" else 1
    month = dt.month - 1 + months
    year = dt.year + month // 12
    month = month % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def normalize_status(status: str | None) -> str:
    normalized = _STATUS_ALIASES.get((status or "").strip().lower())
    if normalized is None:
        raise DealPaymentError(
            "payment_status must be unpaid, partial or paid")
    return normalized


def normalize_method(method: str | None) -> str | None:
    if method is None or (isinstance(method, str) and not method.strip()):
        return None
    normalized = METHOD_ALIASES.get(str(method).strip().lower())
    if normalized is None:
        raise DealPaymentError(
            "payment_method must be bank, cash, card or other")
    return normalized


def _net(item) -> int:
    gross = item.quantity * item.unit_price_minor
    return (gross * (100 - item.discount_percent) + 50) // 100


def due_minor(deal: Deal, items=None) -> int:
    """Amount due on winning: one-time lines + setup fees + the FIRST
    period of each recurring line (monthly net, yearly net), discounts
    applied exactly like routers.deals.line_totals."""
    if items is None:
        items = deal.line_items
    total = 0
    for item in items:
        total += item.quantity * item.setup_fee_minor
        # monthly/yearly: first period; one_time/hourly/usage: the line.
        total += _net(item)
    return total


def _deal_payments_query(db: Session, deal: Deal):
    """Payments counting toward this deal: deal-linked rows PLUS rows on
    invoices for this deal. One query with OR, so a payment that is both
    (reconciled) is still a single row — no double count."""
    invoice_ids = (db.query(Invoice.id)
                   .filter(Invoice.business_id == deal.business_id,
                           Invoice.deal_id == deal.id,
                           Invoice.deleted_at.is_(None)))
    return (db.query(Payment)
            .filter(Payment.business_id == deal.business_id,
                    Payment.deleted_at.is_(None),
                    Payment.currency == deal.currency,
                    Payment.status.in_(("succeeded", "refunded")),
                    or_(Payment.deal_id == deal.id,
                        Payment.invoice_id.in_(invoice_ids))))


def _signed(pay: Payment) -> int:
    return pay.amount_minor if pay.status == "succeeded" else -pay.amount_minor


def paid_minor(db: Session, deal: Deal) -> int:
    """Collected toward this deal: succeeded - refunded over deal-linked
    and deal-invoice payments (void/deleted excluded)."""
    return sum(_signed(p) for p in _deal_payments_query(db, deal).all())


def paid_minor_map(db: Session, deals) -> dict[str, int]:
    """Batch paid_minor for a page/board of deals (constant queries)."""
    deals = list(deals)
    result = {d.id: 0 for d in deals}
    if not deals:
        return result
    currency = {d.id: d.currency for d in deals}
    ids = list(result)
    seen: set[str] = set()
    rows = (db.query(Payment.id, Payment.deal_id, Payment.amount_minor,
                     Payment.currency, Payment.status)
            .filter(Payment.deal_id.in_(ids),
                    Payment.deleted_at.is_(None),
                    Payment.status.in_(("succeeded", "refunded"))).all())
    for row in rows:
        if row.currency != currency.get(row.deal_id):
            continue
        seen.add(row.id)
        result[row.deal_id] += (row.amount_minor if row.status == "succeeded"
                                 else -row.amount_minor)
    invoice_rows = (db.query(Payment.id, Invoice.deal_id, Payment.amount_minor,
                             Payment.currency, Payment.status)
                    .join(Invoice, Invoice.id == Payment.invoice_id)
                    .filter(Invoice.deal_id.in_(ids),
                            Invoice.deleted_at.is_(None),
                            Payment.deleted_at.is_(None),
                            Payment.status.in_(("succeeded", "refunded"))).all())
    for row in invoice_rows:
        if row.id in seen or row.currency != currency.get(row.deal_id):
            continue
        seen.add(row.id)
        result[row.deal_id] += (row.amount_minor if row.status == "succeeded"
                                 else -row.amount_minor)
    return result


def _active_deal_payments(db: Session, deal: Deal) -> list[Payment]:
    """The adjustable bucket: succeeded payments this feature created."""
    return (db.query(Payment)
            .filter(Payment.business_id == deal.business_id,
                    Payment.deal_id == deal.id,
                    Payment.source == "deal",
                    Payment.status == "succeeded",
                    Payment.deleted_at.is_(None))
            .order_by(Payment.paid_at, Payment.id).all())


def _other_paid_minor(db: Session, deal: Deal) -> int:
    """Paid toward the deal by payments we must not void/rewrite:
    invoice/manual payments (incl. refunds), excluding source='deal'."""
    return sum(_signed(p) for p in _deal_payments_query(db, deal).all()
               if p.source != "deal")


def _timeline(db: Session, deal: Deal, actor_id, title: str, details: dict):
    if deal.contact_business_id:
        db.add(TimelineEvent(
            business_id=deal.business_id,
            contact_business_id=deal.contact_business_id,
            company_id=deal.company_id, actor_user_id=actor_id,
            event_type="deal_payment_status", title=title,
            details=json.dumps(details)))


def recompute_invoice(db: Session, inv: Invoice):
    """Refresh an invoice's cached amount_paid/status from its payments.
    Mirrors routers.finance.recompute_invoice (local copy avoids a cycle:
    finance imports this module)."""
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
        paid_dates = [aware(p.paid_at) for p in payments
                      if p.status == "succeeded"]
        inv.paid_at = max(paid_dates) if paid_dates else now()
    elif inv.amount_paid_minor > 0:
        inv.status = "partially_paid"
        inv.paid_at = None
    elif inv.status in {"paid", "partially_paid", "refunded"}:
        inv.status = "sent" if inv.sent_at else "draft"
        inv.paid_at = None
    overdue = bool(inv.due_date and aware(inv.due_date) < now()
                   and inv.status in {"sent", "partially_paid", "overdue"}
                   and inv.total_minor - inv.amount_paid_minor > 0)
    if inv.status == "sent" and overdue:
        inv.status = "overdue"
    elif inv.status == "overdue" and not overdue:
        inv.status = "sent"


def _void_deal_payments(db: Session, deal: Deal) -> tuple[list[str], list[str]]:
    """Void active source='deal' payments; returns (voided ids,
    invoice ids they were linked to). Linked invoices are recomputed so
    their cached paid amount never keeps counting voided money."""
    voided, invoice_ids = [], []
    for pay in _active_deal_payments(db, deal):
        pay.status = "void"
        voided.append(pay.id)
        if pay.invoice_id and pay.invoice_id not in invoice_ids:
            invoice_ids.append(pay.invoice_id)
    if voided:
        db.flush()
        for invoice_id in invoice_ids:
            inv = db.get(Invoice, invoice_id)
            if inv is not None and inv.business_id == deal.business_id:
                recompute_invoice(db, inv)
    return voided, invoice_ids


def _sub_event(db: Session, sub: Subscription, event_type: str, actor_id,
               details=None):
    db.add(SubscriptionEvent(
        business_id=sub.business_id, subscription_id=sub.id,
        event_type=event_type, actor_user_id=actor_id,
        details=json.dumps(details) if details is not None else None))


def _ensure_subscriptions(db: Session, deal: Deal, actor_id,
                          paid_at: datetime) -> list[str]:
    """One active won_deal subscription per recurring line item. Existing
    matching subscriptions (incl. from create-finance) are reused as-is;
    a cancelled match is reactivated with a fresh period starting at
    paid_at. Returns subscription ids."""
    items = [i for i in sorted(deal.line_items, key=lambda x: x.sort_order)
             if i.interval in RECURRING_INTERVALS]
    if not items:
        return []
    existing = (db.query(Subscription)
                .filter(Subscription.business_id == deal.business_id,
                        Subscription.deal_id == deal.id,
                        Subscription.source == "won_deal",
                        Subscription.deleted_at.is_(None))
                .order_by(Subscription.created_at, Subscription.id).all())
    used: set[str] = set()
    ids: list[str] = []
    for item in items:
        match = None
        for sub in existing:
            if sub.id in used:
                continue
            if (sub.product_id == item.product_id
                    and sub.interval == item.interval
                    and sub.name == item.name
                    and sub.unit_price_minor == item.unit_price_minor
                    and sub.quantity == item.quantity
                    and sub.discount_percent == item.discount_percent):
                # Prefer a live match over a cancelled one.
                if match is None or (match.status == "cancelled"
                                     and sub.status != "cancelled"):
                    match = sub
        if match is not None:
            used.add(match.id)
            ids.append(match.id)
            if match.status == "cancelled":
                match.status = "active"
                match.cancelled_at = None
                match.cancel_reason = None
                match.cancel_at_period_end = False
                match.start_at = paid_at
                match.trial_end_at = None
                match.current_period_start = paid_at
                match.current_period_end = add_interval(paid_at, match.interval)
                match.next_billing_at = match.current_period_end
                _sub_event(db, match, "resumed", actor_id,
                           {"reason": "won deal marked paid again"})
            continue
        product = db.get(Product, item.product_id) if item.product_id else None
        sub = Subscription(
            business_id=deal.business_id,
            contact_business_id=deal.contact_business_id,
            company_id=deal.company_id, product_id=item.product_id,
            deal_id=deal.id, owner_user_id=deal.owner_user_id,
            name=item.name, status="active", interval=item.interval,
            unit_price_minor=item.unit_price_minor, quantity=item.quantity,
            discount_percent=item.discount_percent, currency=deal.currency,
            vat_rate_bps=product.vat_rate_bps if product else 0,
            start_at=paid_at, trial_end_at=None,
            current_period_start=paid_at,
            current_period_end=add_interval(paid_at, item.interval),
            next_billing_at=add_interval(paid_at, item.interval),
            source="won_deal")
        db.add(sub)
        db.flush()
        _sub_event(db, sub, "created", actor_id,
                   {"name": sub.name, "interval": sub.interval,
                    "unit_price_minor": sub.unit_price_minor,
                    "reason": "won deal marked paid"})
        existing.append(sub)
        used.add(sub.id)
        ids.append(sub.id)
    deal.subscription_status = "active"
    return ids


def _cancel_subscriptions(db: Session, deal: Deal, actor_id,
                          reason: str) -> list[str]:
    cancelled = []
    subs = (db.query(Subscription)
            .filter(Subscription.business_id == deal.business_id,
                    Subscription.deal_id == deal.id,
                    Subscription.source == "won_deal",
                    Subscription.deleted_at.is_(None),
                    Subscription.status != "cancelled").all())
    for sub in subs:
        sub.status = "cancelled"
        sub.cancelled_at = now()
        sub.cancel_reason = reason
        sub.cancel_at_period_end = False
        sub.next_billing_at = None
        _sub_event(db, sub, "cancelled", actor_id, {"reason": reason})
        cancelled.append(sub.id)
    if any(i.interval in RECURRING_INTERVALS for i in deal.line_items):
        deal.subscription_status = "pending_setup"
    elif deal.subscription_status == "active":
        deal.subscription_status = None
    return cancelled


def _category_for(deal: Deal) -> str:
    items = list(deal.line_items)
    if any(i.interval in RECURRING_INTERVALS for i in items):
        return "Subscriptions"
    if any(i.interval not in RECURRING_INTERVALS and _net(i) > 0
           for i in items):
        return "Services"
    if any(i.setup_fee_minor > 0 for i in items):
        return "Setup fees"
    return "Other income"


def _status_for(paid: int, due: int, requested: str) -> str:
    if paid <= 0:
        # A zero-value deal can still be explicitly marked paid.
        return "paid" if requested == "paid" and due <= 0 else "unpaid"
    if due > 0 and paid >= due:
        return "paid"
    if due <= 0:
        return "paid"
    return "partial"


def set_deal_payment(db: Session, deal: Deal, actor_id, status: str,
                     amount_minor: int | None = None,
                     paid_at: datetime | None = None,
                     method: str | None = None) -> dict:
    """Set a WON deal's payment status, moving real money.

    status: unpaid|partial|paid (partially_paid accepted). amount_minor is
    the TOTAL paid toward the deal (required for partial; defaults to the
    amount due for paid; >= due becomes paid). Money already collected via
    deal invoices counts toward the total, so the source='deal' payment
    created here is only the top-up. Caller commits.
    """
    if deal.status != "won":
        raise DealPaymentError(
            "Only a won deal can have a payment status; move it to Won first")
    requested = normalize_status(status)
    method_norm = normalize_method(method)
    if amount_minor is not None and (
            not isinstance(amount_minor, int) or isinstance(amount_minor, bool)
            or amount_minor < 0 or amount_minor > 10**12):
        raise DealPaymentError("payment_amount_minor must be a positive amount")
    db.flush()
    due = due_minor(deal)
    if requested == "partial":
        if not amount_minor:
            raise DealPaymentError(
                "Partially paid requires payment_amount_minor")
        if due > 0 and amount_minor >= due:
            requested = "paid"
    target = {"unpaid": 0,
              "partial": amount_minor or 0,
              "paid": amount_minor if amount_minor is not None else due}[requested]
    if requested == "paid" and target == 0 and due > 0:
        raise DealPaymentError("payment_amount_minor must be greater than 0")

    other_paid = _other_paid_minor(db, deal)
    # Invoice/manual money cannot be un-collected from here: the effective
    # paid total is at least what those payments already collected.
    effective_paid = max(other_paid, target)
    deal_payment_amount = effective_paid - other_paid
    effective_status = _status_for(effective_paid, due, requested)

    existing = _active_deal_payments(db, deal)
    existing_total = sum(p.amount_minor for p in existing)
    # Effective date/method: explicit input wins; otherwise keep what the
    # deal already shows so re-marking the same state is a no-op.
    if effective_status == "unpaid":
        effective_paid_at = None
        effective_method = None
    else:
        effective_paid_at = aware(paid_at) or aware(deal.paid_at) or (
            aware(existing[0].paid_at) if existing else None) or now()
        effective_method = method_norm or deal.payment_method or (
            existing[0].method if existing else None) or "manual"

    same_payment = (
        (deal_payment_amount == 0 and not existing)
        or (len(existing) == 1
            and existing[0].amount_minor == deal_payment_amount
            and existing[0].method == effective_method
            and aware(existing[0].paid_at) == effective_paid_at))
    unchanged = (
        same_payment
        and deal.payment_status == effective_status
        and aware(deal.paid_at) == effective_paid_at
        and deal.payment_method == effective_method)
    if unchanged:
        subscription_ids = (
            _ensure_subscriptions(db, deal, actor_id, effective_paid_at)
            if effective_status in ("partial", "paid") else [])
        db.flush()
        return _result(deal, due, effective_paid, effective_status,
                       payment_id=existing[0].id if existing else None,
                       subscription_ids=subscription_ids, changed=False)

    previous_status = deal.payment_status
    voided_ids, linked_invoice_ids = _void_deal_payments(db, deal)
    payment_id = None
    if deal_payment_amount > 0:
        ensure_default_categories(db, deal.business_id)
        # Preserve a prior invoice link when the replacement still fits
        # that invoice (edit amount/date/method after reconciliation).
        invoice_id = None
        for candidate_id in linked_invoice_ids:
            inv = db.get(Invoice, candidate_id)
            if (inv is not None and inv.business_id == deal.business_id
                    and inv.status != "void"
                    and deal_payment_amount
                    <= inv.total_minor - inv.amount_paid_minor):
                invoice_id = inv.id
                break
        pay = Payment(
            business_id=deal.business_id, invoice_id=invoice_id,
            deal_id=deal.id,
            contact_business_id=deal.contact_business_id,
            company_id=deal.company_id, owner_user_id=deal.owner_user_id,
            amount_minor=deal_payment_amount, currency=deal.currency,
            method=effective_method, status="succeeded",
            paid_at=effective_paid_at,
            description=f"Won deal payment: {deal.title}"[:500],
            category=_category_for(deal), source="deal",
            recurring_interval="none")
        db.add(pay)
        db.flush()
        payment_id = pay.id
        # Same automation event a manual succeeded payment emits (lazy
        # import: automation_service imports this module).
        from .automation_service import emit_event
        emit_event(db, deal.business_id, "payment_succeeded",
                   {"contact_business_id": deal.contact_business_id,
                    "deal_id": deal.id, "payment_id": pay.id,
                    "invoice_id": invoice_id, "subscription_id": None},
                   event_key=f"payment_succeeded:{pay.id}",
                   actor_id=actor_id)
        if invoice_id:
            recompute_invoice(db, db.get(Invoice, invoice_id))

    deal.payment_status = effective_status
    deal.payment_method = effective_method
    deal.paid_at = effective_paid_at
    subscription_ids: list[str] = []
    cancelled_ids: list[str] = []
    if effective_status in ("partial", "paid"):
        # Also for a zero-value paid deal (no payment row, but the
        # recurring subscription should still start).
        subscription_ids = _ensure_subscriptions(
            db, deal, actor_id, effective_paid_at)
    elif requested == "unpaid":
        cancelled_ids = _cancel_subscriptions(
            db, deal, actor_id, "Won deal payment reversed to unpaid")
    db.flush()
    details = {
        "from_status": previous_status, "to_status": effective_status,
        "requested_status": requested,
        "amount_due_minor": due, "amount_paid_minor": effective_paid,
        "amount_outstanding_minor": max(0, due - effective_paid),
        "currency": deal.currency, "method": effective_method,
        "paid_at": effective_paid_at.isoformat() if effective_paid_at else None,
        "payment_id": payment_id, "voided_payment_ids": voided_ids,
        "subscription_ids": subscription_ids,
        "cancelled_subscription_ids": cancelled_ids,
    }
    audit(db, business_id=deal.business_id, actor_id=actor_id,
          action="deal.payment_status_changed", entity_type="deal",
          entity_id=deal.id, details=details)
    label = {"unpaid": "unpaid", "partial": "partially paid",
             "paid": "paid"}[effective_status]
    _timeline(db, deal, actor_id,
              f"Deal marked {label}: {deal.title}", details)
    return _result(deal, due, effective_paid, effective_status,
                   payment_id=payment_id, voided_ids=voided_ids,
                   subscription_ids=subscription_ids,
                   cancelled_ids=cancelled_ids, changed=True)


def _result(deal, due, paid, status, payment_id=None, voided_ids=None,
            subscription_ids=None, cancelled_ids=None, changed=True) -> dict:
    return {
        "deal_id": deal.id, "payment_status": status,
        "payment_method": deal.payment_method,
        "paid_at": aware(deal.paid_at).isoformat() if deal.paid_at else None,
        "amount_due_minor": due, "amount_paid_minor": paid,
        "amount_outstanding_minor": max(0, due - paid),
        "currency": deal.currency, "payment_id": payment_id,
        "voided_payment_ids": voided_ids or [],
        "subscription_ids": subscription_ids or [],
        "cancelled_subscription_ids": cancelled_ids or [],
        "changed": changed,
    }


def reverse_deal_payment(db: Session, deal: Deal, actor_id,
                         reason: str = "Deal reopened") -> dict:
    """Safe reversal when a deal leaves Won (reopen / move out / exit):
    void source='deal' payments, cancel won_deal subscriptions, reset the
    payment fields to unpaid. Invoice/manual payments are real collected
    money and are left untouched. Caller commits."""
    previous_status = deal.payment_status
    voided_ids, _ = _void_deal_payments(db, deal)
    cancelled_ids = _cancel_subscriptions(db, deal, actor_id, reason)
    deal.payment_status = "unpaid"
    deal.payment_method = None
    deal.paid_at = None
    db.flush()
    changed = bool(voided_ids or cancelled_ids
                   or previous_status != "unpaid")
    if changed:
        details = {"from_status": previous_status, "to_status": "unpaid",
                   "reason": reason, "voided_payment_ids": voided_ids,
                   "cancelled_subscription_ids": cancelled_ids,
                   "currency": deal.currency}
        audit(db, business_id=deal.business_id, actor_id=actor_id,
              action="deal.payment_reversed", entity_type="deal",
              entity_id=deal.id, details=details)
        _timeline(db, deal, actor_id,
                  f"Deal payment reversed ({reason}): {deal.title}", details)
    return {"deal_id": deal.id, "payment_status": "unpaid",
            "voided_payment_ids": voided_ids,
            "cancelled_subscription_ids": cancelled_ids, "changed": changed}


def sync_deal_payment_status(db: Session, deal: Deal, actor_id=None) -> dict:
    """Recompute a won deal's payment_status from real payments (after an
    invoice payment/refund for the deal). Never creates/voids payments;
    only the deal-level status/method/date follow the money, and
    subscriptions are ensured once money has actually been collected."""
    if deal.status != "won":
        return _result(deal, due_minor(deal), paid_minor(db, deal),
                       deal.payment_status or "unpaid", changed=False)
    db.flush()
    due = due_minor(deal)
    paid = paid_minor(db, deal)
    status = _status_for(paid, due, deal.payment_status or "unpaid")
    # An explicitly paid zero-value deal stays paid (no payment row exists).
    if paid == 0 and due == 0 and deal.payment_status == "paid":
        status = "paid"
    latest = None
    if paid > 0:
        rows = [p for p in _deal_payments_query(db, deal).all()
                if p.status == "succeeded"]
        latest = max(rows, key=lambda p: aware(p.paid_at), default=None)
    new_paid_at = aware(latest.paid_at) if latest else (
        aware(deal.paid_at) if status == "paid" else None)
    new_method = latest.method if latest else (
        deal.payment_method if status == "paid" else None)
    changed = (deal.payment_status != status
               or aware(deal.paid_at) != new_paid_at
               or deal.payment_method != new_method)
    previous_status = deal.payment_status
    deal.payment_status = status
    deal.paid_at = new_paid_at
    deal.payment_method = new_method
    subscription_ids = []
    if paid > 0 and new_paid_at is not None:
        subscription_ids = _ensure_subscriptions(db, deal, actor_id,
                                                 new_paid_at)
    db.flush()
    if changed:
        details = {"from_status": previous_status, "to_status": status,
                   "amount_due_minor": due, "amount_paid_minor": paid,
                   "amount_outstanding_minor": max(0, due - paid),
                   "currency": deal.currency, "method": new_method,
                   "paid_at": new_paid_at.isoformat() if new_paid_at else None,
                   "subscription_ids": subscription_ids}
        audit(db, business_id=deal.business_id, actor_id=actor_id,
              action="deal.payment_status_changed", entity_type="deal",
              entity_id=deal.id, details=details)
        _timeline(db, deal, actor_id,
                  f"Deal payment status {status}: {deal.title}", details)
    return _result(deal, due, paid, status,
                   subscription_ids=subscription_ids, changed=changed)


def deal_outstanding_by_currency(db: Session, business_ids,
                                 contact_business_id: str | None = None
                                 ) -> dict[str, int]:
    """Won-deal outstanding (due - paid) grouped by currency, excluding
    deals that already have an open (sent/partially_paid/overdue) invoice
    — that invoice balance is counted in outstanding separately, so
    including the deal too would double-count. Caller must pass only
    finance-authorized business ids."""
    business_ids = list(business_ids or [])
    if not business_ids:
        return {}
    q = (db.query(Deal)
         .filter(Deal.business_id.in_(business_ids),
                 Deal.status == "won", Deal.deleted_at.is_(None)))
    if contact_business_id:
        q = q.filter(Deal.contact_business_id == contact_business_id)
    deals = q.all()
    if not deals:
        return {}
    open_invoice_deal_ids = {
        row[0] for row in db.query(Invoice.deal_id)
        .filter(Invoice.business_id.in_(business_ids),
                Invoice.deal_id.in_([d.id for d in deals]),
                Invoice.status.in_(tuple(OPEN_INVOICE_STATUSES)),
                Invoice.deleted_at.is_(None)).all() if row[0]}
    deals = [d for d in deals if d.id not in open_invoice_deal_ids]
    if not deals:
        return {}
    items: dict[str, list] = defaultdict(list)
    for item in (db.query(DealLineItem)
                 .filter(DealLineItem.deal_id.in_([d.id for d in deals]))
                 .all()):
        items[item.deal_id].append(item)
    paid_map = paid_minor_map(db, deals)
    totals: dict[str, int] = defaultdict(int)
    for deal in deals:
        outstanding = due_minor(deal, items.get(deal.id, [])) \
            - paid_map.get(deal.id, 0)
        if outstanding > 0:
            totals[deal.currency] += outstanding
    return dict(totals)


def reconcile_deal_payments_to_invoice(db: Session, deal: Deal,
                                       invoice: Invoice, amount_minor: int,
                                       actor_id=None) -> dict:
    """Link existing unlinked source='deal' payments to an invoice for
    the same deal, up to amount_minor, instead of collecting the same
    money twice. A payment larger than the needed cover is split into a
    linked portion (keeps the original id) and an unlinked remainder, so
    collected total is unchanged and the invoice is never overpaid.
    Returns {covered_minor, payment_ids}. Caller commits."""
    if amount_minor <= 0 or invoice.deal_id != deal.id:
        return {"covered_minor": 0, "payment_ids": []}
    candidates = [p for p in _active_deal_payments(db, deal)
                  if p.invoice_id is None and p.currency == invoice.currency]
    covered = 0
    linked_ids: list[str] = []
    remaining = amount_minor
    for pay in candidates:
        if remaining <= 0:
            break
        if pay.amount_minor <= remaining:
            pay.invoice_id = invoice.id
            covered += pay.amount_minor
            remaining -= pay.amount_minor
            linked_ids.append(pay.id)
        else:
            portion = remaining
            remainder = Payment(
                business_id=pay.business_id, deal_id=deal.id,
                contact_business_id=pay.contact_business_id,
                company_id=pay.company_id, owner_user_id=pay.owner_user_id,
                amount_minor=pay.amount_minor - portion,
                currency=pay.currency, method=pay.method,
                status="succeeded", paid_at=pay.paid_at,
                description=pay.description, category=pay.category,
                account=pay.account, counterparty=pay.counterparty,
                recurring_interval=pay.recurring_interval, source="deal")
            db.add(remainder)
            pay.amount_minor = portion
            pay.invoice_id = invoice.id
            covered += portion
            remaining = 0
            linked_ids.append(pay.id)
    if covered:
        db.flush()
        recompute_invoice(db, invoice)
        details = {"deal_id": deal.id, "invoice_id": invoice.id,
                   "covered_minor": covered, "currency": invoice.currency,
                   "payment_ids": linked_ids}
        audit(db, business_id=deal.business_id, actor_id=actor_id,
              action="deal.payment_reconciled", entity_type="invoice",
              entity_id=invoice.id, details=details)
        _timeline(db, deal, actor_id,
                  f"Deal payment linked to invoice {invoice.number}: "
                  f"{deal.title}", details)
    return {"covered_minor": covered, "payment_ids": linked_ids}
