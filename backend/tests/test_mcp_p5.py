"""MCP P5 finance/projects tools: catalog, ledger CRUD + automatic
annotation-only, atomic bulk, import execute, subscription MRR
preview, invoice create/send/mark-paid, record-payment idempotency,
categories dual-mode, project template/from-deal, task lifecycle,
time timer rule, booking slug, permission/scope/isolation, disabled
hidden+rejected, chatbot confirm pause, audit. Shared-DB suite: own
users/businesses/data."""
import json, os, tempfile, uuid
from datetime import datetime, timedelta, timezone
os.environ.setdefault(
    "DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault(
    "SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app import mcp_service
from app.db import Base, SessionLocal, engine
from app.main import app
from app.mcp_registry import REGISTRY, get_tool
from app.models import (Business, Contact, ContactBusiness, Deal,
                        Expense, Invoice, McpBusinessSettings,
                        McpCallLog, McpSettings, McpToolSetting,
                        Membership, Payment, Pipeline, PipelineStage,
                        Product, Project, Subscription, Task,
                        TimeEntry, User)
from app.security import create_access_token, hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
_state = {}
NOW = datetime.now(timezone.utc)

# name -> (group, scope, tier)
P5 = {
    "crm_create_ledger_entry": ("finance", "finance.edit", "confirm"),
    "crm_update_ledger_entry": ("finance", "finance.edit", "confirm"),
    "crm_delete_ledger_entry": ("finance", "finance.edit", "confirm"),
    "crm_bulk_ledger": ("finance", "finance.edit", "confirm"),
    "crm_import_ledger": ("finance", "finance.edit", "confirm"),
    "crm_manage_subscription": ("finance", "finance.edit", "confirm"),
    "crm_manage_invoice": ("finance", "finance.edit", "confirm"),
    "crm_record_payment": ("finance", "finance.edit", "confirm"),
    "crm_create_project": ("projects", "projects.edit", "auto"),
    "crm_update_project": ("projects", "projects.edit", "auto"),
    "crm_create_task": ("projects", "projects.edit", "auto"),
    "crm_update_task": ("projects", "projects.edit", "auto"),
    "crm_log_time": ("projects", "projects.edit", "auto"),
    "crm_manage_booking_page": ("projects", "booking.manage",
                                "confirm"),
}
FINANCE = [n for n, v in P5.items() if v[0] == "finance"]


def seed():
    if _state:
        return _state
    suffix = uuid.uuid4().hex[:8]
    db = SessionLocal()
    db.query(McpToolSetting).delete()
    db.query(McpBusinessSettings).delete()
    settings = db.query(McpSettings).filter_by(
        singleton_key="global").first()
    if not settings:
        settings = McpSettings(singleton_key="global")
        db.add(settings)
    settings.enabled = True
    settings.external_enabled = True
    settings.chatbot_enabled = True
    users = {}
    for role in ("owner", "finance", "team", "sales", "viewer"):
        users[role] = User(email=f"p5-{role}-{suffix}@test.hu",
                           name=f"P5 {role}",
                           password_hash=hash_password("Password123!"))
    a = Business(name=f"P5 Alpha {suffix}", slug=f"p5-alpha-{suffix}",
                 timezone="Europe/Budapest", currency="EUR")
    b = Business(name=f"P5 Beta {suffix}", slug=f"p5-beta-{suffix}",
                 currency="EUR")
    db.add_all([*users.values(), a, b]); db.flush()
    db.add_all([
        Membership(user_id=users["owner"].id, business_id=a.id,
                   role="owner"),
        Membership(user_id=users["owner"].id, business_id=b.id,
                   role="owner"),
        Membership(user_id=users["finance"].id, business_id=a.id,
                   role="finance"),
        Membership(user_id=users["team"].id, business_id=a.id,
                   role="team"),
        Membership(user_id=users["sales"].id, business_id=a.id,
                   role="sales"),
        Membership(user_id=users["viewer"].id, business_id=a.id,
                   role="viewer")])
    pipe = Pipeline(business_id=a.id, name=f"Sales {suffix}",
                    is_default=True)
    db.add(pipe); db.flush()
    stage = PipelineStage(business_id=a.id, pipeline_id=pipe.id,
                          name="Demo", sort_order=1, probability=50)
    product = Product(business_id=a.id, name=f"Majlis {suffix}",
                      pricing_model="monthly", price_minor=4000,
                      currency="EUR", vat_rate_bps=0)
    product_yearly = Product(business_id=a.id, name=f"Ummah {suffix}",
                             pricing_model="yearly", price_minor=60000,
                             currency="EUR", vat_rate_bps=0)
    beta_product = Product(business_id=b.id, name="Beta plan",
                           pricing_model="monthly", price_minor=9999,
                           currency="EUR")
    person = Contact(first_name="Yusuf", last_name=suffix,
                     email=f"yusuf-{suffix}@example.hu")
    db.add_all([stage, product, product_yearly, beta_product, person])
    db.flush()
    cb = ContactBusiness(business_id=a.id, contact_id=person.id,
                         email_status="subscribed",
                         lifecycle_stage="customer")
    beta_cb_person = Contact(first_name="Beta", last_name=suffix,
                             email=f"beta-{suffix}@example.hu")
    db.add_all([cb, beta_cb_person]); db.flush()
    beta_cb = ContactBusiness(business_id=b.id,
                              contact_id=beta_cb_person.id,
                              email_status="subscribed")
    deal = Deal(business_id=a.id, pipeline_id=pipe.id,
                stage_id=stage.id, contact_business_id=cb.id,
                title=f"Al-Noor {suffix}", status="won",
                currency="EUR", owner_user_id=users["owner"].id)
    beta_invoice = Invoice(business_id=b.id, number="INV-BETA-1",
                           status="sent", currency="EUR",
                           total_minor=5000, subtotal_minor=5000,
                           issue_date=NOW)
    beta_project = Project(business_id=b.id, name="Beta project")
    db.add_all([beta_cb, deal, beta_invoice, beta_project])
    db.flush()
    _state.update(
        suffix=suffix, a=a.id, b=b.id, pipe=pipe.id, stage=stage.id,
        product=product.id, product_yearly=product_yearly.id,
        beta_product=beta_product.id, cb=cb.id, beta_cb=beta_cb.id,
        deal=deal.id, beta_invoice=beta_invoice.id,
        beta_project=beta_project.id,
        **{f"{r}_id": u.id for r, u in users.items()},
        **{f"{r}_token": create_access_token(u.id)
           for r, u in users.items()})
    owner_email, a_id = users["owner"].email, a.id
    db.commit(); db.close()
    client = TestClient(app)
    r = client.post("/api/v1/auth/login",
                    json={"email": owner_email,
                          "password": "Password123!"})
    assert r.status_code == 200, r.text
    _state["owner_client"] = client
    for label, scopes in (
            ("key_finance", ["crm:finance.edit"]),
            ("key_finance_view", ["crm:finance.view"]),
            ("key_projects", ["crm:projects.edit"])):
        r = client.post(f"/api/v1/businesses/{a_id}/api-keys",
                        json={"name": f"p5 {label}", "scopes": scopes},
                        headers=H)
        assert r.status_code == 201, r.text
        _state[label] = r.json()["api_key"]
    return _state


def rpc(method, params=None, token=None, key=None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return TestClient(app).post(
        "/mcp", headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": method,
              "params": params or {}})


def call(name, args=None, token=None, key=None):
    s = seed()
    mcp_service._rate_hits.clear()
    return rpc("tools/call", {"name": name, "arguments": args or {}},
               token=token or (None if key else s["owner_token"]),
               key=key)


def ok(name, args=None, **kw):
    r = call(name, args, **kw)
    assert r.status_code == 200, (name, r.text)
    return r.json()["result"]["structuredContent"]


def err(name, args=None, **kw):
    r = call(name, args, **kw)
    assert r.status_code != 200, (name, r.text)
    return r.json()["error"]["data"]["code"]


def confirm(name, args, **kw):
    first = ok(name, args, **kw)
    assert first["confirmation_required"] is True, (name, first)
    assert first["preview"], (name, first)
    done = ok(name, {**args,
                     "confirmation_token": first["confirmation_token"]},
              **kw)
    return done, first


def tool_names(token=None, key=None):
    s = seed()
    r = rpc("tools/list", token=token or (None if key
                                          else s["owner_token"]),
            key=key)
    assert r.status_code == 200, r.text
    return [t["name"] for t in r.json()["result"]["tools"]]


def counts():
    db = SessionLocal()
    out = (db.query(Payment).count(), db.query(Expense).count())
    db.close()
    return out


def make_invoice(amount=4000, **extra):
    s = seed()
    done, _ = confirm("crm_manage_invoice", {
        "business_id": s["a"], "action": "create",
        "contact_business_id": s["cb"], "currency": "EUR",
        "line_items": [{"name": f"Service {uuid.uuid4().hex[:6]}",
                        "quantity": 1, "unit_price_minor": amount}],
        **extra})
    return done["invoice"]


def test_catalog_metadata():
    seed()
    assert len(REGISTRY) == 124  # 91 through P4 + 14 P5 + 13 P6 + 1 won-paid + 5 smart-links
    for name, (group, scope, tier) in P5.items():
        tool = get_tool(name)
        assert tool is not None, name
        assert (tool.group, tool.scope, tool.read_write) == \
            (group, scope, "write"), name
        assert tool.approval_tier == tier, name
        assert tool.tier_floor == tier, name  # confirm floors hold
        assert tool.default_enabled is True, name
        assert tool.preview_handler is not None, name
    for name in FINANCE:  # money writes: idempotency required
        assert get_tool(name).require_idempotency is True, name
    assert get_tool("crm_bulk_ledger").rate_limit_per_minute == 2
    assert get_tool("crm_import_ledger").rate_limit_per_minute == 2
    cats = get_tool("crm_finance_categories")
    assert cats.write_actions == ("create", "update", "delete")
    assert cats.write_scope == "finance.edit"
    assert cats.write_tier_floor == "confirm"
    # P1 reads still there, not duplicated.
    for name in ("crm_search_ledger", "crm_list_subscriptions",
                 "crm_list_invoices", "crm_list_projects",
                 "crm_search_tasks", "crm_calendar",
                 "crm_list_bookings", "crm_import_ledger_preview"):
        assert get_tool(name) is not None, name


def test_listing_by_role_scope_and_disabled():
    s = seed()
    owner_tools = tool_names()
    assert set(P5) <= set(owner_tools)
    finance_tools = tool_names(token=s["finance_token"])
    assert set(FINANCE) <= set(finance_tools)
    assert "crm_create_task" not in finance_tools  # projects.view only
    team_tools = tool_names(token=s["team_token"])
    assert {"crm_create_project", "crm_create_task",
            "crm_log_time"} <= set(team_tools)
    assert not (set(FINANCE) & set(team_tools))
    sales_tools = tool_names(token=s["sales_token"])
    assert "crm_manage_booking_page" in sales_tools
    assert "crm_create_task" not in sales_tools  # projects.view only
    assert not (set(FINANCE) & set(sales_tools))
    assert set(FINANCE) <= set(tool_names(key=s["key_finance"]))
    assert not (set(FINANCE)
                & set(tool_names(key=s["key_finance_view"])))
    assert "crm_create_task" in tool_names(key=s["key_projects"])
    assert "crm_record_payment" not in tool_names(
        key=s["key_projects"])
    r = s["owner_client"].patch(
        "/api/v1/mcp/tools",
        json={"tool_name": "crm_record_payment", "enabled": False},
        headers=H)
    assert r.status_code == 200, r.text
    try:
        assert "crm_record_payment" not in tool_names()
        assert err("crm_record_payment",
                   {"business_id": s["a"],
                    "amount_minor": 100}) == "tool_disabled"
    finally:
        s["owner_client"].patch(
            "/api/v1/mcp/tools",
            json={"tool_name": "crm_record_payment", "enabled": None},
            headers=H)
    assert "crm_record_payment" in tool_names()


def test_ledger_create_update_delete_and_float_rejection():
    s = seed()
    before = counts()
    args = {"business_id": s["a"], "entry_type": "expense",
            "date": NOW.date().isoformat(),
            "category": "Hosting/Software",
            "description": f"Pi hosting {s['suffix']}",
            "amount_minor": 25000, "currency": "EUR",
            "status": "paid"}
    dry = ok("crm_create_ledger_entry", {**args, "dry_run": True})
    assert dry["dry_run"] is True
    assert dry["preview"]["signed_amount_minor"] == -25000
    assert counts() == before  # dry-run zero side effects
    done, first = confirm("crm_create_ledger_entry", args)
    assert first["preview"]["item"]["amount_minor"] == -25000
    assert done["item"]["entry_type"] == "expense"
    assert done["idempotency_key"]  # server generated + echoed
    record_id = done["item"]["record_id"]
    # Idempotent replay: same key + payload, no duplicate expense.
    replay = ok("crm_create_ledger_entry",
                {**args, "idempotency_key": done["idempotency_key"]})
    assert replay["idempotent_replay"] is True
    assert counts()[1] == before[1] + 1
    # Money never float / string.
    for bad_amount in (25.5, 25000.0, "25000", True):
        assert err("crm_create_ledger_entry",
                   {**args, "amount_minor": bad_amount}) == \
            "validation_failed"
    # Update amount + category.
    upd, first = confirm("crm_update_ledger_entry", {
        "business_id": s["a"], "record_type": "expense",
        "record_id": record_id, "amount_minor": 26000,
        "category": "Hosting/Software"})
    assert first["preview"]["before"]["amount_minor"] == -25000
    assert upd["item"]["amount_minor"] == -26000
    # entry_type immutable.
    assert err("crm_update_ledger_entry", {
        "business_id": s["a"], "record_type": "expense",
        "record_id": record_id,
        "entry_type": "income"}) == "validation_failed"
    # Delete (soft) confirm.
    deleted, _ = confirm("crm_delete_ledger_entry", {
        "business_id": s["a"], "record_type": "expense",
        "record_id": record_id})
    assert deleted["deleted"] is True
    db = SessionLocal()
    assert db.get(Expense, record_id).deleted_at is not None
    db.close()


def test_automatic_payment_annotation_only():
    s = seed()
    invoice = make_invoice(4000)
    paid, _ = confirm("crm_record_payment", {
        "business_id": s["a"], "invoice_id": invoice["id"],
        "amount_minor": 4000, "currency": "EUR",
        "method": "bank_transfer"})
    payment_id = paid["payment"]["id"]
    assert paid["invoice"]["status"] == "paid"
    assert paid["balance_minor"] == 0
    # Core edit rejected at preview (no token issued).
    assert err("crm_update_ledger_entry", {
        "business_id": s["a"], "record_type": "payment",
        "record_id": payment_id,
        "amount_minor": 1}) == "validation_failed"
    # Annotation allowed.
    upd, first = confirm("crm_update_ledger_entry", {
        "business_id": s["a"], "record_type": "payment",
        "record_id": payment_id, "category": "Services",
        "account": "Main bank"})
    assert upd["annotation_only"] is True
    assert upd["item"]["category"] == "Services"
    assert upd["item"]["amount_minor"] == 4000
    # Delete automatic rejected.
    assert err("crm_delete_ledger_entry", {
        "business_id": s["a"], "record_type": "payment",
        "record_id": payment_id}) == "validation_failed"


def test_bulk_ledger_atomic_and_dry_run():
    s = seed()
    before = counts()
    bad = {"business_id": s["a"], "creates": [
        {"client_id": "c1", "entry_type": "income",
         "date": NOW.date().isoformat(), "description": "Bulk in",
         "amount_minor": 1000, "currency": "EUR"},
        {"client_id": "c2", "entry_type": "expense",
         "date": NOW.date().isoformat(), "description": "Bulk bad",
         "amount_minor": -5, "currency": "EUR"}]}
    r = call("crm_bulk_ledger", bad)
    assert r.status_code != 200
    data = r.json()["error"]["data"]
    assert data["code"] == "validation_failed"
    assert data["errors"], data
    assert counts() == before  # atomic: nothing applied
    good = {"business_id": s["a"], "creates": [
        {"client_id": "c1", "entry_type": "income",
         "date": NOW.date().isoformat(),
         "description": f"Bulk in {s['suffix']}",
         "amount_minor": 1000, "currency": "EUR"},
        {"client_id": "c2", "entry_type": "expense",
         "date": NOW.date().isoformat(),
         "description": f"Bulk out {s['suffix']}",
         "amount_minor": 300, "currency": "EUR"}]}
    dry = ok("crm_bulk_ledger", {**good, "dry_run": True})
    assert dry["preview"]["counts"] == {"created": 2, "updated": 0,
                                        "deleted": 0}
    assert dry["preview"]["signed_totals_by_currency"] == {"EUR": 700}
    assert counts() == before
    done, _ = confirm("crm_bulk_ledger", good)
    assert done["counts"]["created"] == 2
    assert done["signed_totals_by_currency"] == {"EUR": 700}
    # Cross-business op rejected, nothing applied.
    before = counts()
    assert err("crm_bulk_ledger", {
        "business_id": s["a"], "creates": [
            {"client_id": "x", "business_id": s["b"],
             "entry_type": "income", "date": NOW.date().isoformat(),
             "amount_minor": 100, "currency": "EUR"}]}) == \
        "validation_failed"
    assert counts() == before


def test_import_ledger_execute_and_dedupe():
    s = seed()
    tag = uuid.uuid4().hex[:6]
    csv = ("Date,Description,Amount,Currency,Type,Category\n"
           f"{NOW.date().isoformat()},Import hosting {tag},-25.00,"
           "EUR,expense,Hosting/Software\n"
           f"{NOW.date().isoformat()},Import income {tag},40.00,"
           "EUR,income,Subscriptions\n")
    args = {"business_id": s["a"], "filename": "ledger.csv",
            "content_text": csv}
    preview = ok("crm_import_ledger_preview", args)
    assert preview["summary"]["valid"] == 2
    before = counts()
    done, first = confirm("crm_import_ledger", args)
    assert first["preview"]["would_create"] == 2
    assert done["created"] == 2 and done["errors"] == 0
    after = counts()
    assert after == (before[0] + 1, before[1] + 1)
    # Replay with echoed key: stored response, no new rows.
    replay = ok("crm_import_ledger",
                {**args, "idempotency_key": done["idempotency_key"]})
    assert replay["idempotent_replay"] is True
    assert counts() == after
    # Fresh import of same file: duplicates skipped.
    again, first = confirm("crm_import_ledger", args)
    assert first["preview"]["would_create"] == 0
    assert again["created"] == 0 and again["skipped"] == 2
    assert counts() == after


def test_subscription_lifecycle_and_mrr_preview():
    s = seed()
    done, first = confirm("crm_manage_subscription", {
        "business_id": s["a"], "action": "create",
        "product_id": s["product"],
        "contact_business_id": s["cb"]})
    assert first["preview"]["mrr_after_minor"] == 4000
    sub = done["subscription"]
    assert sub["status"] == "active" and sub["mrr_minor"] == 4000
    assert "external_subscription_id" not in sub
    sub_id = sub["id"]
    # Change plan to yearly 60000 -> MRR 5000, delta +1000 exact.
    changed, first = confirm("crm_manage_subscription", {
        "business_id": s["a"], "action": "change_plan",
        "subscription_id": sub_id,
        "product_id": s["product_yearly"]})
    assert first["preview"]["mrr_before_minor"] == 4000
    assert first["preview"]["mrr_after_minor"] == 5000
    assert first["preview"]["mrr_delta_minor"] == 1000
    assert changed["subscription"]["interval"] == "yearly"
    assert changed["subscription"]["unit_price_minor"] == 60000
    # Pause -> MRR 0; resume -> back.
    paused, first = confirm("crm_manage_subscription", {
        "business_id": s["a"], "action": "pause",
        "subscription_id": sub_id})
    assert first["preview"]["mrr_after_minor"] == 0
    assert paused["subscription"]["status"] == "paused"
    resumed, _ = confirm("crm_manage_subscription", {
        "business_id": s["a"], "action": "resume",
        "subscription_id": sub_id})
    assert resumed["subscription"]["status"] == "active"
    assert resumed["mrr_after_minor"] == 5000
    # Cancel at period end keeps MRR; then hard cancel drops it.
    scheduled, first = confirm("crm_manage_subscription", {
        "business_id": s["a"], "action": "cancel",
        "subscription_id": sub_id, "at_period_end": True,
        "reason": "budget"})
    assert first["preview"]["mrr_after_minor"] == 5000
    assert scheduled["subscription"]["cancel_at_period_end"] is True
    cancelled, first = confirm("crm_manage_subscription", {
        "business_id": s["a"], "action": "cancel",
        "subscription_id": sub_id, "reason": "budget"})
    assert first["preview"]["mrr_delta_minor"] == -5000
    assert cancelled["subscription"]["status"] == "cancelled"
    # Cross-business product rejected.
    assert err("crm_manage_subscription", {
        "business_id": s["a"], "action": "create",
        "product_id": s["beta_product"]}) == "not_found"
    # Trial: MRR 0.
    trial, first = confirm("crm_manage_subscription", {
        "business_id": s["a"], "action": "create",
        "name": f"Trial {s['suffix']}", "interval": "monthly",
        "unit_price_minor": 3000, "currency": "EUR",
        "trial_days": 14})
    assert first["preview"]["mrr_after_minor"] == 0
    assert trial["subscription"]["status"] == "trial"


def test_invoice_create_send_mark_paid_void():
    s = seed()
    done, first = confirm("crm_manage_invoice", {
        "business_id": s["a"], "action": "create",
        "contact_business_id": s["cb"], "currency": "EUR",
        "line_items": [
            {"product_id": s["product"], "quantity": 2},
            {"name": "Setup", "quantity": 1,
             "unit_price_minor": 10000, "vat_rate_bps": 2700}]})
    # 2*4000 + 10000*1.27 = 8000 + 12700
    assert first["preview"]["total_minor"] == 20700
    invoice = done["invoice"]
    assert invoice["status"] == "draft"
    assert invoice["balance_minor"] == 20700
    assert "notes" not in invoice
    sent, first = confirm("crm_manage_invoice", {
        "business_id": s["a"], "action": "send",
        "invoice_id": invoice["id"]})
    assert first["preview"]["email_delivery"] == \
        "not_sent_by_this_tool"
    assert sent["invoice"]["status"] == "sent"
    # Partial mark_paid, then full.
    partial, first = confirm("crm_manage_invoice", {
        "business_id": s["a"], "action": "mark_paid",
        "invoice_id": invoice["id"], "amount_minor": 700,
        "method": "cash"})
    assert first["preview"]["balance_after_minor"] == 20000
    assert partial["invoice"]["status"] == "partially_paid"
    full, _ = confirm("crm_manage_invoice", {
        "business_id": s["a"], "action": "mark_paid",
        "invoice_id": invoice["id"]})
    assert full["invoice"]["status"] == "paid"
    assert full["balance_minor"] == 0
    assert full["payment"]["amount_minor"] == 20000
    # No balance left; void with payments rejected.
    assert err("crm_manage_invoice", {
        "business_id": s["a"], "action": "mark_paid",
        "invoice_id": invoice["id"]}) == "validation_failed"
    assert err("crm_manage_invoice", {
        "business_id": s["a"], "action": "void",
        "invoice_id": invoice["id"]}) == "validation_failed"
    # Draft update + void.
    draft = make_invoice(1000)
    upd, _ = confirm("crm_manage_invoice", {
        "business_id": s["a"], "action": "update",
        "invoice_id": draft["id"],
        "line_items": [{"name": "Revised", "quantity": 1,
                        "unit_price_minor": 1500}]})
    assert upd["invoice"]["total_minor"] == 1500
    voided, _ = confirm("crm_manage_invoice", {
        "business_id": s["a"], "action": "void",
        "invoice_id": draft["id"]})
    assert voided["invoice"]["status"] == "void"
    # Cross-business invoice not found.
    assert err("crm_manage_invoice", {
        "business_id": s["a"], "action": "send",
        "invoice_id": s["beta_invoice"]}) == "not_found"
    assert err("crm_record_payment", {
        "business_id": s["a"], "invoice_id": s["beta_invoice"],
        "amount_minor": 100, "currency": "EUR"}) == "not_found"


def test_record_payment_idempotent_and_revenue_once():
    s = seed()
    invoice = make_invoice(4000)
    args = {"business_id": s["a"], "invoice_id": invoice["id"],
            "amount_minor": 4000, "currency": "EUR",
            "method": "bank_transfer",
            "external_id": f"ext-{uuid.uuid4().hex[:8]}"}
    done, _ = confirm("crm_record_payment", args)
    assert done["created"] is True
    # Replay same idempotency key.
    replay = ok("crm_record_payment",
                {**args, "idempotency_key": done["idempotency_key"]})
    assert replay["idempotent_replay"] is True
    # Replay same external_id with a fresh key: existing payment.
    again, first = confirm("crm_record_payment", args)
    assert first["preview"]["already_recorded"] is True
    assert again["already_recorded"] is True
    assert again["payment"]["id"] == done["payment"]["id"]
    db = SessionLocal()
    payments = db.query(Payment).filter_by(
        invoice_id=invoice["id"], status="succeeded").all()
    assert len(payments) == 1  # revenue counted once
    assert db.get(Invoice, invoice["id"]).amount_paid_minor == 4000
    db.close()
    # Overpayment + currency mismatch rejected.
    invoice2 = make_invoice(1000)
    assert err("crm_record_payment", {
        "business_id": s["a"], "invoice_id": invoice2["id"],
        "amount_minor": 1001, "currency": "EUR"}) == \
        "validation_failed"
    assert err("crm_record_payment", {
        "business_id": s["a"], "invoice_id": invoice2["id"],
        "amount_minor": 100, "currency": "USD"}) == \
        "validation_failed"
    # Failed subscription payment -> past_due; recovery -> active.
    sub_done, _ = confirm("crm_manage_subscription", {
        "business_id": s["a"], "action": "create",
        "name": f"Dunning {s['suffix']}", "interval": "monthly",
        "unit_price_minor": 2000, "currency": "EUR"})
    sub_id = sub_done["subscription"]["id"]
    failed, _ = confirm("crm_record_payment", {
        "business_id": s["a"], "subscription_id": sub_id,
        "amount_minor": 2000, "currency": "EUR",
        "status": "failed", "method": "card"})
    assert failed["subscription_status"] == "past_due"
    recovered, _ = confirm("crm_record_payment", {
        "business_id": s["a"], "subscription_id": sub_id,
        "amount_minor": 2000, "currency": "EUR",
        "status": "succeeded", "method": "card"})
    assert recovered["subscription_status"] == "active"


def test_finance_categories_dual_mode():
    s = seed()
    name = f"3D-printing {s['suffix']}"
    # Read side (finance.view key) lists; write denied for that key.
    listed = ok("crm_finance_categories", {"business_id": s["a"]},
                key=s["key_finance_view"])
    assert "items" in listed
    assert err("crm_finance_categories", {
        "business_id": s["a"], "action": "create", "name": name,
        "kind": "expense"}, key=s["key_finance_view"]) == \
        "forbidden_scope"
    created, first = confirm("crm_finance_categories", {
        "business_id": s["a"], "action": "create", "name": name,
        "kind": "expense"})
    assert created["created"] is True
    cat_id = created["id"]
    # Duplicate rejected.
    assert err("crm_finance_categories", {
        "business_id": s["a"], "action": "create", "name": name,
        "kind": "expense"}) == "validation_failed"
    renamed, _ = confirm("crm_finance_categories", {
        "business_id": s["a"], "action": "update",
        "category_id": cat_id, "name": name + " v2"})
    assert renamed["name"] == name + " v2"
    deleted, _ = confirm("crm_finance_categories", {
        "business_id": s["a"], "action": "delete",
        "category_id": cat_id})
    assert deleted["deleted"] is True


def test_project_template_from_deal_and_update():
    s = seed()
    blank = ok("crm_create_project", {
        "business_id": s["a"], "name": f"Blank {s['suffix']}",
        "contact_business_id": s["cb"],
        "member_user_ids": [s["team_id"]],
        "budget_minutes": 600, "budget_amount_minor": 100000,
        "hourly_rate_minor": 5000, "currency": "EUR"})
    project = blank["project"]
    assert project["finance_access"] is True
    assert project["budget_amount_minor"] == 100000
    assert len(project["stages"]) == 4
    assert {m["user_id"] for m in project["members"]} >= \
        {s["owner_id"], s["team_id"]}
    # Team (no finance.view): money stripped, setting money denied.
    team_view = ok("crm_update_project", {
        "business_id": s["a"], "project_id": project["id"],
        "status": "active"}, token=s["team_token"])
    assert team_view["project"]["finance_access"] is False
    assert "budget_amount_minor" not in team_view["project"]
    assert err("crm_update_project", {
        "business_id": s["a"], "project_id": project["id"],
        "hourly_rate_minor": 1}, token=s["team_token"]) == \
        "forbidden_permission"
    upd = ok("crm_update_project", {
        "business_id": s["a"], "project_id": project["id"],
        "status": "on_hold", "due_at": (NOW + timedelta(days=30))
        .isoformat()})
    assert upd["project"]["status"] == "on_hold"
    # Template instantiate.
    templ = ok("crm_create_project", {
        "business_id": s["a"],
        "template_key": "khutbif_mosque_onboarding",
        "name": f"Onboarding {s['suffix']}",
        "contact_business_id": s["cb"]})
    assert templ["template_key"] == "khutbif_mosque_onboarding"
    assert templ["project"]["task_total"] > 0
    # From won deal; duplicate rejected.
    from_deal = ok("crm_create_project", {
        "business_id": s["a"], "from_deal": True,
        "deal_id": s["deal"]})
    assert from_deal["project"]["deal_id"] == s["deal"]
    assert err("crm_create_project", {
        "business_id": s["a"], "from_deal": True,
        "deal_id": s["deal"]}) == "validation_failed"
    # Cross-business project / links.
    assert err("crm_update_project", {
        "business_id": s["a"], "project_id": s["beta_project"],
        "status": "done"}) == "not_found"
    assert err("crm_create_project", {
        "business_id": s["a"], "name": "Bad link",
        "contact_business_id": s["beta_cb"]}) == "validation_failed"


def test_task_lifecycle_calendar_and_assign():
    s = seed()
    project = ok("crm_create_project", {
        "business_id": s["a"],
        "name": f"Tasks {s['suffix']}"})["project"]
    due = NOW + timedelta(days=1)
    task = ok("crm_create_task", {
        "business_id": s["a"], "title": f"Call Yusuf {s['suffix']}",
        "project_id": project["id"],
        "contact_business_id": s["cb"],
        "assignee_ids": [s["team_id"]],
        "due_at": due.isoformat(), "priority": "high",
        "checklist": ["Prepare demo", "Send summary"],
        "recurring_rule": {"freq": "weekly", "interval": 1}})["task"]
    assert task["checklist_total"] == 2
    assert task["assignees"][0]["user_id"] == s["team_id"]
    # Calendar event = task with due_at.
    cal = ok("crm_calendar", {
        "business_id": s["a"],
        "date_from": NOW.isoformat(),
        "date_to": (NOW + timedelta(days=7)).isoformat()})
    assert any(e["id"] == f"task:{task['id']}" for e in cal["items"])
    # Assign + comment + checklist via update actions.
    assigned = ok("crm_update_task", {
        "business_id": s["a"], "task_id": task["id"],
        "action": "assign",
        "assignee_ids": [s["team_id"], s["owner_id"]]})
    assert len(assigned["task"]["assignees"]) == 2
    commented = ok("crm_update_task", {
        "business_id": s["a"], "task_id": task["id"],
        "action": "comment", "comment": "Demo booked",
        "mentioned_user_ids": [s["team_id"]]})
    assert commented["comment"]["mentioned_user_ids"] == [s["team_id"]]
    assert "comments" not in commented["task"]
    # Complete: recurring spawns next once; completing again no dup.
    done = ok("crm_update_task", {
        "business_id": s["a"], "task_id": task["id"],
        "action": "complete"})
    assert done["task"]["status"] == "done"
    spawned_id = done["recurring_spawned_task_id"]
    assert spawned_id
    again = ok("crm_update_task", {
        "business_id": s["a"], "task_id": task["id"],
        "action": "complete"})
    assert again["recurring_spawned_task_id"] is None
    db = SessionLocal()
    spawned = db.get(Task, spawned_id)
    assert spawned.status == "open"
    assert spawned.due_at is not None
    db.close()
    # Move spawned into done stage completes it.
    done_stage = [st for st in project["stages"]
                  if st["is_done"]][0]
    moved = ok("crm_update_task", {
        "business_id": s["a"], "task_id": spawned_id,
        "action": "move", "stage_id": done_stage["id"]})
    assert moved["task"]["status"] == "done"
    # Cross-business / non-member assignee rejected.
    assert err("crm_create_task", {
        "business_id": s["a"], "title": "Bad",
        "project_id": s["beta_project"]}) == "validation_failed"
    assert err("crm_create_task", {
        "business_id": s["a"], "title": "Bad assignee",
        "assignee_ids": [str(uuid.uuid4())]}) == "validation_failed"


def test_log_time_and_timer_rule():
    s = seed()
    project = ok("crm_create_project", {
        "business_id": s["a"], "name": f"Time {s['suffix']}",
        "hourly_rate_minor": 6000, "cost_rate_minor": 3000,
        "currency": "EUR"})["project"]
    entry = ok("crm_log_time", {
        "business_id": s["a"], "project_id": project["id"],
        "minutes": 120, "billable": True})
    assert entry["time_entry"]["duration_seconds"] == 7200
    assert entry["time_entry"]["hourly_rate_minor"] == 6000
    # Team logs time; rates stripped, setting rates denied.
    team_entry = ok("crm_log_time", {
        "business_id": s["a"], "project_id": project["id"],
        "minutes": 30}, token=s["team_token"])
    assert "hourly_rate_minor" not in team_entry["time_entry"]
    assert err("crm_log_time", {
        "business_id": s["a"], "project_id": project["id"],
        "minutes": 30, "hourly_rate_minor": 1},
        token=s["team_token"]) == "forbidden_permission"
    # Timer: one running per user.
    started = ok("crm_log_time", {
        "business_id": s["a"], "action": "start_timer",
        "project_id": project["id"]})
    assert started["time_entry"]["is_running"] is True
    assert err("crm_log_time", {
        "business_id": s["a"], "action": "start_timer",
        "project_id": project["id"]}) == "validation_failed"
    stopped = ok("crm_log_time", {
        "business_id": s["a"], "action": "stop_timer"})
    assert stopped["time_entry"]["is_running"] is False
    assert stopped["time_entry"]["duration_seconds"] >= 1
    assert err("crm_log_time", {
        "business_id": s["a"], "action": "stop_timer"}) == "not_found"
    # Invalid manual entry.
    assert err("crm_log_time", {
        "business_id": s["a"], "project_id": project["id"]}) == \
        "validation_failed"


def test_booking_page_create_update_slug_delete():
    s = seed()
    slug = f"demo-{s['suffix']}"
    args = {"business_id": s["a"], "action": "create",
            "title": "Demo call", "slug": slug,
            "duration_minutes": 30, "buffer_minutes": 10,
            "timezone": "Europe/Budapest",
            "availability": [{"weekday": 0, "start": "09:00",
                              "end": "17:00"}],
            "pipeline_id": s["pipe"], "stage_id": s["stage"]}
    done, first = confirm("crm_manage_booking_page", args)
    assert first["preview"]["url"] == f"/book/{slug}"
    page = done["booking_page"]
    assert page["slug"] == slug and page["is_active"] is True
    # Slug conflict (global).
    assert err("crm_manage_booking_page", args) == \
        "validation_failed"
    # Update duration; slug change warns in preview.
    upd, first = confirm("crm_manage_booking_page", {
        "business_id": s["a"], "action": "update",
        "booking_page_id": page["id"], "duration_minutes": 45,
        "slug": slug + "-2"})
    assert first["preview"]["slug_changed"] is True
    assert "old public link" in first["preview"]["note"]
    assert upd["booking_page"]["duration_minutes"] == 45
    # Invalid timezone / availability / cross-business pipeline.
    assert err("crm_manage_booking_page", {
        **args, "slug": slug + "-3",
        "timezone": "Mars/Olympus"}) == "validation_failed"
    assert err("crm_manage_booking_page", {
        **args, "slug": slug + "-4",
        "availability": [{"weekday": 9, "start": "09:00",
                          "end": "10:00"}]}) == "validation_failed"
    # Delete soft.
    deleted, _ = confirm("crm_manage_booking_page", {
        "business_id": s["a"], "action": "delete",
        "booking_page_id": page["id"]})
    assert deleted["deleted"] is True
    listed = ok("crm_list_bookings", {"business_id": s["a"]})
    assert all(p["id"] != page["id"]
               for p in listed["booking_pages"])


def test_permission_scope_isolation():
    s = seed()
    # Sales: no finance.edit, no projects.edit.
    assert err("crm_create_ledger_entry", {
        "business_id": s["a"], "entry_type": "income",
        "date": NOW.date().isoformat(), "amount_minor": 100},
        token=s["sales_token"]) == "forbidden_permission"
    assert err("crm_create_task", {
        "business_id": s["a"], "title": "Nope"},
        token=s["sales_token"]) == "forbidden_permission"
    # Finance role: finance yes, projects no.
    assert err("crm_create_task", {
        "business_id": s["a"], "title": "Nope"},
        token=s["finance_token"]) == "forbidden_permission"
    # API key scope: finance.view cannot write; bound business only.
    assert err("crm_record_payment", {
        "business_id": s["a"], "amount_minor": 100},
        key=s["key_finance_view"]) == "forbidden_scope"
    assert err("crm_create_ledger_entry", {
        "business_id": s["b"], "entry_type": "income",
        "date": NOW.date().isoformat(), "amount_minor": 100},
        key=s["key_finance"]) == "business_mismatch"
    # "all" rejected for writes (owner in two businesses).
    assert err("crm_create_ledger_entry", {
        "business_id": "all", "entry_type": "income",
        "date": NOW.date().isoformat(), "amount_minor": 100}) == \
        "validation_failed"
    # Cross-business refs.
    assert err("crm_manage_subscription", {
        "business_id": s["a"], "action": "create",
        "name": "X", "interval": "monthly", "unit_price_minor": 100,
        "contact_business_id": s["beta_cb"]}) == "not_found"
    assert err("crm_create_ledger_entry", {
        "business_id": s["a"], "entry_type": "expense",
        "date": NOW.date().isoformat(), "amount_minor": 100,
        "project_id": s["beta_project"]}) == "not_found"


def test_chatbot_shares_registry_and_confirm_pause():
    s = seed()
    from app.chat_service import offered_tools
    db = SessionLocal()
    owner = db.get(User, s["owner_id"])
    caller = mcp_service.user_caller(db, owner, source="chatbot",
                                     business_id=s["a"])
    offered = [t.name for t in offered_tools(db, caller)]
    assert set(P5) <= set(offered)
    before = db.query(Expense).filter_by(business_id=s["a"]).count()
    try:
        mcp_service.execute_tool(db, caller, "crm_create_ledger_entry", {
            "business_id": s["a"], "entry_type": "expense",
            "date": NOW.date().isoformat(), "amount_minor": 12345,
            "currency": "EUR",
            "description": f"Chatbot {s['suffix']}"})
        raise AssertionError("expected PendingConfirmation")
    except mcp_service.PendingConfirmation as pending:
        assert pending.tier == "confirm"
        assert pending.preview["signed_amount_minor"] == -12345
    db.commit()
    assert db.query(Expense).filter_by(
        business_id=s["a"]).count() == before
    result = mcp_service.execute_tool(
        db, caller, "crm_create_ledger_entry", {
            "business_id": s["a"], "entry_type": "expense",
            "date": NOW.date().isoformat(), "amount_minor": 12345,
            "currency": "EUR",
            "description": f"Chatbot {s['suffix']}"}, confirmed=True)
    assert result["item"]["amount_minor"] == -12345
    db.commit(); db.close()


def test_audit_and_money_types():
    s = seed()
    invoice = make_invoice(2500)
    done, _ = confirm("crm_record_payment", {
        "business_id": s["a"], "invoice_id": invoice["id"],
        "amount_minor": 2500, "currency": "EUR"})
    # No float anywhere in the money response.
    def walk(value):
        if isinstance(value, float):
            raise AssertionError(f"float in response: {value}")
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        if isinstance(value, list):
            for v in value:
                walk(v)
    walk(done)
    db = SessionLocal()
    logs = db.query(McpCallLog).filter(
        McpCallLog.tool_name.in_(list(P5))).order_by(
        McpCallLog.created_at.desc()).limit(30).all()
    assert logs
    blob = json.dumps([log.args_summary for log in logs])
    assert "Password123" not in blob
    db.close()
