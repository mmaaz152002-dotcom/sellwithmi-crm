"""MCP Won-deal Paid (2027-01-02): crm_mark_deal_won payment_* args,
crm_set_deal_payment_status (confirm, deals.edit), payment_status
filter on crm_search_deals, and payment reversal when a deal leaves
Won via MCP move/lost. Money moves through app/deal_payments.py, so a
paid MCP call creates the same real Payment/subscription as REST.
Shared-DB suite pattern: own users/businesses, MCP settings reset."""
import os, tempfile, uuid
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix="-mcpwonpaid.db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app import mcp_service
from app.db import Base, SessionLocal, engine
from app.main import app
from app.mcp_registry import REGISTRY, get_tool
from app.models import (Business, Deal, McpBusinessSettings, McpSettings,
                        McpToolSetting, Membership, Payment, Pipeline,
                        PipelineStage, Subscription, User)
from app.security import create_access_token, hash_password

Base.metadata.create_all(engine)
_state = {}
# Monthly 50.00 + setup 100.00 + one-time 200.00 => due 350.00 EUR.
DUE = 35000
ITEMS = [
    {"name": "Majlis Monthly", "quantity": 1, "unit_price_minor": 5000,
     "interval": "monthly", "setup_fee_minor": 10000},
    {"name": "Display install", "quantity": 1,
     "unit_price_minor": 20000, "interval": "one_time"}]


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
    owner = User(email=f"wonpaid-owner-{suffix}@test.hu", name="WP Owner",
                 password_hash=hash_password("Password123!"))
    viewer = User(email=f"wonpaid-viewer-{suffix}@test.hu",
                  name="WP Viewer",
                  password_hash=hash_password("Password123!"))
    a = Business(name=f"WonPaid Alpha {suffix}",
                 slug=f"wonpaid-alpha-{suffix}")
    b = Business(name=f"WonPaid Beta {suffix}",
                 slug=f"wonpaid-beta-{suffix}")
    db.add_all([owner, viewer, a, b]); db.flush()
    db.add_all([
        Membership(user_id=owner.id, business_id=a.id, role="owner"),
        Membership(user_id=owner.id, business_id=b.id, role="owner"),
        Membership(user_id=viewer.id, business_id=a.id, role="viewer")])
    pipe = Pipeline(business_id=a.id, name=f"Sales {suffix}",
                    is_default=True)
    db.add(pipe); db.flush()
    stages = {}
    for idx, (name, kw) in enumerate([
            ("New", {"probability": 10}), ("Demo", {"probability": 50}),
            ("Won", {"probability": 100, "is_won": True}),
            ("Lost", {"probability": 0, "is_lost": True})]):
        stages[name] = PipelineStage(business_id=a.id,
                                     pipeline_id=pipe.id, name=name,
                                     sort_order=idx, **kw)
    db.add_all(stages.values()); db.flush()
    _state.update(suffix=suffix, a=a.id, b=b.id, pipe=pipe.id,
                  stages={k: v.id for k, v in stages.items()},
                  owner_token=create_access_token(owner.id),
                  viewer_token=create_access_token(viewer.id))
    db.commit(); db.close()
    return _state


def call(name, args=None, token=None):
    s = seed()
    mcp_service._rate_hits.clear()
    return TestClient(app).post(
        "/mcp",
        headers={"Authorization": f"Bearer {token or s['owner_token']}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": name, "arguments": args or {}}})


def ok(name, args=None, **kw):
    r = call(name, args, **kw)
    assert r.status_code == 200, (name, r.text)
    return r.json()["result"]["structuredContent"]


def confirm(name, args, **kw):
    first = ok(name, args, **kw)
    assert first["confirmation_required"] is True, (name, first)
    assert first["preview"], (name, first)
    return ok(name, {**args,
                     "confirmation_token": first["confirmation_token"]},
              **kw), first["preview"]


def make_deal(title="Won-paid deal"):
    s = seed()
    return ok("crm_create_deal", {
        "business_id": s["a"], "title": f"{title} {uuid.uuid4().hex[:6]}",
        "pipeline_id": s["pipe"], "stage_id": s["stages"]["New"],
        "currency": "EUR", "line_items": ITEMS})


def get_deal(deal_id):
    return ok("crm_get_deal", {"business_id": seed()["a"],
                               "deal_id": deal_id})


def search_ids(payment_status):
    out = ok("crm_search_deals", {"business_id": seed()["a"],
                                  "payment_status": payment_status,
                                  "limit": 200})
    return [d["id"] for d in out["items"]]


def db_rows(model, **filters):
    db = SessionLocal()
    try:
        return db.query(model).filter_by(**filters).all()
    finally:
        db.close()


def test_catalog_new_tool_and_payment_args():
    seed()
    assert len(REGISTRY) == 124
    tool = get_tool("crm_set_deal_payment_status")
    assert tool is not None
    assert (tool.group, tool.scope, tool.approval_tier) == \
        ("deals", "deals.edit", "confirm")
    assert tool.tier_floor == "confirm"
    assert tool.read_write == "write" and tool.default_enabled is True
    assert tool.preview_handler is not None
    assert set(tool.input_schema["required"]) == \
        {"deal_id", "payment_status"}
    won_props = get_tool("crm_mark_deal_won").input_schema["properties"]
    for key in ("payment_status", "payment_amount_minor",
                "payment_paid_at", "payment_method"):
        assert key in won_props and key in tool.input_schema["properties"]
    search_props = get_tool("crm_search_deals") \
        .input_schema["properties"]
    assert set(search_props["payment_status"]["enum"]) == {
        "unpaid", "partial", "partially_paid", "paid", "won_unpaid",
        "outstanding"}


def test_mark_won_paid_preview_then_real_money():
    s = seed()
    deal = make_deal()
    args = {"business_id": s["a"], "deal_id": deal["id"],
            "payment_status": "paid", "payment_method": "bank",
            "payment_paid_at": "2027-01-02T10:00:00+00:00"}
    # Preview (first confirm-tier call) executes nothing.
    first = ok("crm_mark_deal_won", args)
    assert first["confirmation_required"] is True
    preview = first["preview"]
    assert preview["payment"]["payment_status"] == "paid"
    assert preview["payment"]["amount_due_minor"] == DUE
    assert preview["payment"]["amount_paid_minor"] == DUE
    assert preview["payment"]["amount_outstanding_minor"] == 0
    assert preview["subscription"] == "active"
    assert get_deal(deal["id"])["status"] == "open"
    assert db_rows(Payment, deal_id=deal["id"]) == []

    out = ok("crm_mark_deal_won",
             {**args, "confirmation_token": first["confirmation_token"]})
    assert out["status"] == "won" and out["payment_status"] == "paid"
    assert out["payment_method"] == "bank_transfer"
    assert out["amount_paid_minor"] == DUE
    assert out["amount_outstanding_minor"] == 0
    assert out["payment"]["payment_id"]
    payments = db_rows(Payment, deal_id=deal["id"])
    assert len(payments) == 1
    assert payments[0].source == "deal"
    assert payments[0].status == "succeeded"
    assert payments[0].amount_minor == DUE
    subs = db_rows(Subscription, deal_id=deal["id"])
    assert len(subs) == 1
    assert subs[0].status == "active" and subs[0].source == "won_deal"
    # Read filter: paid yes, won_unpaid/outstanding no.
    assert deal["id"] in search_ids("paid")
    assert deal["id"] not in search_ids("won_unpaid")
    assert deal["id"] not in search_ids("outstanding")


def test_set_payment_status_partial_paid_unpaid_and_filters():
    s = seed()
    deal = make_deal()
    won, _ = confirm("crm_mark_deal_won",
                     {"business_id": s["a"], "deal_id": deal["id"]})
    assert won["payment_status"] == "unpaid"  # omitted = unpaid
    assert deal["id"] in search_ids("won_unpaid")
    assert deal["id"] in search_ids("outstanding")

    partial, preview = confirm("crm_set_deal_payment_status", {
        "business_id": s["a"], "deal_id": deal["id"],
        "payment_status": "partial", "payment_amount_minor": 10000,
        "payment_method": "cash"})
    assert preview["current_payment_status"] == "unpaid"
    assert preview["amount_outstanding_minor"] == DUE - 10000
    assert partial["payment_status"] == "partial"
    assert partial["amount_paid_minor"] == 10000
    assert partial["amount_outstanding_minor"] == DUE - 10000
    assert deal["id"] in search_ids("partial")
    assert deal["id"] in search_ids("outstanding")
    assert deal["id"] not in search_ids("won_unpaid")

    paid, _ = confirm("crm_set_deal_payment_status", {
        "business_id": s["a"], "deal_id": deal["id"],
        "payment_status": "paid"})
    assert paid["payment_status"] == "paid"
    assert paid["amount_paid_minor"] == DUE
    # Edit replaces (void + new), never stacks a second full payment.
    active = [p for p in db_rows(Payment, deal_id=deal["id"])
              if p.status == "succeeded"]
    assert len(active) == 1 and active[0].amount_minor == DUE

    unpaid, _ = confirm("crm_set_deal_payment_status", {
        "business_id": s["a"], "deal_id": deal["id"],
        "payment_status": "unpaid"})
    assert unpaid["payment_status"] == "unpaid"
    assert unpaid["amount_paid_minor"] == 0
    assert [p for p in db_rows(Payment, deal_id=deal["id"])
            if p.status == "succeeded"] == []
    subs = db_rows(Subscription, deal_id=deal["id"])
    assert subs and all(sub.status == "cancelled" for sub in subs)
    assert deal["id"] in search_ids("won_unpaid")


def test_payment_validation_and_permission():
    s = seed()
    deal = make_deal()
    # Non-won deal cannot take a payment status.
    r = call("crm_set_deal_payment_status",
             {"business_id": s["a"], "deal_id": deal["id"],
              "payment_status": "paid"})
    assert r.status_code == 422, r.text
    # Partial without amount fails at preview, before any token.
    confirm("crm_mark_deal_won",
            {"business_id": s["a"], "deal_id": deal["id"]})
    r = call("crm_set_deal_payment_status",
             {"business_id": s["a"], "deal_id": deal["id"],
              "payment_status": "partial"})
    assert r.status_code == 422, r.text
    # Amount without status, float amount, bad method: all 422.
    for args in ({"payment_amount_minor": 100},
                 {"payment_status": "paid",
                  "payment_amount_minor": 10.5},
                 {"payment_status": "paid",
                  "payment_method": "barter"},
                 {"payment_status": "paid",
                  "payment_paid_at": "not-a-date"}):
        r = call("crm_set_deal_payment_status",
                 {"business_id": s["a"], "deal_id": deal["id"], **args})
        assert r.status_code == 422, (args, r.text)
    assert get_deal(deal["id"])["payment_status"] == "unpaid"
    # Viewer (deals.view only) cannot set payment status.
    r = call("crm_set_deal_payment_status",
             {"business_id": s["a"], "deal_id": deal["id"],
              "payment_status": "paid"}, token=s["viewer_token"])
    assert r.status_code == 403, r.text
    # Cross-business deal id = not_found, no existence leak.
    r = call("crm_set_deal_payment_status",
             {"business_id": s["b"], "deal_id": deal["id"],
              "payment_status": "paid"})
    assert r.status_code == 404, r.text


def test_move_out_of_won_and_mark_lost_reverse_payment():
    s = seed()
    # Move won+paid deal back to an open stage: payment reversed.
    deal = make_deal("Reopen me")
    confirm("crm_mark_deal_won", {
        "business_id": s["a"], "deal_id": deal["id"],
        "payment_status": "paid"})
    moved = ok("crm_move_deal_stage", {
        "business_id": s["a"], "deal_id": deal["id"],
        "stage_id": s["stages"]["Demo"]})
    assert moved["status"] == "open"
    assert moved["payment_status"] == "unpaid"
    assert moved["payment_reversal"]["voided_payment_ids"]
    assert [p for p in db_rows(Payment, deal_id=deal["id"])
            if p.status == "succeeded"] == []
    subs = db_rows(Subscription, deal_id=deal["id"])
    assert subs and all(sub.status == "cancelled" for sub in subs)

    # Mark won+paid deal lost: payment reversed too.
    deal2 = make_deal("Lose me")
    confirm("crm_mark_deal_won", {
        "business_id": s["a"], "deal_id": deal2["id"],
        "payment_status": "partial", "payment_amount_minor": 5000})
    lost, preview = confirm("crm_mark_deal_lost", {
        "business_id": s["a"], "deal_id": deal2["id"],
        "category": "price"})
    assert preview["reverses_payment"] is True
    assert lost["status"] == "lost"
    assert lost["payment_status"] == "unpaid"
    assert [p for p in db_rows(Payment, deal_id=deal2["id"])
            if p.status == "succeeded"] == []
    rows = db_rows(Deal, id=deal2["id"])
    assert rows[0].payment_status == "unpaid"
