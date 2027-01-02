"""MCP Smart Links (2027-01-02): crm_list_smart_links /
crm_get_smart_link_stats (email.view), crm_create/update_smart_link
(email.edit, auto), crm_delete_smart_link (email.edit, confirm),
plus crm_create_deal payment_* parity when creating into a Won stage.
Thin adapter over routers/smart_links.py + smart_link_service, so
validation, slug clash, webhook-secret masking and audit match REST.
Shared-DB suite pattern: own users/businesses, MCP settings reset."""
import os, tempfile, uuid
os.environ.setdefault("DATABASE_URL",
                      "sqlite:///" + tempfile.mktemp(suffix="-mcpsmart.db"))
os.environ.setdefault("SECRET_KEY",
                      "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app import mcp_service, smart_link_service
from app.db import Base, SessionLocal, engine
from app.main import app
from app.mcp_registry import REGISTRY, get_tool
from app.models import (Business, Contact, ContactBusiness, Deal,
                        McpBusinessSettings, McpSettings, McpToolSetting,
                        Membership, Payment, Pipeline, PipelineStage,
                        SmartLink, Subscription, Tag, User)
from app.security import create_access_token, hash_password

Base.metadata.create_all(engine)
_state = {}
HUMAN_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}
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
    owner = User(email=f"smartmcp-owner-{suffix}@test.hu",
                 name="SM Owner",
                 password_hash=hash_password("Password123!"))
    viewer = User(email=f"smartmcp-viewer-{suffix}@test.hu",
                  name="SM Viewer",
                  password_hash=hash_password("Password123!"))
    a = Business(name=f"SmartMCP Alpha {suffix}",
                 slug=f"smartmcp-alpha-{suffix}")
    b = Business(name=f"SmartMCP Beta {suffix}",
                 slug=f"smartmcp-beta-{suffix}")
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
    db.add_all(stages.values())
    contact = Contact(first_name="Ahmed", last_name="Smart",
                      email=f"ahmed-{suffix}@smartmcp.example")
    db.add(contact); db.flush()
    cb = ContactBusiness(business_id=a.id, contact_id=contact.id,
                         owner_user_id=owner.id)
    tag = Tag(business_id=a.id, name=f"Clicked {suffix}")
    db.add_all([cb, tag]); db.flush()
    _state.update(suffix=suffix, a=a.id, b=b.id, pipe=pipe.id,
                  stages={k: v.id for k, v in stages.items()},
                  cb=cb.id, tag=tag.id,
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


def err(name, args=None, **kw):
    r = call(name, args, **kw)
    assert r.status_code != 200, (name, r.text)
    return r.json()["error"]["data"]["code"]


def confirm(name, args, **kw):
    first = ok(name, args, **kw)
    assert first["confirmation_required"] is True, (name, first)
    assert first["preview"], (name, first)
    return ok(name, {**args,
                     "confirmation_token": first["confirmation_token"]},
              **kw), first["preview"]


def make_link(slug=None, **extra):
    s = seed()
    slug = slug or f"link-{uuid.uuid4().hex[:8]}"
    return ok("crm_create_smart_link", {
        "business_id": s["a"], "name": f"Link {slug}", "slug": slug,
        "destination_url": "https://example.com/demo",
        "actions": [{"type": "add_tag",
                     "config": {"tag_id": s["tag"]}}], **extra})


def test_catalog_smart_link_tools():
    seed()
    assert len(REGISTRY) == 124
    expected = {
        "crm_list_smart_links": ("read", "email.view", "auto"),
        "crm_get_smart_link_stats": ("read", "email.view", "auto"),
        "crm_create_smart_link": ("write", "email.edit", "auto"),
        "crm_update_smart_link": ("write", "email.edit", "auto"),
        "crm_delete_smart_link": ("write", "email.edit", "confirm"),
    }
    for name, (rw, scope, tier) in expected.items():
        tool = get_tool(name)
        assert tool is not None, name
        assert (tool.group, tool.read_write, tool.scope,
                tool.approval_tier) == ("email", rw, scope, tier), name
        assert tool.tier_floor == tier
        assert tool.default_enabled is True
        assert "business_id" in tool.input_schema["properties"]
    assert set(get_tool("crm_create_smart_link")
               .input_schema["required"]) == \
        {"name", "destination_url"}
    create_props = get_tool("crm_create_deal").input_schema["properties"]
    for key in ("payment_status", "payment_amount_minor",
                "payment_paid_at", "payment_method"):
        assert key in create_props


def test_create_list_update_and_secret_masking():
    s = seed()
    # Slug auto-derived from the name; webhook secret write-only.
    link = ok("crm_create_smart_link", {
        "business_id": s["a"],
        "name": f"Book a Demo {s['suffix']}",
        "destination_url": "https://example.com/book",
        "actions": [
            {"type": "add_tag", "config": {"tag_id": s["tag"]}},
            {"type": "webhook", "config": {
                "url": "https://hooks.example.com/smart",
                "secret": "hook-secret"}}]})
    assert link["slug"] == f"book-a-demo-{s['suffix']}"
    assert link["placeholder"] == \
        "{{smart_link:book-a-demo-" + s["suffix"] + "}}"
    assert link["public_url"].endswith("/s/" + link["slug"])
    webhook = link["actions"][1]
    assert webhook["config"]["secret"] == "***"
    assert webhook["config"]["has_secret"] is True
    assert "hook-secret" not in str(link)

    listed = ok("crm_list_smart_links",
                {"business_id": s["a"], "search": "book-a-demo"})
    assert [i["id"] for i in listed["items"]] == [link["id"]]
    assert listed["items"][0]["stats"]["total_clicks"] == 0
    # Cross-business: the same search in business B sees nothing, and
    # addressing A's link from B is not_found (never a leak).
    assert ok("crm_list_smart_links",
              {"business_id": s["b"], "search": "book-a-demo"})["total"] == 0
    assert err("crm_get_smart_link_stats",
               {"business_id": s["b"],
                "smart_link_id": link["id"]}) == "not_found"
    # Viewer has no email.view: read tools are denied.
    assert err("crm_list_smart_links", {"business_id": s["a"]},
               token=s["viewer_token"]) in (
        "forbidden_permission", "forbidden_scope", "tool_disabled",
        "not_found")

    # Slug clash in the same business fails; invalid action ref fails.
    assert err("crm_create_smart_link", {
        "business_id": s["a"], "name": "Clash", "slug": link["slug"],
        "destination_url": "https://example.com/x"}) != ""
    assert err("crm_create_smart_link", {
        "business_id": s["a"], "name": "Bad ref",
        "destination_url": "https://example.com/x",
        "actions": [{"type": "add_tag",
                     "config": {"tag_id": "no-such-tag"}}]}) == \
        "validation_failed"

    # Update by slug: pause + destination; "***" keeps the secret.
    updated = ok("crm_update_smart_link", {
        "business_id": s["a"], "slug": link["slug"],
        "destination_url": "https://example.com/new",
        "is_active": False,
        "actions": [
            {"type": "add_tag", "config": {"tag_id": s["tag"]}},
            {"type": "webhook", "config": {
                "url": "https://hooks.example.com/smart",
                "secret": "***"}}]})
    assert updated["destination_url"] == "https://example.com/new"
    assert updated["is_active"] is False
    db = SessionLocal()
    try:
        stored = db.get(SmartLink, link["id"])
        assert "hook-secret" in stored.actions  # kept, not overwritten
    finally:
        db.close()
    paused = ok("crm_list_smart_links",
                {"business_id": s["a"], "is_active": False})
    assert link["id"] in [i["id"] for i in paused["items"]]


def test_stats_after_signed_click_and_delete_confirm():
    s = seed()
    link = make_link()
    db = SessionLocal()
    try:
        row = db.get(SmartLink, link["id"])
        cb = db.get(ContactBusiness, s["cb"])
        url = smart_link_service.signed_url(
            row, cb, source_type="campaign")
    finally:
        db.close()
    path = "/s/" + url.split("/s/", 1)[1]
    r = TestClient(app).get(path, headers=HUMAN_UA,
                            follow_redirects=False)
    assert r.status_code == 302, r.text
    assert r.headers["location"] == "https://example.com/demo"

    stats = ok("crm_get_smart_link_stats",
               {"business_id": s["a"], "slug": link["slug"]})
    assert stats["total_clicks"] == 1
    assert stats["human_clicks"] == 1
    assert stats["unique_clicks"] == 1
    assert stats["bot_clicks"] == 0
    assert stats["by_source"][0]["source_type"] == "campaign"
    recent = stats["recent_clicks"][0]
    assert recent["contact_email"].endswith("@smartmcp.example")
    assert recent["is_bot"] is False
    assert recent["actions_executed"], recent

    # Delete is confirm-tier: preview first, nothing deleted yet.
    first = ok("crm_delete_smart_link",
               {"business_id": s["a"], "smart_link_id": link["id"]})
    assert first["confirmation_required"] is True
    assert first["preview"]["total_clicks"] == 1
    assert first["preview"]["soft_delete"] is True
    assert ok("crm_list_smart_links",
              {"business_id": s["a"],
               "search": link["slug"]})["total"] == 1
    out, _ = confirm("crm_delete_smart_link",
                     {"business_id": s["a"],
                      "smart_link_id": link["id"]})
    assert out["deleted"] is True
    assert ok("crm_list_smart_links",
              {"business_id": s["a"],
               "search": link["slug"]})["total"] == 0
    assert err("crm_get_smart_link_stats",
               {"business_id": s["a"],
                "smart_link_id": link["id"]}) == "not_found"


def test_create_deal_into_won_with_payment():
    s = seed()
    deal = ok("crm_create_deal", {
        "business_id": s["a"],
        "title": f"Won at create {uuid.uuid4().hex[:6]}",
        "pipeline_id": s["pipe"], "stage_id": s["stages"]["Won"],
        "currency": "EUR", "line_items": ITEMS,
        "payment_status": "paid", "payment_method": "bank",
        "payment_paid_at": "2027-01-02T10:00:00+00:00"})
    assert deal["status"] == "won"
    assert deal["payment_status"] == "paid"
    assert deal["amount_paid_minor"] == DUE
    assert deal["amount_outstanding_minor"] == 0
    assert deal["payment"]["payment_id"]
    db = SessionLocal()
    try:
        payments = db.query(Payment).filter_by(deal_id=deal["id"]).all()
        assert len(payments) == 1
        assert payments[0].source == "deal"
        assert payments[0].status == "succeeded"
        assert payments[0].amount_minor == DUE
        subs = db.query(Subscription).filter_by(
            deal_id=deal["id"]).all()
        assert len(subs) == 1 and subs[0].status == "active"
    finally:
        db.close()

    # Partial: amount is the TOTAL paid; outstanding stays.
    partial = ok("crm_create_deal", {
        "business_id": s["a"],
        "title": f"Partial at create {uuid.uuid4().hex[:6]}",
        "pipeline_id": s["pipe"], "stage_name": "Won",
        "currency": "EUR", "line_items": ITEMS,
        "payment_status": "partial", "payment_amount_minor": 10000})
    assert partial["payment_status"] == "partial"
    assert partial["amount_paid_minor"] == 10000
    assert partial["amount_outstanding_minor"] == DUE - 10000

    # Paid/partial on an open stage is rejected like REST, and no
    # deal is created.
    assert err("crm_create_deal", {
        "business_id": s["a"], "title": "Open but paid",
        "pipeline_id": s["pipe"], "stage_id": s["stages"]["New"],
        "currency": "EUR", "line_items": ITEMS,
        "payment_status": "paid"}) == "validation_failed"
    db = SessionLocal()
    try:
        assert db.query(Deal).filter_by(
            business_id=s["a"], title="Open but paid").count() == 0
    finally:
        db.close()
    # Won without payment stays unpaid (unchanged behaviour).
    unpaid = ok("crm_create_deal", {
        "business_id": s["a"],
        "title": f"Won unpaid {uuid.uuid4().hex[:6]}",
        "pipeline_id": s["pipe"], "stage_id": s["stages"]["Won"],
        "currency": "EUR", "line_items": ITEMS})
    assert unpaid["status"] == "won"
    assert unpaid["payment_status"] == "unpaid"
    assert unpaid["payment"] is None
