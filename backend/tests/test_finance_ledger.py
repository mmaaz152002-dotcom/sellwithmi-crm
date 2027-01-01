"""Finance ledger tests: categories, unified ledger merge/totals, manual
CRUD + annotation protection, isolation/permissions, CSV/XLSX import
(Hungarian Excel shape), analytics aggregates, paid-only profit."""
import io
import json
from datetime import datetime, timezone

from app.finance_import import parse_amount, parse_date_value, parse_import_file

# NOTE: app/db imports are deferred to setup(). This module is collected
# before test_foundation (alphabetical), and importing app.db here would
# bind the engine before foundation sets DATABASE_URL for the suite.
H = {"X-Requested-With": "XMLHttpRequest"}
client = None
_state = {}

EXAMPLE_CSV = (
    "Account & Expenses,Source,Month,Amount,Fizetett\n"
    'Newspaper + business cards + ads,Jessence,Nov-25,"-97,650 Ft",Paid\n'
)


def setup():
    global client
    if _state:
        return _state
    from fastapi.testclient import TestClient
    from app.db import Base, SessionLocal, engine
    from app.main import app
    from app.models import Membership, Payment, User
    from app.security import hash_password
    Base.metadata.create_all(engine)
    client = TestClient(app)
    _state.update({"app": app, "SessionLocal": SessionLocal,
                   "Membership": Membership, "User": User,
                   "hash_password": hash_password, "TestClient": TestClient})
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code == 200, r.text

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["A"] = biz("Ledger Alpha")
    _state["B"] = biz("Ledger Beta")
    a = _state["A"]

    def ledger(bid, **kw):
        payload = {"date": "2025-11-05T00:00:00Z", "currency": "EUR",
                   "status": "paid", "account": "Main"}
        payload.update(kw)
        r = client.post(f"/api/v1/businesses/{bid}/finance/ledger",
                        json=payload, headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    ledger(a, entry_type="income", amount_minor=50000, category="Services",
           description="Consulting Nov", counterparty="Client One")
    ledger(a, entry_type="income", amount_minor=20000, category="Services",
           description="Pending consulting", status="pending")
    ledger(a, entry_type="expense", amount_minor=10000, category="Marketing/Ads",
           description="Ads Nov", counterparty="AdNet")
    ledger(a, entry_type="expense", amount_minor=3000, category="Hosting/Software",
           description="Future hosting", status="pending",
           due_date="2099-01-01T00:00:00Z")
    ledger(a, entry_type="expense", amount_minor=4000, category="Office",
           description="Late office bill", status="pending",
           due_date="2025-11-10T00:00:00Z")
    # Automatic/refunded/failed payments straight in DB (as Stripe would).
    db = _state["SessionLocal"]()
    moment = datetime(2025, 11, 6, tzinfo=timezone.utc)
    db.add_all([
        Payment(business_id=a, amount_minor=70000, currency="EUR", method="stripe",
                status="succeeded", paid_at=moment, external_id="ledger-test-sub-1",
                description="Subscription payment", source="stripe",
                category="Subscriptions", account="Stripe"),
        Payment(business_id=a, amount_minor=5000, currency="EUR", method="stripe",
                status="refunded", paid_at=moment, external_id="ledger-test-ref-1",
                description="Refund", source="stripe",
                category="Subscriptions", account="Stripe"),
        Payment(business_id=a, amount_minor=9000, currency="EUR", method="stripe",
                status="failed", paid_at=moment, external_id="ledger-test-fail-1",
                description="Failed charge", source="stripe",
                category="Subscriptions", account="Stripe"),
    ])
    db.commit()
    db.close()
    return _state


def a():
    return setup()["A"]


def b():
    return setup()["B"]


# ------------------------------------------------------------------- parser
def test_import_parser_amounts_dates_and_example_row():
    assert parse_amount("-97,650 Ft") == (-9765000, "HUF")
    assert parse_amount("97,650 Ft") == (9765000, "HUF")
    assert parse_amount("-97 650 Ft") == (-9765000, "HUF")
    assert parse_amount("1.234,56 €") == (123456, "EUR")
    assert parse_amount("1234.56", "USD") == (123456, "USD")
    assert parse_amount("(1,234.56)", "USD") == (-123456, "USD")
    assert parse_amount("97,65") == (9765, "HUF")
    dt, month_only = parse_date_value("Nov-25")
    assert (dt.year, dt.month, dt.day, month_only) == (2025, 11, 1, True)
    assert parse_date_value("2025.11.03")[0].day == 3
    assert parse_date_value("03/11/2025")[0].month == 11
    parsed = parse_import_file(EXAMPLE_CSV.encode(), "ledger.csv")
    row = parsed["rows"][0]
    assert parsed["mapping"]["description"] == "Account & Expenses"
    assert parsed["mapping"]["account"] == "Source"
    assert row["entry_type"] == "expense" and row["status"] == "paid"
    assert row["amount_minor"] == 9765000 and row["currency"] == "HUF"
    assert row["account"] == "Jessence" and row["month"] == "2025-11"
    assert row["valid"] and row["month_only"]


# ------------------------------------------------------------------- ledger
def test_ledger_merge_signs_statuses_and_totals():
    setup()
    r = client.get(f"/api/v1/businesses/{a()}/finance/ledger")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total"] == 8
    by_desc = {i["description"]: i for i in data["items"]}
    assert by_desc["Consulting Nov"]["amount_minor"] == 50000
    assert by_desc["Consulting Nov"]["origin"] == "manual"
    assert by_desc["Consulting Nov"]["editable"] is True
    assert by_desc["Ads Nov"]["amount_minor"] == -10000
    assert by_desc["Ads Nov"]["record_type"] == "expense"
    assert by_desc["Late office bill"]["status"] == "overdue"  # derived
    assert by_desc["Future hosting"]["status"] == "pending"
    auto = by_desc["Subscription payment"]
    assert auto["origin"] == "automatic" and auto["editable"] is False
    assert auto["annotation_editable"] is True and auto["deletable"] is False
    assert by_desc["Refund"]["amount_minor"] == -5000
    assert by_desc["Refund"]["status"] == "refunded"
    assert by_desc["Failed charge"]["status"] == "failed"
    totals = data["totals_by_currency"]["EUR"]
    assert totals == {"income_minor": 115000, "expenses_minor": 10000,
                      "net_minor": 105000, "pending_income_minor": 20000,
                      "pending_expenses_minor": 3000,
                      "overdue_expenses_minor": 4000}
    assert "Marketing/Ads" in data["filters"]["categories"]
    assert "Stripe" in data["filters"]["accounts"]
    assert data["filters"]["currencies"] == ["EUR"]


def test_ledger_filters_and_pagination():
    setup()
    base = f"/api/v1/businesses/{a()}/finance/ledger"
    assert client.get(base, params={"month": "2025-11"}).json()["total"] == 8
    assert client.get(base, params={"month": "2025-10"}).json()["total"] == 0
    assert client.get(base, params={"type": "expense"}).json()["total"] == 3
    assert client.get(base, params={"status": "pending"}).json()["total"] == 2
    assert client.get(base, params={"category": "services"}).json()["total"] == 2
    assert client.get(base, params={"account": "Stripe"}).json()["total"] == 3
    assert client.get(base, params={"search": "consulting"}).json()["total"] == 2
    assert client.get(base, params={"currency": "HUF"}).json()["total"] == 0
    page = client.get(base, params={"limit": 3, "offset": 3}).json()
    assert page["total"] == 8 and len(page["items"]) == 3
    assert client.get(base, params={"type": "bogus"}).status_code == 422
    assert client.get(base, params={"month": "Nov-25"}).status_code == 422


def test_summary_and_analytics_paid_only_with_aggregates():
    setup()
    summary = client.get(f"/api/v1/businesses/{a()}/finance/summary").json()
    eur = summary["currencies"]["EUR"]
    assert eur["expenses_total_minor"] == 10000  # pending/overdue excluded
    assert eur["pending_expenses_minor"] == 3000
    assert eur["overdue_expenses_minor"] == 4000
    assert eur["pending_income_minor"] == 20000
    assert eur["profit_total_minor"] == 115000 - 10000
    nov = next(m for m in eur["monthly_series"] if m["month"] == "2025-11") \
        if any(m["month"] == "2025-11" for m in eur["monthly_series"]) else None
    if nov:  # only when within the last-6-months window
        assert nov["expenses_minor"] == 10000 and nov["net_minor"] == 105000

    r = client.get(f"/api/v1/businesses/{a()}/analytics/dashboard",
                   params={"date_from": "2025-11-01", "date_to": "2025-12-01"})
    assert r.status_code == 200, r.text
    dash = r.json()
    assert dash["currencies"]["EUR"]["expenses_minor"] == 10000
    assert dash["currencies"]["EUR"]["profit_minor"] == 105000
    assert dash["currencies"]["EUR"]["pending_expenses_minor"] == 3000
    nov_series = next(s for s in dash["finance_series"]
                      if s["month"] == "2025-11" and s["currency"] == "EUR")
    assert nov_series["income_minor"] == 115000
    assert nov_series["expenses_minor"] == 10000
    assert nov_series["net_minor"] == 105000
    income_cats = {c["category"]: c["amount_minor"]
                   for c in dash["finance_by_category"]["income"]}
    assert income_cats == {"Subscriptions": 65000, "Services": 50000}
    expense_cats = {c["category"]: c["amount_minor"]
                    for c in dash["finance_by_category"]["expense"]}
    assert expense_cats == {"Marketing/Ads": 10000}
    by_biz = next(x for x in dash["finance_by_business"]
                  if x["business_id"] == a() and x["currency"] == "EUR")
    assert by_biz["net_minor"] == 105000 and by_biz["overdue_expenses_minor"] == 4000
    by_account = {x["account"]: x for x in dash["finance_by_account"]}
    assert by_account["Stripe"]["income_minor"] == 65000
    assert by_account["Main"]["net_minor"] == 40000
    assert dash["finance_currencies"] == ["EUR"]


# --------------------------------------------------------------- categories
def test_categories_defaults_custom_and_delete_keeps_entries():
    setup()
    r = client.get(f"/api/v1/businesses/{b()}/finance/categories")
    assert r.status_code == 200, r.text
    cats = r.json()
    income = [c["name"] for c in cats if c["kind"] == "income"]
    expense = [c["name"] for c in cats if c["kind"] == "expense"]
    assert income == ["Subscriptions", "Setup fees", "Services", "Other income"]
    assert expense == ["Marketing/Ads", "Hosting/Software", "Contractors",
                       "Salaries", "Office", "Travel", "Taxes/Fees", "Other"]
    assert all(c["business_id"] == b() and c["business_name"] for c in cats)
    # Idempotent: second read does not duplicate defaults.
    assert len(client.get(f"/api/v1/businesses/{b()}/finance/categories")
               .json()) == len(cats)
    dup = client.post(f"/api/v1/businesses/{b()}/finance/categories",
                      json={"name": "subscriptions", "kind": "income"}, headers=H)
    assert dup.status_code == 409
    custom = client.post(f"/api/v1/businesses/{b()}/finance/categories",
                         json={"name": "Affiliates", "kind": "income",
                               "color": "#00B14F"}, headers=H)
    assert custom.status_code == 201, custom.text
    # Ledger entry with a brand-new category creates/reuses it.
    entry = client.post(f"/api/v1/businesses/{b()}/finance/ledger", json={
        "entry_type": "expense", "date": "2025-11-07T00:00:00Z",
        "category": "Newspaper Ads", "description": "Print ad",
        "amount_minor": 12300, "currency": "HUF", "status": "paid",
        "account": "Jessence"}, headers=H)
    assert entry.status_code == 201, entry.text
    names = [c["name"] for c in
             client.get(f"/api/v1/businesses/{b()}/finance/categories").json()]
    assert "Newspaper Ads" in names and "Affiliates" in names
    cat_id = next(c["id"] for c in
                  client.get(f"/api/v1/businesses/{b()}/finance/categories").json()
                  if c["name"] == "Newspaper Ads")
    deleted = client.delete(
        f"/api/v1/businesses/{b()}/finance/categories/{cat_id}", headers=H)
    assert deleted.status_code == 200
    rows = client.get(f"/api/v1/businesses/{b()}/finance/ledger",
                      params={"search": "Print ad"}).json()["items"]
    assert rows and rows[0]["category"] == "Newspaper Ads"  # entry kept
    # Deleted default is not revived by lazy seeding.
    subs = next(c for c in cats if c["name"] == "Subscriptions")
    client.delete(f"/api/v1/businesses/{b()}/finance/categories/{subs['id']}",
                  headers=H)
    names = [c["name"] for c in
             client.get(f"/api/v1/businesses/{b()}/finance/categories").json()]
    assert "Subscriptions" not in names
    all_cats = client.get("/api/v1/finance/categories",
                          params={"business_id": b()}).json()
    assert all_cats and all(c["business_id"] == b() for c in all_cats)


# --------------------------------------------------------------------- CRUD
def test_manual_crud_and_annotation_protection():
    setup()
    created = client.post(f"/api/v1/businesses/{b()}/finance/ledger", json={
        "entry_type": "income", "date": "2025-11-08T00:00:00Z",
        "category": "Other income", "description": "One-off sale",
        "counterparty": "Buyer", "account": "Cash", "amount_minor": 77700,
        "currency": "HUF", "status": "pending",
        "recurring_interval": "monthly", "method": "cash"}, headers=H)
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["status"] == "pending" and item["editable"] is True
    assert item["counterparty"] == "Buyer"
    path = (f"/api/v1/businesses/{b()}/finance/ledger/"
            f"{item['record_type']}/{item['record_id']}")
    patched = client.patch(path, json={"status": "paid", "amount_minor": 88800},
                           headers=H)
    assert patched.status_code == 200 and patched.json()["status"] == "paid"
    assert patched.json()["amount_minor"] == 88800
    assert client.patch(path, json={"entry_type": "expense"},
                        headers=H).status_code == 422
    assert client.post(f"/api/v1/businesses/{b()}/finance/ledger", json={
        "entry_type": "income", "date": "2025-11-08T00:00:00Z",
        "amount_minor": 0, "currency": "HUF"}, headers=H).status_code == 422
    assert client.post(f"/api/v1/businesses/{b()}/finance/ledger", json={
        "entry_type": "income", "date": "2025-11-08T00:00:00Z",
        "amount_minor": 100, "currency": "GBP"}, headers=H).status_code == 422
    assert client.delete(path, headers=H).status_code == 200
    assert client.get(f"/api/v1/businesses/{b()}/finance/ledger",
                      params={"search": "One-off sale"}).json()["total"] == 0

    auto = next(i for i in client.get(
        f"/api/v1/businesses/{a()}/finance/ledger").json()["items"]
        if i["description"] == "Subscription payment")
    auto_path = (f"/api/v1/businesses/{a()}/finance/ledger/"
                 f"{auto['record_type']}/{auto['record_id']}")
    assert client.patch(auto_path, json={"amount_minor": 1},
                        headers=H).status_code == 422
    assert client.patch(auto_path, json={"status": "pending"},
                        headers=H).status_code == 422
    annotated = client.patch(auto_path, json={"category": "Setup fees",
                                              "account": "Stripe EU"},
                             headers=H)
    assert annotated.status_code == 200, annotated.text
    assert annotated.json()["category"] == "Setup fees"
    assert annotated.json()["account"] == "Stripe EU"
    assert client.delete(auto_path, headers=H).status_code == 422


# ------------------------------------------------------- isolation / perms
def _user_client(email, business_id, role):
    setup()
    SessionLocal, User = _state["SessionLocal"], _state["User"]
    Membership, hash_password = _state["Membership"], _state["hash_password"]
    db = SessionLocal()
    user = db.query(User).filter_by(email=email).first()
    if not user:
        user = User(name=email, email=email,
                    password_hash=hash_password("Password123!"))
        db.add(user)
        db.flush()
    if not db.query(Membership).filter_by(user_id=user.id,
                                          business_id=business_id).first():
        db.add(Membership(user_id=user.id, business_id=business_id, role=role))
    db.commit()
    db.close()
    c = _state["TestClient"](_state["app"])
    r = c.post("/api/v1/auth/login",
               json={"email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    return c


def test_isolation_and_permissions():
    setup()
    viewer = _user_client("ledger-viewer@test.hu", a(), "viewer")
    assert viewer.get(f"/api/v1/businesses/{a()}/finance/ledger").status_code == 403
    assert viewer.get(f"/api/v1/businesses/{a()}/finance/categories").status_code == 403
    assert viewer.post(f"/api/v1/businesses/{a()}/finance/ledger", json={
        "entry_type": "income", "date": "2025-11-01T00:00:00Z",
        "amount_minor": 100, "currency": "EUR"}, headers=H).status_code == 403
    assert viewer.get("/api/v1/finance/ledger").json()["total"] == 0

    finance_b = _user_client("ledger-finance@test.hu", b(), "finance")
    assert finance_b.get(f"/api/v1/businesses/{a()}/finance/ledger").status_code == 404
    all_rows = finance_b.get("/api/v1/finance/ledger").json()
    assert all_rows["total"] > 0
    assert {i["business_id"] for i in all_rows["items"]} == {b()}
    # Filter naming an unauthorized business intersects to empty, no leak.
    leaked = finance_b.get("/api/v1/finance/ledger",
                           params={"business_id": a()}).json()
    assert leaked["total"] == 0 and leaked["items"] == []
    cats = finance_b.get("/api/v1/finance/categories").json()
    assert cats and {c["business_id"] for c in cats} == {b()}


# ------------------------------------------------------------------- import
def test_import_preview_import_dedupe_and_errors():
    setup()
    preview = client.post(
        f"/api/v1/businesses/{a()}/finance/ledger/import/preview",
        files={"file": ("ledger.csv", EXAMPLE_CSV.encode(), "text/csv")},
        headers=H)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["summary"] == {"total": 1, "valid": 1, "invalid": 0,
                               "duplicates": 0}
    assert data["rows"][0]["business_id"] == a()

    imported = client.post(
        f"/api/v1/businesses/{a()}/finance/ledger/import",
        files={"file": ("ledger.csv", EXAMPLE_CSV.encode(), "text/csv")},
        data={"options": json.dumps({"skip_duplicates": True,
                                     "default_currency": "HUF"})},
        headers=H)
    assert imported.status_code == 200, imported.text
    assert imported.json()["created"] == 1
    row = client.get(f"/api/v1/businesses/{a()}/finance/ledger",
                     params={"currency": "HUF"}).json()
    assert row["total"] == 1
    assert row["items"][0]["amount_minor"] == -9765000
    assert row["items"][0]["account"] == "Jessence"
    assert row["items"][0]["date"].startswith("2025-11-01")
    assert row["totals_by_currency"]["HUF"]["expenses_minor"] == 9765000

    again = client.post(
        f"/api/v1/businesses/{a()}/finance/ledger/import",
        files={"file": ("ledger.csv", EXAMPLE_CSV.encode(), "text/csv")},
        headers=H)
    assert again.json()["created"] == 0 and again.json()["skipped"] == 1

    bad_csv = ("Account & Expenses,Source,Month,Amount,Fizetett\n"
               "Broken,Jessence,not-a-date,abc,Paid\n"
               "Good row,Jessence,Dec-25,1000 Ft,nem\n")
    bad = client.post(f"/api/v1/businesses/{a()}/finance/ledger/import/preview",
                      files={"file": ("bad.csv", bad_csv.encode(), "text/csv")},
                      headers=H)
    assert bad.status_code == 200, bad.text
    rows = bad.json()["rows"]
    assert rows[0]["valid"] is False and rows[0]["errors"]
    assert rows[1]["valid"] is True and rows[1]["status"] == "pending"
    assert rows[1]["entry_type"] == "income"
    assert client.post(f"/api/v1/businesses/{a()}/finance/ledger/import/preview",
                       files={"file": ("x.exe", b"MZ", "application/octet-stream")},
                       headers=H).status_code == 422


def test_import_xlsx_formula_rejected_and_all_business():
    setup()
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Account & Expenses", "Source", "Month", "Amount", "Fizetett",
               "Business"])
    ws.append(["XLSX ads", "Jessence", "Nov-25", -25000, "Paid", "Ledger Beta"])
    ws.append(["Formula row", "Jessence", "Nov-25", "=1+1", "Paid",
               "Ledger Beta"])
    buf = io.BytesIO()
    wb.save(buf)
    preview = client.post(
        "/api/v1/finance/ledger/import/preview",
        files={"file": ("ledger.xlsx", buf.getvalue(),
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet")},
        headers=H)
    assert preview.status_code == 200, preview.text
    rows = preview.json()["rows"]
    assert rows[0]["valid"] and rows[0]["business_id"] == b()
    assert rows[0]["amount_minor"] == 2500000  # numeric cell = major units
    assert rows[1]["valid"] is False
    assert any("formula" in e for e in rows[1]["errors"])

    imported = client.post(
        "/api/v1/finance/ledger/import",
        files={"file": ("ledger.xlsx", buf.getvalue(),
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet")},
        headers=H)
    assert imported.json()["created"] == 1 and imported.json()["errors"] == 1
    found = client.get(f"/api/v1/businesses/{b()}/finance/ledger",
                       params={"search": "XLSX ads"}).json()
    assert found["total"] == 1

    # All-business import without Business column needs a default business.
    no_default = client.post(
        "/api/v1/finance/ledger/import/preview",
        files={"file": ("ledger.csv", EXAMPLE_CSV.encode(), "text/csv")},
        headers=H)
    assert no_default.status_code == 422
    with_default = client.post(
        "/api/v1/finance/ledger/import/preview",
        files={"file": ("ledger.csv", EXAMPLE_CSV.encode(), "text/csv")},
        data={"default_business_id": b()}, headers=H)
    assert with_default.status_code == 200
    assert with_default.json()["rows"][0]["business_id"] == b()


# ------------------------------------------------------- existing endpoints
def test_existing_payment_expense_endpoints_new_fields():
    setup()
    exp = client.post(f"/api/v1/businesses/{b()}/expenses", json={
        "category": "Travel", "title": "Train ticket", "vendor": "MAV",
        "account": "Main", "status": "pending",
        "due_date": "2099-02-01T00:00:00Z", "amount_minor": 15000,
        "currency": "HUF", "expense_date": "2025-11-09T00:00:00Z"}, headers=H)
    assert exp.status_code == 201, exp.text
    assert exp.json()["title"] == "Train ticket"
    assert exp.json()["status"] == "pending" and exp.json()["paid_at"] is None
    patched = client.patch(
        f"/api/v1/businesses/{b()}/expenses/{exp.json()['id']}",
        json={"status": "paid", "account": "Jessence"}, headers=H)
    assert patched.json()["status"] == "paid" and patched.json()["paid_at"]
    assert patched.json()["account"] == "Jessence"

    pay = client.post(f"/api/v1/businesses/{b()}/payments", json={
        "amount_minor": 42000, "currency": "EUR", "method": "bank_transfer",
        "status": "succeeded", "description": "Manual invoice payment",
        "category": "Services", "account": "Main",
        "counterparty": "Client Two"}, headers=H)
    assert pay.status_code == 201, pay.text
    assert pay.json()["category"] == "Services"
    assert pay.json()["account"] == "Main"
    assert client.post(f"/api/v1/businesses/{b()}/expenses", json={
        "category": "Travel", "amount_minor": 100, "currency": "GBP"},
        headers=H).status_code == 422


# ------------------------------------------------------------ bulk save
def _bulk_business(name):
    setup()
    r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _bulk_create(cid, bid, **kw):
    payload = {"client_id": cid, "business_id": bid, "entry_type": "income",
               "date": "2025-12-01", "category": "Services",
               "description": f"Bulk {cid}", "counterparty": "Bulk Client",
               "account": "Main", "amount_minor": 10000, "currency": "EUR",
               "status": "paid", "recurring_interval": "none"}
    payload.update(kw)
    return payload


def _bulk(c, payload):
    return c.post("/api/v1/finance/ledger/bulk", json=payload, headers=H)


def test_bulk_mixed_create_update_delete_and_signs():
    bid = _bulk_business("Bulk Mixed")
    seed = _bulk(client, {"creates": [
        _bulk_create("seed-inc", bid, amount_minor=50000),
        _bulk_create("seed-exp", bid, entry_type="expense",
                     category="Bulk Custom Cat", amount_minor=8000),
        _bulk_create("seed-del", bid, entry_type="expense",
                     category="Office", amount_minor=1000),
    ], "updates": [], "deletes": []})
    assert seed.status_code == 200, seed.text
    by_client = {c["client_id"]: c["item"] for c in seed.json()["created"]}
    assert by_client["seed-inc"]["amount_minor"] == 50000  # income +
    assert by_client["seed-exp"]["amount_minor"] == -8000  # expense -
    assert seed.json()["counts"] == {"created": 3, "updated": 0, "deleted": 0}
    # Custom category create-or-reused like the single ledger endpoint.
    names = [c["name"] for c in client.get(
        f"/api/v1/businesses/{bid}/finance/categories").json()]
    assert "Bulk Custom Cat" in names

    inc, exp, gone = (by_client["seed-inc"], by_client["seed-exp"],
                      by_client["seed-del"])
    r = _bulk(client, {
        "creates": [_bulk_create("new-exp", bid, entry_type="expense",
                                 category="Travel", amount_minor=2500)],
        "updates": [
            {"client_id": "upd-inc", "business_id": bid,
             "record_type": inc["record_type"], "record_id": inc["record_id"],
             "entry_type": "income", "amount_minor": 60000,
             "description": "Bulk seed-inc edited"},
            {"client_id": "upd-exp", "business_id": bid,
             "record_type": exp["record_type"], "record_id": exp["record_id"],
             "status": "pending", "amount_minor": 9000},
        ],
        "deletes": [{"client_id": "del-1", "business_id": bid,
                     "record_type": gone["record_type"],
                     "record_id": gone["record_id"]}],
    })
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["counts"] == {"created": 1, "updated": 2, "deleted": 1}
    assert data["created"][0]["client_id"] == "new-exp"
    assert data["created"][0]["item"]["amount_minor"] == -2500
    updated = {u["client_id"]: u["item"] for u in data["updated"]}
    assert updated["upd-inc"]["amount_minor"] == 60000
    assert updated["upd-inc"]["description"] == "Bulk seed-inc edited"
    assert updated["upd-exp"]["amount_minor"] == -9000
    assert updated["upd-exp"]["status"] == "pending"
    assert data["deleted"] == [{"client_id": "del-1",
                                "record_type": gone["record_type"],
                                "record_id": gone["record_id"]}]
    rows = client.get(f"/api/v1/businesses/{bid}/finance/ledger").json()
    assert rows["total"] == 3
    assert all(i["record_id"] != gone["record_id"] for i in rows["items"])


def test_bulk_atomic_rollback_on_one_invalid_row():
    bid = _bulk_business("Bulk Atomic")
    r = _bulk(client, {"creates": [
        _bulk_create("good", bid),
        _bulk_create("bad-amount", bid, amount_minor=0),
        _bulk_create("bad-currency", bid, currency="GBP"),
        _bulk_create("bad-date", bid, date="not-a-date"),
    ], "updates": [], "deletes": []})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    fields = {(e["client_id"], e["field"]) for e in detail["errors"]}
    assert ("bad-amount", "amount_minor") in fields
    assert ("bad-currency", "currency") in fields
    assert ("bad-date", "date") in fields
    # Nothing applied, not even the valid first row.
    assert client.get(f"/api/v1/businesses/{bid}/finance/ledger") \
        .json()["total"] == 0


def test_bulk_permission_isolation_is_atomic():
    allowed = _bulk_business("Bulk Allowed")
    forbidden = _bulk_business("Bulk Forbidden")
    finance_user = _user_client("bulk-finance@test.hu", allowed, "finance")
    r = _bulk(finance_user, {"creates": [
        _bulk_create("mine", allowed),
        _bulk_create("theirs", forbidden),
    ], "updates": [], "deletes": []})
    assert r.status_code == 403, r.text
    errors = r.json()["detail"]["errors"]
    assert errors == [{"client_id": "theirs", "field": "business_id",
                       "message": "No finance.edit permission for this business"}]
    # The authorized create was not applied either.
    assert client.get(f"/api/v1/businesses/{allowed}/finance/ledger") \
        .json()["total"] == 0
    assert client.get(f"/api/v1/businesses/{forbidden}/finance/ledger") \
        .json()["total"] == 0
    # Record from another business named under the allowed business: not
    # found, and a valid sibling create still rolls back.
    other = _bulk(client, {"creates": [_bulk_create("other-row", forbidden)],
                           "updates": [], "deletes": []}).json()
    other_item = other["created"][0]["item"]
    r = _bulk(finance_user, {
        "creates": [_bulk_create("mine-2", allowed)],
        "updates": [{"client_id": "cross", "business_id": allowed,
                     "record_type": other_item["record_type"],
                     "record_id": other_item["record_id"],
                     "amount_minor": 1}],
        "deletes": []})
    assert r.status_code == 422, r.text
    assert client.get(f"/api/v1/businesses/{allowed}/finance/ledger") \
        .json()["total"] == 0


def test_bulk_automatic_annotation_allowed_core_rejected_atomically():
    bid = _bulk_business("Bulk Automatic")
    from app.models import Payment
    db = _state["SessionLocal"]()
    pay = Payment(business_id=bid, amount_minor=70000, currency="EUR",
                  method="stripe", status="succeeded",
                  paid_at=datetime(2025, 12, 2, tzinfo=timezone.utc),
                  external_id="bulk-auto-1", description="Auto sub payment",
                  source="stripe", category="Subscriptions", account="Stripe")
    db.add(pay)
    db.commit()
    pay_id = pay.id
    db.close()

    # Annotation-only update (with unchanged core values, as a sheet sends).
    r = _bulk(client, {"creates": [], "deletes": [], "updates": [{
        "client_id": "annotate", "business_id": bid, "record_type": "payment",
        "record_id": pay_id, "entry_type": "income", "date": "2025-12-02",
        "category": "Setup fees", "account": "Stripe EU",
        "description": "Annotated auto payment", "amount_minor": 70000,
        "currency": "EUR", "status": "paid", "recurring_interval": "none",
        "method": "stripe"}]})
    assert r.status_code == 200, r.text
    item = r.json()["updated"][0]["item"]
    assert item["category"] == "Setup fees" and item["account"] == "Stripe EU"
    assert item["amount_minor"] == 70000 and item["origin"] == "automatic"

    # Core edit + a valid create + delete attempt: all rejected, no changes.
    r = _bulk(client, {
        "creates": [_bulk_create("sibling", bid)],
        "updates": [{"client_id": "core", "business_id": bid,
                     "record_type": "payment", "record_id": pay_id,
                     "amount_minor": 1}],
        "deletes": []})
    assert r.status_code == 422, r.text
    assert {(e["client_id"], e["field"]) for e in r.json()["detail"]["errors"]} \
        == {("core", "amount_minor")}
    rows = client.get(f"/api/v1/businesses/{bid}/finance/ledger").json()
    assert rows["total"] == 1  # sibling create rolled back
    assert rows["items"][0]["amount_minor"] == 70000
    assert rows["items"][0]["category"] == "Setup fees"

    r = _bulk(client, {"creates": [], "updates": [], "deletes": [{
        "client_id": "del-auto", "business_id": bid,
        "record_type": "payment", "record_id": pay_id}]})
    assert r.status_code == 422, r.text
    # entry_type change is forbidden even for manual rows.
    manual = _bulk(client, {"creates": [_bulk_create("manual", bid)],
                            "updates": [], "deletes": []}).json()
    manual_item = manual["created"][0]["item"]
    r = _bulk(client, {"creates": [], "deletes": [], "updates": [{
        "client_id": "flip", "business_id": bid,
        "record_type": manual_item["record_type"],
        "record_id": manual_item["record_id"], "entry_type": "expense"}]})
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["errors"][0]["field"] == "entry_type"
