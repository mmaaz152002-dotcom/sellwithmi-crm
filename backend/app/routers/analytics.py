"""Phase 6 analytics: dashboard, funnel, lost-reason analysis, forecast.

Every number is computed from real database rows (payments, stage history,
deal exits). Nothing is invented: email/marketing metrics return nulls with
status "not_configured" until Phase 7/8; tasks are real since Phase 10.

Funnel cohort logic (documented):
- entered_in_period: distinct deals with a stage-history row INTO the stage
  inside the period (initial creation writes such a row).
- conversion_to_next_percent: of that cohort, the share that has a history
  row into the NEXT funnel stage (in stage order, skipping lost stages;
  the funnel ends at Won) at any time after entering.
  Skipping a stage therefore does not count as converting through it.
- lost_summary: lost stages are not funnel segments; current lost deals,
  exits in period, closed-outcome lost rate (lost / (won entered + lost)),
  lost value and top exit reasons are reported separately.
- exited_lost: deal_exits rows whose exit_stage is this stage in period.
- avg_days_in_stage: mean of completed stays (history duration_seconds when
  leaving the stage) and current stays (now - stage_entered_at for deals
  still in the stage).
Money is grouped by currency; top-level *_minor fields mirror the primary
currency (EUR when present). No FX conversion is applied.
"""
import csv
import io
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..models import (AuditLog, Business, ContactBusiness, Deal, DealExit,
                      DealStageHistory, Expense, Invoice, Membership, Payment,
                      Pipeline, PipelineStage, Subscription, Task,
                      TaskAssignee, TimelineEvent, User)
from ..permissions import has_permission
from .deals import line_totals
from ..deal_payments import deal_outstanding_by_currency
from ..finance_ledger import expense_display_status, finance_analytics
from .finance import (collected_amount, finance_summary, invoice_balance,
                      invoice_is_overdue, subscription_mrr)

router = APIRouter(tags=["analytics"])


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt):
    return aware(dt).isoformat() if dt else None


def parse_range(period: str = "30d", date_from: str | None = None,
                date_to: str | None = None):
    """Return (start, end, prev_start, prev_end). End is exclusive-ish: 'now'."""
    end = now()
    if date_from or date_to:
        try:
            start = aware(datetime.fromisoformat(date_from)) if date_from else end - timedelta(days=30)
            end = aware(datetime.fromisoformat(date_to)) if date_to else end
        except ValueError:
            raise HTTPException(422, "Invalid date_from/date_to (use ISO format)")
        if end <= start:
            raise HTTPException(422, "date_to must be after date_from")
        label = "custom"
    else:
        days = {"7d": 7, "30d": 30, "90d": 90, "365d": 365}.get(period)
        if days is None:
            raise HTTPException(422, "period must be 7d, 30d, 90d, 365d or custom dates")
        start = end - timedelta(days=days)
        label = period
    span = end - start
    return start, end, start - span, start, label


def in_range(dt, start, end) -> bool:
    dt = aware(dt)
    return dt is not None and start <= dt < end


def primary_currency(currencies) -> str:
    return "EUR" if "EUR" in currencies else (sorted(currencies)[0] if currencies else "EUR")


def business_name(db, business_id):
    b = db.get(Business, business_id)
    return b.name if b else None


def user_name(db, user_id):
    u = db.get(User, user_id) if user_id else None
    return u.name if u else None


def deal_value(deal) -> dict:
    return line_totals(deal.line_items)


# ---------------------------------------------------------------- dashboard
def dashboard_data(db, business_ids, finance_ids, start, end, prev_start, prev_end, project_ids=None, user_id=None):
    moment = now()
    # Column-only rows (SimpleNamespace) instead of full ORM hydration:
    # at 5k deals + 5k payments the ORM object construction dominated
    # dashboard time. Helpers below only read attributes.
    from types import SimpleNamespace
    from ..models import DealLineItem, InvoiceLineItem

    def _rows(query):
        return [SimpleNamespace(**row._mapping) for row in query]

    deals = _rows(db.query(
        Deal.id, Deal.business_id, Deal.pipeline_id, Deal.stage_id,
        Deal.title, Deal.status, Deal.currency, Deal.probability,
        Deal.next_action, Deal.next_action_date, Deal.stage_entered_at,
        Deal.won_at)
        .filter(Deal.business_id.in_(business_ids))
        .filter(Deal.deleted_at.is_(None))) if business_ids else []
    _items_by_deal: dict[str, list] = defaultdict(list)
    if deals:
        for it in _rows(db.query(
                DealLineItem.deal_id, DealLineItem.quantity,
                DealLineItem.unit_price_minor, DealLineItem.discount_percent,
                DealLineItem.setup_fee_minor, DealLineItem.interval)
                .filter(DealLineItem.business_id.in_(business_ids))):
            _items_by_deal[it.deal_id].append(it)
    for deal in deals:
        deal.line_items = _items_by_deal.get(deal.id, [])
    exits = (db.query(DealExit).filter(DealExit.business_id.in_(business_ids),
                                       DealExit.exit_type.in_({"lost", "disqualified"}),
                                       DealExit.created_at >= start,
                                       DealExit.created_at < end).all()
             ) if business_ids else []
    new_leads = (db.query(func.count(ContactBusiness.id))
                 .filter(ContactBusiness.business_id.in_(business_ids),
                         ContactBusiness.deleted_at.is_(None),
                         ContactBusiness.created_at >= start,
                         ContactBusiness.created_at < end).scalar()
                 ) if business_ids else 0
    subs = _rows(db.query(
        Subscription.id, Subscription.business_id,
        Subscription.contact_business_id, Subscription.company_id,
        Subscription.product_id, Subscription.name, Subscription.status,
        Subscription.interval, Subscription.unit_price_minor,
        Subscription.quantity, Subscription.discount_percent,
        Subscription.currency, Subscription.trial_end_at,
        Subscription.next_billing_at, Subscription.cancelled_at,
        Subscription.source)
        .filter(Subscription.business_id.in_(finance_ids))
        .filter(Subscription.deleted_at.is_(None))) if finance_ids else []
    invoices = _rows(db.query(
        Invoice.id, Invoice.business_id, Invoice.contact_business_id,
        Invoice.company_id, Invoice.subscription_id, Invoice.status,
        Invoice.currency, Invoice.due_date, Invoice.total_minor,
        Invoice.amount_paid_minor, Invoice.source)
        .filter(Invoice.business_id.in_(finance_ids))
        .filter(Invoice.deleted_at.is_(None))) if finance_ids else []
    _inv_items: dict[str, list] = defaultdict(list)
    if invoices:
        for li in _rows(db.query(
                InvoiceLineItem.invoice_id, InvoiceLineItem.product_id,
                InvoiceLineItem.name, InvoiceLineItem.line_total_minor,
                InvoiceLineItem.sort_order)
                .join(Invoice, Invoice.id == InvoiceLineItem.invoice_id)
                .filter(Invoice.business_id.in_(finance_ids))
                .filter(Invoice.deleted_at.is_(None))):
            _inv_items[li.invoice_id].append(li)
    for inv in invoices:
        inv.line_items = _inv_items.get(inv.id, [])
    payments = _rows(db.query(
        Payment.id, Payment.business_id, Payment.invoice_id,
        Payment.subscription_id, Payment.contact_business_id,
        Payment.company_id, Payment.owner_user_id, Payment.amount_minor,
        Payment.currency, Payment.method, Payment.status, Payment.paid_at,
        Payment.category, Payment.account, Payment.source)
        .filter(Payment.business_id.in_(finance_ids))
        .filter(Payment.deleted_at.is_(None))) if finance_ids else []
    expenses = _rows(db.query(
        Expense.id, Expense.business_id, Expense.category, Expense.account,
        Expense.status, Expense.due_date, Expense.amount_minor,
        Expense.currency, Expense.expense_date, Expense.source)
        .filter(Expense.business_id.in_(finance_ids))
        .filter(Expense.deleted_at.is_(None))) if finance_ids else []
    # SQLite returns naive datetimes; normalize once here instead of
    # aware()/.replace() inside every month-series scan below.
    for _row, _fields in [(d, ("next_action_date", "stage_entered_at", "won_at"))
                          for d in deals] + \
            [(p, ("paid_at",)) for p in payments] + \
            [(e, ("expense_date", "due_date")) for e in expenses] + \
            [(i, ("due_date",)) for i in invoices] + \
            [(s_, ("trial_end_at", "next_billing_at", "cancelled_at"))
             for s_ in subs]:
        for _f in _fields:
            _v = getattr(_row, _f, None)
            if _v is not None and _v.tzinfo is None:
                setattr(_row, _f, _v.replace(tzinfo=timezone.utc))
    invoice_by_id = {i.id: i for i in invoices}
    # Display names preloaded once: business_name()/user_name() do a
    # db.get per call and were invoked per payment/deal row below
    # (thousands of queries per dashboard at 20k scale).
    _biz_names = {b.id: b.name for b in db.query(Business.id, Business.name)
                  .filter(Business.id.in_(list({*business_ids, *finance_ids}) or ["-"]))}
    _user_names = {u.id: u.name for u in db.query(User.id, User.name)
                   .filter(User.id.in_(
                       list({pay.owner_user_id for pay in payments
                             if pay.owner_user_id}) or ["-"]))}

    def is_recurring(pay) -> bool:
        if pay.subscription_id:
            return True
        inv = invoice_by_id.get(pay.invoice_id) if pay.invoice_id else None
        return bool(inv and inv.subscription_id)

    currencies: dict[str, dict] = defaultdict(lambda: {
        "mrr_minor": 0, "arr_minor": 0, "collected_minor": 0,
        "collected_prev_minor": 0, "collected_delta_percent": None,
        "recurring_collected_minor": 0, "one_time_collected_minor": 0,
        "expenses_minor": 0, "profit_minor": 0, "outstanding_minor": 0,
        "won_deal_outstanding_minor": 0,
        "pending_income_minor": 0, "pending_expenses_minor": 0,
        "overdue_expenses_minor": 0,
        "overdue_minor": 0, "open_pipeline_mrr_minor": 0,
        "open_pipeline_one_time_minor": 0, "weighted_mrr_minor": 0,
        "weighted_one_time_minor": 0})
    for sub in subs:
        currencies[sub.currency]["mrr_minor"] += subscription_mrr(sub)
    for pay in payments:
        amount = collected_amount(pay)
        if amount == 0:
            continue
        bucket = currencies[pay.currency]
        if in_range(pay.paid_at, start, end):
            bucket["collected_minor"] += amount
            key = ("recurring_collected_minor" if is_recurring(pay)
                   else "one_time_collected_minor")
            bucket[key] += amount
        if in_range(pay.paid_at, prev_start, prev_end):
            bucket["collected_prev_minor"] += amount
    for pay in payments:
        if pay.status == "pending" and in_range(pay.paid_at, start, end):
            currencies[pay.currency]["pending_income_minor"] += pay.amount_minor
    for exp in expenses:
        # Paid expenses only in expenses/profit; pending/overdue separate.
        if in_range(exp.expense_date, start, end):
            status = expense_display_status(exp, moment)
            key = {"paid": "expenses_minor", "pending": "pending_expenses_minor",
                   "overdue": "overdue_expenses_minor"}.get(status)
            if key:
                currencies[exp.currency][key] += exp.amount_minor
    for inv in invoices:
        if inv.status in {"sent", "partially_paid", "overdue"}:
            currencies[inv.currency]["outstanding_minor"] += invoice_balance(inv)
            if invoice_is_overdue(inv):
                currencies[inv.currency]["overdue_minor"] += invoice_balance(inv)
    # Won-but-unpaid deals (finance-authorized businesses only, deals
    # with an open invoice excluded to avoid double-counting).
    if finance_ids:
        for currency, amount in deal_outstanding_by_currency(
                db, finance_ids).items():
            currencies[currency]["outstanding_minor"] += amount
            currencies[currency]["won_deal_outstanding_minor"] += amount
    open_deals = [d for d in deals if d.status == "open"]
    for deal in open_deals:
        totals = deal_value(deal)
        bucket = currencies[deal.currency]
        bucket["open_pipeline_mrr_minor"] += totals["mrr_minor"]
        bucket["open_pipeline_one_time_minor"] += totals["one_time_minor"] + totals["setup_fee_minor"]
        bucket["weighted_mrr_minor"] += totals["mrr_minor"] * deal.probability // 100
        bucket["weighted_one_time_minor"] += (
            (totals["one_time_minor"] + totals["setup_fee_minor"]) * deal.probability // 100)
    for bucket in currencies.values():
        bucket["arr_minor"] = bucket["mrr_minor"] * 12
        bucket["profit_minor"] = bucket["collected_minor"] - bucket["expenses_minor"]
        if bucket["collected_prev_minor"]:
            bucket["collected_delta_percent"] = round(
                (bucket["collected_minor"] - bucket["collected_prev_minor"]) * 100
                / bucket["collected_prev_minor"], 1)

    primary = primary_currency(set(currencies))
    if primary not in currencies:
        currencies[primary]

    active_subs = [s for s in subs if s.status in {"active", "past_due"}]
    active_customers = {(s.business_id, s.contact_business_id or s.company_id)
                        for s in active_subs if s.contact_business_id or s.company_id}
    cancelled_range = [s for s in subs if s.cancelled_at
                       and in_range(s.cancelled_at, start, end)]
    churn_base = len(active_subs) + len(cancelled_range)
    won_range = [d for d in deals if d.won_at and in_range(d.won_at, start, end)]
    lost_range = [e for e in exits if e.exit_type in {"lost", "disqualified"}
                  and in_range(e.created_at, start, end)]
    win_base = len(won_range) + len(lost_range)
    trials_ending = [s for s in subs if s.status == "trial" and s.trial_end_at
                     and moment <= aware(s.trial_end_at) <= moment + timedelta(days=14)]
    overdue_invoices = [i for i in invoices if invoice_is_overdue(i)
                        and i.status in {"sent", "partially_paid", "overdue"}]
    overdue_actions = [d for d in open_deals if d.next_action_date
                       and aware(d.next_action_date) < moment]
    stage_by_id = {s.id: s for s in db.query(PipelineStage)
                   .filter(PipelineStage.business_id.in_(business_ids)).all()} if business_ids else {}
    stale_deals = []
    for deal in open_deals:
        stage = stage_by_id.get(deal.stage_id)
        if stage and stage.stale_after_days and deal.stage_entered_at:
            if (moment - aware(deal.stage_entered_at)).days > stage.stale_after_days:
                stale_deals.append(deal)
    failed_payments = [p for p in payments if p.status == "failed"
                       and in_range(p.paid_at, start, end)]

    # 12-month collected series by business (primary currency).
    month_start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    months = []
    cursor = month_start
    for _ in range(11):
        cursor = (cursor - timedelta(days=1)).replace(day=1)
        months.append(cursor)
    months = list(reversed(months)) + [month_start]
    # Single-pass month bucketing (was 12 months x all payments).
    _month_keys = {(m.year, m.month) for m in months}
    _by_month_business: dict[tuple, int] = defaultdict(int)
    for p in payments:
        if p.currency != primary or not p.paid_at:
            continue
        key = (aware(p.paid_at).year, aware(p.paid_at).month)
        if key in _month_keys:
            _by_month_business[(key, p.business_id)] += collected_amount(p)
    series = []
    for m_start in months:
        values = {bid: _by_month_business.get(((m_start.year, m_start.month), bid), 0)
                  for bid in finance_ids}
        series.append({"month": m_start.strftime("%Y-%m"), "values": values,
                       "total_minor": sum(values.values())})

    # Revenue by business/person in period (primary + other currencies kept).
    by_business: dict[tuple, dict] = {}
    by_person: dict[tuple, dict] = {}
    for pay in payments:
        amount = collected_amount(pay)
        if amount == 0 or not in_range(pay.paid_at, start, end):
            continue
        row = by_business.setdefault((pay.business_id, pay.currency), {
            "business_id": pay.business_id,
            "business_name": _biz_names.get(pay.business_id),
            "currency": pay.currency, "amount_minor": 0, "mrr_minor": 0})
        row["amount_minor"] += amount
        prow = by_person.setdefault((pay.owner_user_id, pay.currency), {
            "user_id": pay.owner_user_id,
            "name": _user_names.get(pay.owner_user_id) or "Unassigned",
            "currency": pay.currency, "amount_minor": 0})
        prow["amount_minor"] += amount
    for sub in subs:
        row = by_business.setdefault((sub.business_id, sub.currency), {
            "business_id": sub.business_id,
            "business_name": _biz_names.get(sub.business_id),
            "currency": sub.currency, "amount_minor": 0, "mrr_minor": 0})
        row["mrr_minor"] += subscription_mrr(sub)

    _preloaded = {"subs": subs, "invoices": invoices,
                  "payments": payments, "expenses": expenses}
    fin = finance_summary(db, finance_ids, preloaded=_preloaded) if finance_ids else None
    # Ledger aggregates (series/category/business/account), finance.view
    # businesses only; empty structures when redacted, never leaked numbers.
    finance_extra = finance_analytics(db, finance_ids, start, end, preloaded=_preloaded) if finance_ids else {
        "finance_series": [], "finance_by_category": {"income": [], "expense": []},
        "finance_by_business": [], "finance_by_account": [],
        "finance_currencies": []}
    top_customers = fin["revenue_per_contact"][:10] if fin else []
    revenue_by_product = fin["revenue_by_product"] if fin else []

    # Recent activity: timeline + audit merged.
    activity = []
    if business_ids:
        for ev in (db.query(TimelineEvent)
                   .filter(TimelineEvent.business_id.in_(business_ids))
                   .order_by(TimelineEvent.created_at.desc()).limit(30).all()):
            activity.append({"kind": "timeline", "business_id": ev.business_id,
                             "business_name": _biz_names.get(ev.business_id),
                             "title": ev.title, "event_type": ev.event_type,
                             "created_at": iso(ev.created_at)})
        for log in (db.query(AuditLog).filter(AuditLog.business_id.in_(business_ids))
                    .order_by(AuditLog.created_at.desc()).limit(30).all()):
            activity.append({"kind": "audit", "business_id": log.business_id,
                             "business_name": _biz_names.get(log.business_id),
                             "title": log.action, "event_type": log.action,
                             "created_at": iso(log.created_at)})
    activity.sort(key=lambda r: r["created_at"] or "", reverse=True)

    # Phase 10 tasks (only businesses with projects.view): counts and
    # the widget rows come from indexed aggregate/limit queries, not a
    # full task-table load.
    task_scope = project_ids if project_ids is not None else business_ids
    def _task_count(*conds):
        if not task_scope:
            return 0
        return db.query(func.count(Task.id)).filter(
            Task.business_id.in_(task_scope), Task.deleted_at.is_(None),
            Task.status.in_(("open", "in_progress")), *conds).scalar()
    tasks_open_count = _task_count()
    tasks_due_count = _task_count(Task.due_at.isnot(None),
                                  Task.due_at <= moment + timedelta(days=7))
    tasks_overdue_count = _task_count(Task.due_at.isnot(None),
                                      Task.due_at < moment)
    task_rows = (db.query(Task).filter(
        Task.business_id.in_(task_scope or ["-"]), Task.deleted_at.is_(None),
        Task.status.in_(("open", "in_progress")))
        .order_by(Task.due_at.is_(None), Task.due_at).limit(10).all())
    tasks_due_soon = (db.query(Task).filter(
        Task.business_id.in_(task_scope or ["-"]), Task.deleted_at.is_(None),
        Task.status.in_(("open", "in_progress")), Task.due_at.isnot(None),
        Task.due_at <= moment + timedelta(days=7))
        .order_by(Task.due_at).limit(50).all())
    my_task_ids = set()
    if user_id and task_rows:
        my_task_ids = {a.task_id for a in db.query(TaskAssignee).filter(
            TaskAssignee.user_id == user_id,
            TaskAssignee.task_id.in_([t.id for t in task_rows])).all()}
    tasks_widget = [{
        "id": t.id, "business_id": t.business_id,
        "business_name": _biz_names.get(t.business_id), "title": t.title,
        "status": t.status, "priority": t.priority, "due_at": iso(t.due_at),
        "project_id": t.project_id,
        "overdue": bool(t.due_at and aware(t.due_at) < moment),
        "mine": t.id in my_task_ids} for t in task_rows]

    upcoming = []
    for sub in subs:
        if sub.status == "trial" and sub.trial_end_at and aware(sub.trial_end_at) >= moment - timedelta(days=1):
            upcoming.append({"kind": "trial_ending", "business_id": sub.business_id,
                             "business_name": _biz_names.get(sub.business_id),
                             "title": f"Trial ending: {sub.name}",
                             "date": iso(sub.trial_end_at), "currency": sub.currency,
                             "amount_minor": subscription_mrr(sub)})
        elif sub.status in {"active", "past_due"} and sub.next_billing_at \
                and moment - timedelta(days=1) <= aware(sub.next_billing_at) <= moment + timedelta(days=30):
            upcoming.append({"kind": "renewal", "business_id": sub.business_id,
                             "business_name": _biz_names.get(sub.business_id),
                             "title": f"Renewal: {sub.name}",
                             "date": iso(sub.next_billing_at), "currency": sub.currency,
                             "amount_minor": subscription_mrr(sub)})
    for deal in open_deals:
        if deal.next_action_date and aware(deal.next_action_date) <= moment + timedelta(days=14):
            upcoming.append({"kind": "next_action", "business_id": deal.business_id,
                             "business_name": _biz_names.get(deal.business_id),
                             "title": f"{deal.title}: {deal.next_action or 'Follow up'}",
                             "date": iso(deal.next_action_date),
                             "currency": deal.currency, "amount_minor": None,
                             "deal_id": deal.id, "pipeline_id": deal.pipeline_id,
                             "overdue": aware(deal.next_action_date) < moment})
    for t in tasks_due_soon:
        upcoming.append({"kind": "task", "business_id": t.business_id,
                         "business_name": _biz_names.get(t.business_id),
                         "title": f"Task: {t.title}", "date": iso(t.due_at),
                         "currency": None, "amount_minor": None,
                         "task_id": t.id, "project_id": t.project_id,
                         "overdue": aware(t.due_at) < moment})
    upcoming.sort(key=lambda r: r["date"] or "")

    alerts = []
    if tasks_overdue_count:
        alerts.append({"kind": "overdue_task", "count": tasks_overdue_count,
                       "title": f"{tasks_overdue_count} overdue task(s)"})
    if failed_payments:
        alerts.append({"kind": "payment_failed", "count": len(failed_payments),
                       "title": f"{len(failed_payments)} failed payment(s) in period"})
    if overdue_invoices:
        alerts.append({"kind": "overdue_invoice", "count": len(overdue_invoices),
                       "title": f"{len(overdue_invoices)} overdue invoice(s)"})
    if trials_ending:
        alerts.append({"kind": "trial_ending", "count": len(trials_ending),
                       "title": f"{len(trials_ending)} trial(s) ending within 14 days"})
    if stale_deals:
        alerts.append({"kind": "stale_deal", "count": len(stale_deals),
                       "title": f"{len(stale_deals)} stale deal(s)"})
    if overdue_actions:
        alerts.append({"kind": "overdue_next_action", "count": len(overdue_actions),
                       "title": f"{len(overdue_actions)} overdue next action(s)"})

    sample = bool(fin and fin.get("sample_data_present"))
    return {
        "period": {"start": iso(start), "end": iso(end),
                   "prev_start": iso(prev_start), "prev_end": iso(prev_end)},
        "business_ids": business_ids, "finance_business_ids": finance_ids,
        "finance_access": bool(finance_ids),
        "primary_currency": primary, "currencies": dict(currencies),
        **currencies[primary],
        "kpis": {
            "active_customers": len(active_customers),
            "active_subscriptions": len(active_subs),
            "trial_subscriptions": len([s for s in subs if s.status == "trial"]),
            "past_due_subscriptions": len([s for s in subs if s.status == "past_due"]),
            "cancelled_in_period": len(cancelled_range),
            "churn_rate_percent": round(len(cancelled_range) * 100 / churn_base, 1) if churn_base else 0,
            "open_deals": len(open_deals),
            "won_in_period": len(won_range), "lost_in_period": len(lost_range),
            "win_rate_percent": round(len(won_range) * 100 / win_base, 1) if win_base else None,
            "new_leads_in_period": new_leads,
            "trials_ending_14d": len(trials_ending),
            "overdue_invoices": len(overdue_invoices),
            "overdue_next_actions": len(overdue_actions),
            "stale_deals": len(stale_deals),
            "tasks_due": tasks_due_count, "tasks_overdue": tasks_overdue_count,
            "tasks_open": tasks_open_count, "tasks_status": "live",
        },
        "revenue_series_12m": series,
        "revenue_by_business": sorted(by_business.values(), key=lambda r: -r["amount_minor"]),
        "revenue_by_person": sorted(by_person.values(), key=lambda r: -r["amount_minor"]),
        "revenue_by_product_all_time": revenue_by_product,
        "top_customers": top_customers,
        "recent_activity": activity[:20], "tasks": tasks_widget,
        "upcoming": upcoming[:20],
        "alerts": alerts,
        "marketing": {"status": "not_configured", "phase": "7-8",
                      "emails_sent": None, "replies": None, "meetings_booked": None,
                      "note": "Email sending/inbox arrive in Phase 7/8; no numbers invented."},
        **finance_extra,
        "sample_data_present": sample,
        "note": "Collected = succeeded payments minus refunds. Amounts grouped "
                "by currency; no FX conversion applied.",
    }


# ------------------------------------------------------------------- funnel
def funnel_data(db, business_id, pipeline_id, start, end):
    pipeline = db.query(Pipeline).filter_by(id=pipeline_id, business_id=business_id) \
        .filter(Pipeline.deleted_at.is_(None)).first()
    if not pipeline:
        raise HTTPException(404, "Pipeline not found")
    stages = sorted(pipeline.stages, key=lambda s: s.sort_order)
    # Column-only rows + one-pass grouping: hydrating every Deal /
    # line-item / history ORM object and rescanning history per stage
    # was ~1s at 5k deals / 10k history rows.
    from ..models import DealLineItem
    deals = (db.query(Deal.id, Deal.stage_id, Deal.deleted_at, Deal.status,
                      Deal.currency, Deal.stage_entered_at)
             .filter_by(business_id=business_id, pipeline_id=pipeline_id).all())
    deal_ids = {d.id for d in deals}
    items_by_deal: dict[str, list] = defaultdict(list)
    for it in (db.query(DealLineItem.deal_id, DealLineItem.quantity,
                        DealLineItem.unit_price_minor,
                        DealLineItem.discount_percent,
                        DealLineItem.setup_fee_minor, DealLineItem.interval)
               .filter(DealLineItem.business_id == business_id).all()):
        if it.deal_id in deal_ids:
            items_by_deal[it.deal_id].append(it)
    entered_period: dict[str, set] = defaultdict(set)
    entered_all: dict[str, set] = defaultdict(set)
    completed_by_stage: dict[str, list] = defaultdict(list)
    for h in (db.query(DealStageHistory.deal_id, DealStageHistory.to_stage_id,
                       DealStageHistory.from_stage_id,
                       DealStageHistory.duration_seconds,
                       DealStageHistory.created_at)
              .filter_by(business_id=business_id, pipeline_id=pipeline_id).all()):
        if h.to_stage_id:
            entered_all[h.to_stage_id].add(h.deal_id)
            if in_range(h.created_at, start, end):
                entered_period[h.to_stage_id].add(h.deal_id)
        if h.from_stage_id and h.duration_seconds is not None:
            completed_by_stage[h.from_stage_id].append(h.duration_seconds / 86400)
    exits_by_stage: dict[str, list] = defaultdict(list)
    period_exits = []
    for e in (db.query(DealExit.deal_id, DealExit.exit_stage_id,
                       DealExit.exit_type, DealExit.created_at,
                       DealExit.category, DealExit.reason_name)
              .filter_by(business_id=business_id).all()):
        if e.deal_id in deal_ids and in_range(e.created_at, start, end):
            exits_by_stage[e.exit_stage_id].append(e)
            period_exits.append(e)
    deals_by_stage: dict[str, list] = defaultdict(list)
    for d in deals:
        if d.deleted_at is None:
            deals_by_stage[d.stage_id].append(d)
    moment = now()

    rows = []
    for idx, stage in enumerate(stages):
        # A deal exited as lost without moving into a Lost stage (direct
        # /exit, or a pipeline with no Lost stage) must not inflate the
        # snapshot count of the stage it still sits in.
        current = [d for d in deals_by_stage.get(stage.id, [])
                   if stage.is_lost or d.status != "lost"]
        entered_ids = entered_period.get(stage.id, set())
        # Funnel ends at Won: lost stages are never a conversion target.
        next_stage = next((s for s in stages[idx + 1:] if not s.is_lost), None) \
            if not stage.is_won else None
        converted = None
        conversion = None
        if next_stage and not stage.is_won and not stage.is_lost:
            converted_ids = entered_all.get(next_stage.id, set()) & entered_ids
            converted = len(converted_ids)
            conversion = round(converted * 100 / len(entered_ids), 1) if entered_ids else None
        stage_exits = exits_by_stage.get(stage.id, [])
        completed_days = completed_by_stage.get(stage.id, [])
        current_days = [(moment - aware(d.stage_entered_at)).total_seconds() / 86400
                        for d in current if d.status == "open" and d.stage_entered_at]
        all_days = completed_days + current_days
        values: dict[str, dict] = defaultdict(lambda: {"mrr_minor": 0, "one_time_minor": 0})
        for deal in current:
            if deal.status in {"open", "won"} or (stage.is_lost and deal.status == "lost"):
                totals = line_totals(items_by_deal.get(deal.id, []))
                values[deal.currency]["mrr_minor"] += totals["mrr_minor"]
                values[deal.currency]["one_time_minor"] += (
                    totals["one_time_minor"] + totals["setup_fee_minor"])
        primary = primary_currency(set(values))
        rows.append({
            "stage_id": stage.id, "stage_name": stage.name, "color": stage.color,
            "sort_order": stage.sort_order, "probability": stage.probability,
            "is_won": stage.is_won, "is_lost": stage.is_lost,
            "current_count": len(current),
            "entered_in_period": len(entered_ids),
            "entered_all_time": len(entered_all.get(stage.id, set())),
            "converted_to_next": converted,
            "conversion_to_next_percent": conversion,
            "exited_lost": len(stage_exits),
            "exits_by_type": {t: len([e for e in stage_exits if e.exit_type == t])
                              for t in sorted({e.exit_type for e in stage_exits})},
            "avg_days_in_stage": round(sum(all_days) / len(all_days), 1) if all_days else None,
            "avg_completed_days": round(sum(completed_days) / len(completed_days), 1)
                if completed_days else None,
            "avg_current_days": round(sum(current_days) / len(current_days), 1)
                if current_days else None,
            "days_sample_size": len(all_days),
            "values_by_currency": dict(values), "primary_currency": primary,
            "mrr_minor": values[primary]["mrr_minor"] if primary in values else 0,
            "one_time_minor": values[primary]["one_time_minor"] if primary in values else 0,
        })
    lost_rows = [r for r in rows if r["is_lost"]]
    lost_in_period = sum(r["exited_lost"] for r in rows)
    won_entered = sum(r["entered_in_period"] for r in rows if r["is_won"])
    closed = won_entered + lost_in_period
    # Lost counter covers every lost deal in the pipeline, including
    # exit-only lost deals still sitting in an open stage.
    lost_deals = [d for d in deals
                  if d.deleted_at is None and d.status == "lost"]
    lost_values: dict[str, dict] = defaultdict(
        lambda: {"mrr_minor": 0, "one_time_minor": 0})
    for deal in lost_deals:
        totals = line_totals(items_by_deal.get(deal.id, []))
        lost_values[deal.currency]["mrr_minor"] += totals["mrr_minor"]
        lost_values[deal.currency]["one_time_minor"] += (
            totals["one_time_minor"] + totals["setup_fee_minor"])
    lost_primary = primary_currency(set(lost_values))
    reason_counts: dict[str, int] = defaultdict(int)
    for e in period_exits:
        reason_counts[e.reason_name or e.category or "Unspecified"] += 1
    lost_summary = {
        "stage_ids": [r["stage_id"] for r in lost_rows],
        "stage_name": lost_rows[0]["stage_name"] if lost_rows else None,
        "current_count": len(lost_deals),
        "lost_in_period": lost_in_period,
        "won_entered_in_period": won_entered,
        "lost_rate_percent": round(lost_in_period * 100 / closed, 1) if closed else None,
        "values_by_currency": dict(lost_values),
        "primary_currency": lost_primary,
        "mrr_minor": lost_values[lost_primary]["mrr_minor"]
            if lost_primary in lost_values else 0,
        "one_time_minor": lost_values[lost_primary]["one_time_minor"]
            if lost_primary in lost_values else 0,
        "top_reasons": [{"reason_name": name, "count": count,
                         "percent": round(count * 100 / lost_in_period, 1)
                             if lost_in_period else 0}
                        for name, count in sorted(
                            reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]],
    }
    funnel_rows = []
    for r in rows:
        if r["is_lost"]:
            continue
        funnel_rows.append(r)
        if r["is_won"]:
            break  # funnel ends at Won
    return {
        "business_id": business_id, "business_name": business_name(db, business_id),
        "pipeline_id": pipeline.id, "pipeline_name": pipeline.name,
        "period": {"start": iso(start), "end": iso(end)},
        "stages": funnel_rows,
        "lost_summary": lost_summary,
        "totals": {
            "current_deals": sum(r["current_count"] for r in funnel_rows),
            "entered_in_period": funnel_rows[0]["entered_in_period"] if funnel_rows else 0,
            "exited_lost_in_period": lost_in_period,
            "open_mrr_minor": sum(r["mrr_minor"] for r in rows if not r["is_won"] and not r["is_lost"]),
        },
        "method": "entered = distinct deals with history into stage in period; "
                  "conversion = cohort share later entering the next funnel "
                  "stage (lost excluded, funnel ends at Won); avg days = "
                  "completed stays + current stays; lost rate = lost exits / "
                  "(won entered + lost exits) in period.",
    }


# -------------------------------------------------------------- lost reasons
def lost_reasons_data(db, business_ids, start, end, pipeline_id=None):
    deals = (db.query(Deal).options(selectinload(Deal.line_items))
             .filter(Deal.business_id.in_(business_ids)).all()
             ) if business_ids else []
    deal_by_id = {d.id: d for d in deals}
    exits = [e for e in (db.query(DealExit)
                         .filter(DealExit.business_id.in_(business_ids),
                                 DealExit.created_at >= start,
                                 DealExit.created_at < end).all()
                         if business_ids else [])
             if (pipeline_id is None
                  or (deal_by_id.get(e.deal_id)
                      and deal_by_id[e.deal_id].pipeline_id == pipeline_id))]
    total = len(exits)

    def exit_value(e):
        deal = deal_by_id.get(e.deal_id)
        if not deal:
            return "EUR", {"mrr_minor": 0, "one_time_minor": 0, "setup_fee_minor": 0,
                           "first_year_minor": 0}
        return deal.currency, deal_value(deal)

    by_reason: dict[tuple, dict] = {}
    by_stage: dict[tuple, dict] = {}
    by_pipeline: dict[str, dict] = {}
    by_month: dict[str, dict] = {}
    notes = []
    for e in exits:
        deal = deal_by_id.get(e.deal_id)
        currency, totals = exit_value(e)
        one_time = totals["one_time_minor"] + totals["setup_fee_minor"]
        key = (e.category, e.reason_name or e.category, currency)
        row = by_reason.setdefault(key, {
            "category": e.category, "reason_name": e.reason_name or e.category,
            "currency": currency, "count": 0, "percent": 0,
            "lost_mrr_minor": 0, "lost_one_time_minor": 0,
            "lost_first_year_minor": 0})
        row["count"] += 1
        row["lost_mrr_minor"] += totals["mrr_minor"]
        row["lost_one_time_minor"] += one_time
        row["lost_first_year_minor"] += totals["first_year_minor"]
        skey = (e.exit_stage_name or "Unknown", currency)
        srow = by_stage.setdefault(skey, {
            "stage_name": e.exit_stage_name or "Unknown", "currency": currency,
            "count": 0, "lost_mrr_minor": 0, "lost_one_time_minor": 0})
        srow["count"] += 1
        srow["lost_mrr_minor"] += totals["mrr_minor"]
        srow["lost_one_time_minor"] += one_time
        if deal:
            pipe = db.get(Pipeline, deal.pipeline_id)
            prow = by_pipeline.setdefault(deal.pipeline_id, {
                "pipeline_id": deal.pipeline_id,
                "pipeline_name": pipe.name if pipe else None,
                "business_id": deal.business_id,
                "business_name": business_name(db, deal.business_id),
                "count": 0, "lost_mrr_minor": 0, "currency": currency})
            prow["count"] += 1
            if currency == prow["currency"]:
                prow["lost_mrr_minor"] += totals["mrr_minor"]
        month = aware(e.created_at).strftime("%Y-%m")
        mrow = by_month.setdefault(month, {"month": month, "count": 0,
                                           "lost_mrr_minor": 0, "currency": currency})
        mrow["count"] += 1
        if currency == mrow["currency"]:
            mrow["lost_mrr_minor"] += totals["mrr_minor"]
        if e.note or e.competitor:
            notes.append({"deal_id": e.deal_id,
                          "deal_title": deal.title if deal else None,
                          "business_name": business_name(db, e.business_id),
                          "reason_name": e.reason_name, "category": e.category,
                          "stage_name": e.exit_stage_name, "note": e.note,
                          "competitor": e.competitor, "exit_type": e.exit_type,
                          "created_at": iso(e.created_at)})
    for row in by_reason.values():
        row["percent"] = round(row["count"] * 100 / total, 1) if total else 0
    notes.sort(key=lambda r: r["created_at"] or "", reverse=True)
    reasons = sorted(by_reason.values(), key=lambda r: (-r["count"], -r["lost_mrr_minor"]))
    return {
        "period": {"start": iso(start), "end": iso(end)},
        "business_ids": business_ids, "pipeline_id": pipeline_id,
        "total_exits": total,
        "by_reason": reasons,
        "by_stage": sorted(by_stage.values(), key=lambda r: -r["count"]),
        "by_pipeline": sorted(by_pipeline.values(), key=lambda r: -r["count"]),
        "trend_by_month": [by_month[m] for m in sorted(by_month)],
        "by_exit_type": {t: len([e for e in exits if e.exit_type == t])
                         for t in sorted({e.exit_type for e in exits})},
        "sample_notes": notes[:20],
        "ai_payload": {
            "status": "ready_for_phase_11", "total_exits": total,
            "period": {"start": iso(start), "end": iso(end)},
            "by_reason": reasons,
            "by_stage": sorted(by_stage.values(), key=lambda r: -r["count"]),
            "notes": notes[:20],
            "instruction": "Summarize common rejection reasons from this data only; "
                           "do not invent counts.",
        },
    }


# ------------------------------------------------------------------ forecast
def forecast_data(db, business_ids):
    deals = (db.query(Deal).options(selectinload(Deal.line_items))
             .filter(Deal.business_id.in_(business_ids),
                     Deal.deleted_at.is_(None), Deal.status == "open").all()
             ) if business_ids else []
    moment = now()
    buckets: dict[tuple, dict] = {}
    by_owner: dict[tuple, dict] = {}

    def bucket_for(deal):
        if not deal.expected_close_date:
            return "no_date", "No close date"
        close = aware(deal.expected_close_date)
        if close < moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0):
            return "overdue", "Overdue"
        return close.strftime("%Y-%m"), close.strftime("%Y-%m")

    for deal in deals:
        totals = deal_value(deal)
        one_time = totals["one_time_minor"] + totals["setup_fee_minor"]
        key_month, label = bucket_for(deal)
        row = buckets.setdefault((key_month, deal.currency), {
            "month": key_month, "label": label, "currency": deal.currency,
            "deal_count": 0, "gross_mrr_minor": 0, "gross_one_time_minor": 0,
            "weighted_mrr_minor": 0, "weighted_one_time_minor": 0,
            "commit_mrr_minor": 0, "commit_one_time_minor": 0})
        row["deal_count"] += 1
        row["gross_mrr_minor"] += totals["mrr_minor"]
        row["gross_one_time_minor"] += one_time
        row["weighted_mrr_minor"] += totals["mrr_minor"] * deal.probability // 100
        row["weighted_one_time_minor"] += one_time * deal.probability // 100
        if deal.probability >= 70:
            row["commit_mrr_minor"] += totals["mrr_minor"]
            row["commit_one_time_minor"] += one_time
        orow = by_owner.setdefault((deal.owner_user_id, deal.currency), {
            "user_id": deal.owner_user_id,
            "name": user_name(db, deal.owner_user_id) or "Unassigned",
            "currency": deal.currency, "deal_count": 0,
            "gross_mrr_minor": 0, "weighted_mrr_minor": 0,
            "gross_one_time_minor": 0, "weighted_one_time_minor": 0})
        orow["deal_count"] += 1
        orow["gross_mrr_minor"] += totals["mrr_minor"]
        orow["weighted_mrr_minor"] += totals["mrr_minor"] * deal.probability // 100
        orow["gross_one_time_minor"] += one_time
        orow["weighted_one_time_minor"] += one_time * deal.probability // 100

    order = {"overdue": "0000-00", "no_date": "9999-99"}
    rows = sorted(buckets.values(),
                  key=lambda r: (order.get(r["month"], r["month"]), r["currency"]))
    for row in rows:
        row["best_case_mrr_minor"] = row["gross_mrr_minor"]
        row["best_case_one_time_minor"] = row["gross_one_time_minor"]
        row["worst_case_mrr_minor"] = row["commit_mrr_minor"]
        row["worst_case_one_time_minor"] = row["commit_one_time_minor"]
    totals: dict[str, dict] = defaultdict(lambda: {
        "deal_count": 0, "gross_mrr_minor": 0, "weighted_mrr_minor": 0,
        "gross_one_time_minor": 0, "weighted_one_time_minor": 0,
        "commit_mrr_minor": 0, "commit_one_time_minor": 0})
    for row in rows:
        t = totals[row["currency"]]
        for field in t:
            t[field] += row[field]
    return {
        "business_ids": business_ids, "by_month": rows,
        "by_owner": sorted(by_owner.values(), key=lambda r: -r["weighted_mrr_minor"]),
        "totals_by_currency": dict(totals),
        "method": "weighted = value x deal probability; best = gross pipeline; "
                  "worst/commit = deals with probability >= 70%.",
    }


def csv_response(rows, fieldnames, filename):
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return PlainTextResponse(buf.getvalue(), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="{filename}"'})


def authorized_ids(db, user, permission):
    memberships = (db.query(Membership).filter_by(user_id=user.id)
                   .join(Business, Business.id == Membership.business_id)
                   .filter(Business.deleted_at.is_(None)).all())
    return [m.business_id for m in memberships if has_permission(m.role, permission)]


# ------------------------------------------------------------------ endpoints
@router.get("/api/v1/businesses/{business_id}/analytics/dashboard")
def business_dashboard(business_id: str, period: str = "30d",
                       date_from: str | None = None, date_to: str | None = None,
                       m: Membership = Depends(require_permission("business.view")),
                       db: Session = Depends(get_db)):
    start, end, prev_start, prev_end, label = parse_range(period, date_from, date_to)
    finance_ids = [business_id] if has_permission(m.role, "finance.view") else []
    project_ids = [business_id] if has_permission(m.role, "projects.view") else []
    out = dashboard_data(db, [business_id], finance_ids, start, end, prev_start,
                         prev_end, project_ids=project_ids, user_id=m.user_id)
    out.update({"business_id": business_id,
                "business_name": business_name(db, business_id), "range": label})
    return out


@router.get("/api/v1/analytics/dashboard")
def all_dashboard(period: str = "30d", date_from: str | None = None,
                  date_to: str | None = None,
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    start, end, prev_start, prev_end, label = parse_range(period, date_from, date_to)
    out = dashboard_data(db, authorized_ids(db, user, "business.view"),
                         authorized_ids(db, user, "finance.view"),
                         start, end, prev_start, prev_end,
                         project_ids=authorized_ids(db, user, "projects.view"),
                         user_id=user.id)
    out.update({"business_id": "all", "business_name": "All Businesses", "range": label})
    return out


@router.get("/api/v1/businesses/{business_id}/analytics/funnel")
def business_funnel(business_id: str, pipeline_id: str | None = None,
                    period: str = "30d", date_from: str | None = None,
                    date_to: str | None = None, format: str = "json",
                    m: Membership = Depends(require_permission("deals.view")),
                    db: Session = Depends(get_db)):
    if not pipeline_id:
        pipe = (db.query(Pipeline).filter_by(business_id=business_id)
                .filter(Pipeline.deleted_at.is_(None))
                .order_by(Pipeline.is_default.desc(), Pipeline.sort_order).first())
        if not pipe:
            raise HTTPException(404, "No pipeline for this business")
        pipeline_id = pipe.id
    start, end, _, _, _ = parse_range(period, date_from, date_to)
    data = funnel_data(db, business_id, pipeline_id, start, end)
    if format == "csv":
        return csv_response(data["stages"],
                            ["stage_name", "current_count", "entered_in_period",
                             "converted_to_next", "conversion_to_next_percent",
                             "exited_lost", "avg_days_in_stage", "mrr_minor",
                             "one_time_minor", "primary_currency"], "funnel.csv")
    return data


@router.get("/api/v1/businesses/{business_id}/analytics/lost-reasons")
def business_lost_reasons(business_id: str, pipeline_id: str | None = None,
                          period: str = "90d", date_from: str | None = None,
                          date_to: str | None = None, format: str = "json",
                          m: Membership = Depends(require_permission("deals.view")),
                          db: Session = Depends(get_db)):
    start, end, _, _, _ = parse_range(period, date_from, date_to)
    data = lost_reasons_data(db, [business_id], start, end, pipeline_id)
    if format == "csv":
        return csv_response(data["by_reason"],
                            ["category", "reason_name", "count", "percent",
                             "lost_mrr_minor", "lost_one_time_minor",
                             "lost_first_year_minor", "currency"], "lost-reasons.csv")
    return data


@router.get("/api/v1/analytics/lost-reasons")
def all_lost_reasons(period: str = "90d", date_from: str | None = None,
                     date_to: str | None = None, format: str = "json",
                     user: User = Depends(current_user), db: Session = Depends(get_db)):
    start, end, _, _, _ = parse_range(period, date_from, date_to)
    data = lost_reasons_data(db, authorized_ids(db, user, "deals.view"), start, end)
    if format == "csv":
        return csv_response(data["by_reason"],
                            ["category", "reason_name", "count", "percent",
                             "lost_mrr_minor", "lost_one_time_minor",
                             "lost_first_year_minor", "currency"], "lost-reasons.csv")
    return data


@router.get("/api/v1/businesses/{business_id}/analytics/forecast")
def business_forecast(business_id: str,
                      m: Membership = Depends(require_permission("deals.view")),
                      db: Session = Depends(get_db)):
    out = forecast_data(db, [business_id])
    out.update({"business_id": business_id,
                "business_name": business_name(db, business_id)})
    return out


@router.get("/api/v1/analytics/forecast")
def all_forecast(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return forecast_data(db, authorized_ids(db, user, "deals.view"))
