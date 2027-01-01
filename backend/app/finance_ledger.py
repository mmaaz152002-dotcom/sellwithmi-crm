"""Unified finance ledger: categories, merged payment+expense rows, totals,
and dashboard finance aggregates.

Payments stay the source of truth for collected revenue (succeeded minus
refunds). The ledger is a read model over Payment + Expense rows plus
manual/imported entries stored in those same tables (source='ledger_manual'
/ 'ledger_import'), so every existing report keeps reconciling.

Money is integer minor units + currency, grouped by currency (no fake FX).
Only PAID expenses count toward expenses/profit; pending/overdue expenses
and pending income are reported separately. Failed payments are listed but
excluded from every total.
"""
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .models import Business, Expense, FinanceCategory, Payment

CURRENCIES = {"HUF", "EUR", "USD"}
LEDGER_STATUSES = {"paid", "pending", "overdue"}
RECURRING_INTERVALS = {"none", "monthly", "yearly"}
MANUAL_SOURCES = {"ledger_manual", "ledger_import", "manual"}

DEFAULT_CATEGORIES: dict[str, list[str]] = {
    "income": ["Subscriptions", "Setup fees", "Services", "Other income"],
    "expense": ["Marketing/Ads", "Hosting/Software", "Contractors", "Salaries",
                "Office", "Travel", "Taxes/Fees", "Other"],
}


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt: datetime | None) -> str | None:
    dt = aware(dt)
    return dt.isoformat() if dt else None


def normalize_name(name: str) -> str:
    """Case/accent-insensitive key for category uniqueness + dedupe."""
    folded = unicodedata.normalize("NFKD", (name or "").strip().lower())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", folded)


# ---------------------------------------------------------------- categories
def ensure_default_categories(db: Session, business_id: str) -> list[FinanceCategory]:
    """Idempotently create the default income/expense categories for a
    business (existing, new, or pre-0013). Caller commits. Categories are
    defaults, not sample data: sample removal keeps them."""
    existing = { (c.kind, c.name_normalized): c for c in
                 db.query(FinanceCategory).filter_by(business_id=business_id).all() }
    created = False
    for kind, names in DEFAULT_CATEGORIES.items():
        for idx, name in enumerate(names):
            key = (kind, normalize_name(name))
            row = existing.get(key)
            if row is None:
                row = FinanceCategory(business_id=business_id, name=name,
                                      name_normalized=key[1], kind=kind,
                                      sort_order=idx, is_default=True,
                                      source="default")
                db.add(row)
                existing[key] = row
                created = True
            elif row.deleted_at is not None and row.is_default:
                # A deleted default stays deleted only if the user deleted it
                # explicitly via the API, which sets is_default=False first
                # (see delete endpoint); here we only revive untouched rows.
                pass
    if created:
        db.flush()
    return sorted((c for c in existing.values() if c.deleted_at is None),
                  key=lambda c: (c.kind, c.sort_order, c.name.lower()))


def ensure_category(db: Session, business_id: str, name: str, kind: str,
                    source: str = "ledger") -> FinanceCategory:
    """Create-or-reuse a category by normalized name (custom categories typed
    in the ledger / import become managed categories). Revives a soft-deleted
    row instead of violating the unique constraint. Caller commits."""
    name = (name or "").strip()[:120]
    normalized = normalize_name(name)
    row = (db.query(FinanceCategory)
           .filter_by(business_id=business_id, kind=kind,
                      name_normalized=normalized).first())
    if row:
        if row.deleted_at is not None:
            row.deleted_at = None
            row.name = name
            db.flush()
        return row
    max_order = max((c.sort_order for c in db.query(FinanceCategory)
                     .filter_by(business_id=business_id, kind=kind).all()),
                    default=-1)
    row = FinanceCategory(business_id=business_id, name=name,
                          name_normalized=normalized, kind=kind,
                          sort_order=max_order + 1, is_default=False,
                          source=source)
    db.add(row)
    db.flush()
    return row


def serialize_category(db: Session, cat: FinanceCategory) -> dict:
    business = db.get(Business, cat.business_id)
    return {
        "id": cat.id, "business_id": cat.business_id,
        "business_name": business.name if business else None,
        "name": cat.name, "kind": cat.kind, "color": cat.color,
        "sort_order": cat.sort_order, "is_default": cat.is_default,
        "source": cat.source, "created_at": iso(cat.created_at),
        "updated_at": iso(cat.updated_at),
    }


# ---------------------------------------------------------------- row logic
def derived_payment_category(pay: Payment) -> str:
    if pay.category:
        return pay.category
    if pay.subscription_id:
        return "Subscriptions"
    if pay.invoice_id:
        return "Services"
    return "Other income"


def is_manual_payment(pay: Payment) -> bool:
    """Fully editable/deletable: created by hand in the ledger/import/manual
    entry and not tied to an invoice, subscription, external system or refund."""
    return (pay.source in MANUAL_SOURCES and not pay.invoice_id
            and not pay.subscription_id and not pay.external_id
            and not pay.refund_of_payment_id and pay.status != "refunded")


def payment_origin(pay: Payment) -> str:
    if pay.source == "sample_seed":
        return "sample_seed"
    if is_manual_payment(pay):
        return "manual"
    if pay.invoice_id or pay.subscription_id or pay.external_id \
            or pay.refund_of_payment_id or pay.status == "refunded":
        return "automatic"
    if pay.source not in MANUAL_SOURCES:
        return "automatic"
    return "manual"


def expense_display_status(exp: Expense, moment: datetime | None = None) -> str:
    status = exp.status or "paid"
    if status == "pending" and exp.due_date \
            and aware(exp.due_date) < (moment or now()):
        return "overdue"
    return status


def payment_ledger_status(pay: Payment) -> str:
    return {"succeeded": "paid", "pending": "pending",
            "refunded": "refunded", "failed": "failed"}.get(pay.status, pay.status)


def _business_names(db: Session, business_ids: list[str]) -> dict[str, str]:
    if not business_ids:
        return {}
    return {b.id: b.name for b in db.query(Business)
            .filter(Business.id.in_(business_ids)).all()}


def payment_item(pay: Payment, business_name: str | None) -> dict:
    manual = is_manual_payment(pay)
    date = aware(pay.paid_at)
    signed = -pay.amount_minor if pay.status == "refunded" else pay.amount_minor
    return {
        "id": f"payment:{pay.id}", "record_id": pay.id, "record_type": "payment",
        "entry_type": "income", "business_id": pay.business_id,
        "business_name": business_name,
        "date": iso(date), "month": date.strftime("%Y-%m"),
        "category": derived_payment_category(pay),
        "description": pay.description or "",
        "counterparty": pay.counterparty,
        "account": pay.account or ("Stripe" if pay.method == "stripe" else None),
        "amount_minor": signed, "currency": pay.currency,
        "status": payment_ledger_status(pay),
        "recurring_interval": pay.recurring_interval or "none",
        "origin": payment_origin(pay),
        "editable": manual, "annotation_editable": True,
        "deletable": manual, "method": pay.method,
        "source": pay.source, "due_date": None,
        "invoice_id": pay.invoice_id, "subscription_id": pay.subscription_id,
    }


def expense_item(exp: Expense, business_name: str | None,
                 moment: datetime | None = None) -> dict:
    date = aware(exp.expense_date)
    return {
        "id": f"expense:{exp.id}", "record_id": exp.id, "record_type": "expense",
        "entry_type": "expense", "business_id": exp.business_id,
        "business_name": business_name,
        "date": iso(date), "month": date.strftime("%Y-%m"),
        "category": exp.category or "Other",
        "description": exp.title or exp.vendor or exp.category or "",
        "counterparty": exp.vendor,
        "account": exp.account,
        "amount_minor": -exp.amount_minor, "currency": exp.currency,
        "status": expense_display_status(exp, moment),
        "recurring_interval": exp.recurring_interval or "none",
        "origin": "sample_seed" if exp.source == "sample_seed" else "manual",
        "editable": True, "annotation_editable": True,
        "deletable": True, "method": exp.method,
        "source": exp.source, "due_date": iso(exp.due_date),
        "invoice_id": None, "subscription_id": None,
    }


def _empty_totals() -> dict:
    return {"income_minor": 0, "expenses_minor": 0, "net_minor": 0,
            "pending_income_minor": 0, "pending_expenses_minor": 0,
            "overdue_expenses_minor": 0}


def ledger_query(db: Session, business_ids: list[str], *,
                 date_from: datetime | None = None, date_to: datetime | None = None,
                 entry_type: str | None = None, category: str | None = None,
                 account: str | None = None, status: str | None = None,
                 currency: str | None = None, search: str | None = None,
                 limit: int = 200, offset: int = 0) -> dict:
    """Merged ledger over the given (already authorized) businesses.
    Totals cover the whole filtered set, not just the returned page.
    filters.* lists cover the whole authorized scope (stable dropdowns)."""
    moment = now()
    names = _business_names(db, business_ids)
    payments = (db.query(Payment).filter(Payment.business_id.in_(business_ids))
                .filter(Payment.deleted_at.is_(None)).all()) if business_ids else []
    expenses = (db.query(Expense).filter(Expense.business_id.in_(business_ids))
                .filter(Expense.deleted_at.is_(None)).all()) if business_ids else []
    items = [payment_item(p, names.get(p.business_id)) for p in payments]
    items += [expense_item(e, names.get(e.business_id), moment) for e in expenses]

    filters = {
        "categories": sorted({i["category"] for i in items if i["category"]}),
        "accounts": sorted({i["account"] for i in items if i["account"]}),
        "currencies": sorted({i["currency"] for i in items}),
    }

    def keep(item: dict) -> bool:
        date = aware(datetime.fromisoformat(item["date"]))
        if date_from and date < aware(date_from):
            return False
        if date_to and date >= aware(date_to):
            return False
        if entry_type and item["entry_type"] != entry_type:
            return False
        if category and normalize_name(item["category"]) != normalize_name(category):
            return False
        if account and normalize_name(item["account"] or "") != normalize_name(account):
            return False
        if status and item["status"] != status:
            return False
        if currency and item["currency"] != currency:
            return False
        if search:
            haystack = " ".join(str(item.get(k) or "") for k in
                                ("description", "counterparty", "category",
                                 "account", "business_name")).lower()
            if search.lower() not in haystack:
                return False
        return True

    matched = [i for i in items if keep(i)]
    matched.sort(key=lambda i: (i["date"], i["id"]), reverse=True)

    totals: dict[str, dict] = defaultdict(_empty_totals)
    for item in matched:
        bucket = totals[item["currency"]]
        amount = abs(item["amount_minor"])
        if item["entry_type"] == "income":
            if item["status"] == "paid":
                bucket["income_minor"] += item["amount_minor"]
            elif item["status"] == "refunded":
                bucket["income_minor"] += item["amount_minor"]  # negative
            elif item["status"] == "pending":
                bucket["pending_income_minor"] += amount
            # failed: listed, excluded from all totals
        else:
            if item["status"] == "paid":
                bucket["expenses_minor"] += amount
            elif item["status"] == "pending":
                bucket["pending_expenses_minor"] += amount
            elif item["status"] == "overdue":
                bucket["overdue_expenses_minor"] += amount
    for bucket in totals.values():
        bucket["net_minor"] = bucket["income_minor"] - bucket["expenses_minor"]

    return {
        "items": matched[offset:offset + limit],
        "total": len(matched),
        "totals_by_currency": dict(totals),
        "filters": filters,
    }


# ---------------------------------------------------------------- analytics
def _month_starts(start: datetime, end: datetime, cap: int = 36) -> list[datetime]:
    cursor = aware(start).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last = aware(end).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    months = []
    while cursor <= last and len(months) < cap:
        months.append(cursor)
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    return months


def finance_analytics(db: Session, business_ids: list[str],
                      start: datetime, end: datetime,
                      preloaded: dict | None = None) -> dict:
    """Dashboard finance aggregates for [start, end): monthly series
    (zero-filled, capped at 36 months), by category / business / account.
    Paid expenses only in expenses/net; pending/overdue separate.
    Caller must pass only finance.view-authorized business ids."""
    moment = now()
    names = _business_names(db, business_ids)
    if preloaded is not None:
        payments, expenses = preloaded["payments"], preloaded["expenses"]
    else:
        payments = (db.query(Payment).filter(Payment.business_id.in_(business_ids))
                    .filter(Payment.deleted_at.is_(None)).all()) if business_ids else []
        expenses = (db.query(Expense).filter(Expense.business_id.in_(business_ids))
                    .filter(Expense.deleted_at.is_(None)).all()) if business_ids else []

    def in_range(dt) -> bool:
        dt = aware(dt)
        return dt is not None and aware(start) <= dt < aware(end)

    currencies = sorted({p.currency for p in payments if in_range(p.paid_at)}
                        | {e.currency for e in expenses if in_range(e.expense_date)})

    # Single-pass month bucketing (was months x payments + months x expenses).
    from collections import defaultdict as _dd
    _income: dict[tuple, int] = _dd(int)
    for p in payments:
        if p.status in {"succeeded", "refunded"} and in_range(p.paid_at):
            _d = aware(p.paid_at)
            _income[((_d.year, _d.month), p.currency)] += (
                -p.amount_minor if p.status == "refunded" else p.amount_minor)
    _spent: dict[tuple, int] = _dd(int)
    for e in expenses:
        if expense_display_status(e, moment) == "paid" and in_range(e.expense_date):
            _d = aware(e.expense_date)
            _spent[((_d.year, _d.month), e.currency)] += e.amount_minor
    series: list[dict] = []
    for m_start in _month_starts(start, end):
        for currency in currencies or ["EUR"]:
            income = _income.get(((m_start.year, m_start.month), currency), 0)
            spent = _spent.get(((m_start.year, m_start.month), currency), 0)
            series.append({"month": m_start.strftime("%Y-%m"), "currency": currency,
                           "income_minor": income, "expenses_minor": spent,
                           "net_minor": income - spent})

    by_category: dict[str, dict[tuple, dict]] = {"income": {}, "expense": {}}
    by_business: dict[tuple, dict] = {}
    by_account: dict[tuple, dict] = {}

    def biz_row(business_id: str, currency: str) -> dict:
        return by_business.setdefault((business_id, currency), {
            "business_id": business_id, "business_name": names.get(business_id),
            "currency": currency, "income_minor": 0, "expenses_minor": 0,
            "net_minor": 0, "pending_income_minor": 0,
            "pending_expenses_minor": 0, "overdue_expenses_minor": 0})

    def account_row(account: str | None, currency: str) -> dict:
        return by_account.setdefault((account, currency), {
            "account": account, "currency": currency, "income_minor": 0,
            "expenses_minor": 0, "net_minor": 0, "pending_income_minor": 0,
            "pending_expenses_minor": 0, "overdue_expenses_minor": 0})

    for pay in payments:
        if not in_range(pay.paid_at) or pay.status == "failed":
            continue
        signed = -pay.amount_minor if pay.status == "refunded" else pay.amount_minor
        if pay.status in {"succeeded", "refunded"}:
            cat = by_category["income"].setdefault(
                (derived_payment_category(pay), pay.currency),
                {"category": derived_payment_category(pay), "currency": pay.currency,
                 "amount_minor": 0})
            cat["amount_minor"] += signed
            biz_row(pay.business_id, pay.currency)["income_minor"] += signed
            account_row(pay.account or ("Stripe" if pay.method == "stripe" else None),
                        pay.currency)["income_minor"] += signed
        elif pay.status == "pending":
            biz_row(pay.business_id, pay.currency)["pending_income_minor"] += pay.amount_minor
            account_row(pay.account, pay.currency)["pending_income_minor"] += pay.amount_minor
    for exp in expenses:
        if not in_range(exp.expense_date):
            continue
        status = expense_display_status(exp, moment)
        if status == "paid":
            cat = by_category["expense"].setdefault(
                (exp.category or "Other", exp.currency),
                {"category": exp.category or "Other", "currency": exp.currency,
                 "amount_minor": 0})
            cat["amount_minor"] += exp.amount_minor
            biz_row(exp.business_id, exp.currency)["expenses_minor"] += exp.amount_minor
            account_row(exp.account, exp.currency)["expenses_minor"] += exp.amount_minor
        elif status == "pending":
            biz_row(exp.business_id, exp.currency)["pending_expenses_minor"] += exp.amount_minor
            account_row(exp.account, exp.currency)["pending_expenses_minor"] += exp.amount_minor
        elif status == "overdue":
            biz_row(exp.business_id, exp.currency)["overdue_expenses_minor"] += exp.amount_minor
            account_row(exp.account, exp.currency)["overdue_expenses_minor"] += exp.amount_minor
    for row in list(by_business.values()) + list(by_account.values()):
        row["net_minor"] = row["income_minor"] - row["expenses_minor"]

    return {
        "finance_series": series,
        "finance_by_category": {
            "income": sorted(by_category["income"].values(),
                             key=lambda r: -r["amount_minor"]),
            "expense": sorted(by_category["expense"].values(),
                              key=lambda r: -r["amount_minor"]),
        },
        "finance_by_business": sorted(by_business.values(),
                                      key=lambda r: -r["net_minor"]),
        "finance_by_account": sorted(by_account.values(),
                                     key=lambda r: -r["net_minor"]),
        "finance_currencies": currencies,
    }
