"""MCP P2 contacts/companies/deals/pipelines write tools: catalog,
happy paths per tool, confirm/dry-run previews with zero side effects,
idempotency, permission/scope denial, business isolation, disabled
hidden+rejected, chatbot confirm pause. Shared-DB suite: own
users/businesses/data, resets MCP settings + rate hits explicitly."""
import json, os, tempfile, uuid
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app import mcp_service
from app.db import Base, SessionLocal, engine
from app.main import app
from app.mcp_registry import REGISTRY, get_tool
from app.models import (Business, Company, Contact, ContactBusiness,
                        ContactList, Deal, DealLineItem, DealStageHistory,
                        ExitReason, McpBusinessSettings, McpCallLog,
                        McpSettings, McpToolSetting, Membership, Note,
                        Pipeline, PipelineStage, Product, Segment, Tag,
                        User)
from app.security import create_access_token, hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
_state = {}

# name -> (group, scope, tier)
P2 = {
    "crm_create_contact": ("contacts", "contacts.edit", "auto"),
    "crm_update_contact": ("contacts", "contacts.edit", "auto"),
    "crm_delete_contact": ("contacts", "contacts.delete", "confirm"),
    "crm_bulk_upsert_contacts": ("contacts", "contacts.edit", "confirm"),
    "crm_bulk_contacts": ("contacts", "contacts.edit", "confirm"),
    "crm_manage_tags": ("contacts", "contacts.edit", "auto"),
    "crm_manage_lists": ("contacts", "contacts.edit", "auto"),
    "crm_manage_segments": ("contacts", "contacts.edit", "auto"),
    "crm_upsert_company": ("contacts", "contacts.edit", "auto"),
    "crm_add_contact_note": ("contacts", "contacts.edit", "auto"),
    "crm_merge_contacts": ("contacts", "contacts.delete", "confirm"),
    "crm_create_deal": ("deals", "deals.edit", "auto"),
    "crm_update_deal": ("deals", "deals.edit", "auto"),
    "crm_move_deal_stage": ("deals", "deals.edit", "auto"),
    "crm_mark_deal_won": ("deals", "deals.edit", "confirm"),
    "crm_mark_deal_lost": ("deals", "deals.edit", "confirm"),
    "crm_delete_deal": ("deals", "deals.delete", "confirm"),
    "crm_manage_pipeline_stages": ("deals", "pipelines.manage", "confirm"),
    "crm_deal_line_items": ("deals", "deals.edit", "auto"),
    "crm_upsert_product": ("deals", "products.manage", "confirm"),
}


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
    for role in ("owner", "sales", "viewer"):
        users[role] = User(email=f"p2-{role}-{suffix}@test.hu",
                           name=f"P2 {role}",
                           password_hash=hash_password("Password123!"))
    a = Business(name=f"P2 Alpha {suffix}", slug=f"p2-alpha-{suffix}")
    b = Business(name=f"P2 Beta {suffix}", slug=f"p2-beta-{suffix}")
    db.add_all([*users.values(), a, b]); db.flush()
    db.add_all([
        Membership(user_id=users["owner"].id, business_id=a.id,
                   role="owner"),
        Membership(user_id=users["owner"].id, business_id=b.id,
                   role="owner"),
        Membership(user_id=users["sales"].id, business_id=a.id,
                   role="sales"),
        Membership(user_id=users["viewer"].id, business_id=a.id,
                   role="viewer")])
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
    product = Product(business_id=a.id, name=f"Majlis {suffix}",
                      price_minor=4000, currency="EUR",
                      pricing_model="monthly", setup_fee_minor=1000)
    beta_tag = Tag(business_id=b.id, name=f"beta-{suffix}")
    db.add_all([*stages.values(), product, beta_tag]); db.flush()
    _state.update(suffix=suffix, a=a.id, b=b.id, pipe=pipe.id,
                  stages={k: v.id for k, v in stages.items()},
                  product=product.id, beta_tag=beta_tag.id,
                  **{f"{r}_id": u.id for r, u in users.items()},
                  **{f"{r}_token": create_access_token(u.id)
                     for r, u in users.items()})
    owner_email = users["owner"].email
    a_id = a.id
    db.commit(); db.close()
    client = TestClient(app)
    r = client.post("/api/v1/auth/login",
                    json={"email": owner_email,
                          "password": "Password123!"})
    assert r.status_code == 200, r.text
    _state["owner_client"] = client
    r = client.post(f"/api/v1/businesses/{a_id}/api-keys",
                    json={"name": "p2 scoped",
                          "scopes": ["crm:contacts.edit"]}, headers=H)
    assert r.status_code == 201, r.text
    _state["key_contacts_edit"] = r.json()["api_key"]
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


def call(name, args=None, token=None, key=None, clear_rate=True):
    s = seed()
    if clear_rate:
        mcp_service._rate_hits.clear()
    r = rpc("tools/call", {"name": name, "arguments": args or {}},
            token=token or (None if key else s["owner_token"]), key=key)
    return r


def ok(name, args=None, **kw):
    r = call(name, args, **kw)
    assert r.status_code == 200, (name, r.text)
    return r.json()["result"]["structuredContent"]


def confirm(name, args, **kw):
    """First call must preview + require confirmation (no execution
    asserted by callers), second with the token executes."""
    first = ok(name, args, **kw)
    assert first["confirmation_required"] is True, (name, first)
    assert first["preview"], (name, first)
    return ok(name, {**args,
                     "confirmation_token": first["confirmation_token"]},
              **kw), first["preview"]


def tool_names(token=None, key=None):
    r = rpc("tools/list", token=token, key=key)
    assert r.status_code == 200, r.text
    return [t["name"] for t in r.json()["result"]["tools"]]


def make_contact(email=None, **extra):
    s = seed()
    email = email or f"c-{uuid.uuid4().hex[:8]}@example.hu"
    return ok("crm_create_contact",
              {"business_id": s["a"], "first_name": "Test",
               "last_name": s["suffix"], "email": email, **extra})


def test_catalog_metadata():
    seed()
    assert len(REGISTRY) == 124  # 2 proof + 43 P1 + 20 P2 + 16 P3 + 10 P4 + 14 P5 + 13 P6 + 1 won-paid + 5 smart-links
    for name, (group, scope, tier) in P2.items():
        tool = get_tool(name)
        assert tool is not None, name
        assert (tool.group, tool.scope, tool.approval_tier) == \
            (group, scope, tier), name
        assert tool.tier_floor == tier  # confirm floors cannot lower
        assert tool.read_write == "write"
        assert tool.default_enabled is True
        assert tool.preview_handler is not None, name
    exit_tool = get_tool("crm_exit_reasons")
    assert exit_tool.read_write == "read" and exit_tool.scope == "deals.view"
    assert exit_tool.write_scope == "pipelines.manage"
    assert exit_tool.write_tier_floor == "confirm"
    assert get_tool("crm_bulk_upsert_contacts").rate_limit_per_minute == 2
    assert get_tool("crm_bulk_contacts").rate_limit_per_minute == 2


def test_listing_by_role_and_disabled_hidden():
    s = seed()
    owner_tools = tool_names(token=s["owner_token"])
    assert set(P2) <= set(owner_tools)
    viewer_tools = tool_names(token=s["viewer_token"])
    assert not (set(P2) & set(viewer_tools))  # no write permission
    assert "crm_exit_reasons" in viewer_tools  # read side
    sales_tools = tool_names(token=s["sales_token"])
    assert "crm_create_contact" in sales_tools
    assert "crm_move_deal_stage" in sales_tools
    assert "crm_delete_contact" not in sales_tools  # no contacts.delete
    assert "crm_delete_deal" not in sales_tools
    assert "crm_upsert_product" not in sales_tools
    assert "crm_manage_pipeline_stages" not in sales_tools
    # Disabled = unlisted + rejected, then restored.
    r = s["owner_client"].patch(
        "/api/v1/mcp/tools",
        json={"tool_name": "crm_create_contact", "enabled": False},
        headers=H)
    assert r.status_code == 200, r.text
    try:
        assert "crm_create_contact" not in tool_names(
            token=s["owner_token"])
        r = call("crm_create_contact", {"business_id": s["a"]})
        assert r.status_code == 403
        assert r.json()["error"]["data"]["code"] == "tool_disabled"
    finally:
        s["owner_client"].patch(
            "/api/v1/mcp/tools",
            json={"tool_name": "crm_create_contact", "enabled": None},
            headers=H)
    assert "crm_create_contact" in tool_names(token=s["owner_token"])


def test_contact_create_find_or_create_update_note_company():
    s = seed()
    email = f"yusuf-{s['suffix']}@example.hu"
    created = make_contact(email, tag_names=[f"lead-{s['suffix']}"],
                           company_name=f"Al-Noor {s['suffix']}",
                           lifecycle_stage="lead")
    assert created["created"] is True
    assert created["company_name"] == f"Al-Noor {s['suffix']}"
    assert [t["name"] for t in created["tags"]] == [f"lead-{s['suffix']}"]
    assert "address" not in created and "external_id" not in created
    again = make_contact(email, first_name="Changed")
    assert again["id"] == created["id"] and again["created"] is False
    assert again["first_name"] == "Test"  # find-or-create, no update
    # Idempotency: replay returns stored response, mismatch conflicts.
    key_args = {"business_id": s["a"], "first_name": "Idem",
                "email": f"idem-{s['suffix']}@example.hu",
                "idempotency_key": f"p2-{s['suffix']}"}
    first = ok("crm_create_contact", key_args)
    replay = ok("crm_create_contact", key_args)
    assert replay["id"] == first["id"]
    assert replay["idempotent_replay"] is True
    r = call("crm_create_contact",
             {**key_args, "first_name": "Different"})
    assert r.status_code == 409
    assert r.json()["error"]["data"]["code"] == "idempotency_conflict"
    # Dry-run preview, zero side effects.
    dry = ok("crm_create_contact",
             {"business_id": s["a"], "dry_run": True,
              "email": f"dry-{s['suffix']}@example.hu"})
    assert dry["dry_run"] is True
    assert dry["preview"]["action"] == "create"
    db = SessionLocal()
    assert db.query(Contact).filter_by(
        email=f"dry-{s['suffix']}@example.hu").first() is None
    db.close()
    # Update lifecycle/owner/tags.
    updated = ok("crm_update_contact",
                 {"business_id": s["a"],
                  "contact_business_id": created["id"],
                  "lifecycle_stage": "customer",
                  "owner_user_id": s["sales_id"],
                  "list_names": [f"customers-{s['suffix']}"]})
    assert updated["lifecycle_stage"] == "customer"
    assert updated["owner_user_id"] == s["sales_id"]
    assert [l["name"] for l in updated["lists"]] == \
        [f"customers-{s['suffix']}"]
    assert len(updated["tags"]) == 1  # existing tag kept
    note = ok("crm_add_contact_note",
              {"business_id": s["a"],
               "contact_business_id": created["id"],
               "body": "Prefers calls after Maghrib", "pinned": True})
    assert note["pinned"] is True and "body" not in note
    # Company upsert: create, dedupe by domain updates the same row.
    comp = ok("crm_upsert_company",
              {"business_id": s["a"], "name": f"Masjid {s['suffix']}",
               "domain": f"https://www.masjid-{s['suffix']}.example/x",
               "vat_id": "HU999"})
    assert comp["created"] is True and "vat_id" not in comp
    comp2 = ok("crm_upsert_company",
               {"business_id": s["a"], "name": "Other name",
                "domain": f"masjid-{s['suffix']}.example",
                "city": "Budapest"})
    assert comp2["id"] == comp["id"] and comp2["updated"] is True
    assert comp2["city"] == "Budapest"


def test_tags_lists_segments():
    s = seed()
    c1, c2 = make_contact(), make_contact()
    tag = ok("crm_manage_tags",
             {"business_id": s["a"], "action": "create",
              "name": f"ramadan-{s['suffix']}"})
    assert tag["created"] is True
    tag_again = ok("crm_manage_tags",
                   {"business_id": s["a"], "action": "create",
                    "name": f"RAMADAN-{s['suffix']}"})
    assert tag_again["id"] == tag["id"] and tag_again["created"] is False
    attached = ok("crm_manage_tags",
                  {"business_id": s["a"], "action": "attach",
                   "tag_id": tag["id"],
                   "contact_business_ids": [c1["id"], c2["id"],
                                            c1["id"]]})
    assert attached["succeeded"] == 2
    detached = ok("crm_manage_tags",
                  {"business_id": s["a"], "action": "detach",
                   "tag_id": tag["id"],
                   "contact_business_ids": [c2["id"]]})
    assert detached["succeeded"] == 1
    renamed = ok("crm_manage_tags",
                 {"business_id": s["a"], "action": "rename",
                  "tag_id": tag["id"],
                  "new_name": f"ramadan27-{s['suffix']}"})
    assert renamed["name"] == f"ramadan27-{s['suffix']}"
    lst = ok("crm_manage_lists",
             {"business_id": s["a"], "action": "create",
              "name": f"demo-{s['suffix']}", "description": "Demo"})
    ok("crm_manage_lists",
       {"business_id": s["a"], "action": "attach", "list_id": lst["id"],
        "contact_business_ids": [c1["id"]]})
    # Segment over the tag: live count, then update + delete.
    seg = ok("crm_manage_segments",
             {"business_id": s["a"], "action": "create",
              "name": f"Tagged {s['suffix']}",
              "rules": {"match": "all", "conditions": [
                  {"field": "tag_id", "op": "eq", "value": tag["id"]}]}})
    assert seg["contact_count"] == 1
    preview = ok("crm_manage_segments",
                 {"business_id": s["a"], "action": "preview",
                  "rules": {"match": "all", "conditions": [
                      {"field": "list_id", "op": "eq",
                       "value": lst["id"]}]}})
    assert preview["contact_count"] == 1
    # Cross-business reference in rules is rejected.
    r = call("crm_manage_segments",
             {"business_id": s["a"], "action": "create",
              "name": f"Bad {s['suffix']}",
              "rules": {"match": "all", "conditions": [
                  {"field": "tag_id", "op": "eq",
                   "value": s["beta_tag"]}]}})
    assert r.status_code == 422
    deleted = ok("crm_manage_segments",
                 {"business_id": s["a"], "action": "delete",
                  "segment_id": seg["id"]})
    assert deleted["deleted"] is True
    ok("crm_manage_lists",
       {"business_id": s["a"], "action": "delete", "list_id": lst["id"]})
    ok("crm_manage_tags",
       {"business_id": s["a"], "action": "delete", "tag_id": tag["id"]})


def test_bulk_upsert_dry_run_confirm_per_row():
    s = seed()
    existing = make_contact()
    rows = [
        {"first_name": "Bulk1", "email": f"b1-{s['suffix']}@example.hu",
         "lifecycle_stage": "lead", "tag_names": [f"bulk-{s['suffix']}"]},
        {"first_name": "Bulk2", "email": existing["email"],
         "lifecycle_stage": "mql"},
        {"first_name": "Bad", "email": "not-an-email"},
        {"first_name": "BadRef", "email": f"b4-{s['suffix']}@example.hu",
         "tag_ids": [s["beta_tag"]]},
    ]
    args = {"business_id": s["a"], "contacts": rows}
    dry = ok("crm_bulk_upsert_contacts", {**args, "dry_run": True})
    assert dry["preview"]["would_create"] == 1
    assert dry["preview"]["would_update"] == 1
    assert dry["preview"]["would_fail"] == 2
    db = SessionLocal()
    assert db.query(Contact).filter_by(
        email=f"b1-{s['suffix']}@example.hu").first() is None
    db.close()
    # Confirm required: first call executes nothing.
    first = ok("crm_bulk_upsert_contacts", args)
    assert first["confirmation_required"] is True
    assert first["preview"]["would_create"] == 1
    db = SessionLocal()
    assert db.query(Contact).filter_by(
        email=f"b1-{s['suffix']}@example.hu").first() is None
    db.close()
    done = ok("crm_bulk_upsert_contacts",
              {**args,
               "confirmation_token": first["confirmation_token"]})
    assert (done["created"], done["updated"], done["failed"]) == (1, 1, 2)
    assert [r["status"] for r in done["results"]] == \
        ["created", "updated", "failed", "failed"]
    # Cap enforced.
    r = call("crm_bulk_upsert_contacts",
             {"business_id": s["a"],
              "contacts": [{"email": f"x{i}@example.hu"}
                           for i in range(501)]})
    assert r.status_code == 422


def test_bulk_contacts_actions_and_delete_permission():
    s = seed()
    c1, c2 = make_contact(), make_contact()
    ids = [c1["id"], c2["id"], "missing-id"]
    dry = ok("crm_bulk_contacts",
             {"business_id": s["a"], "action": "add_tag",
              "tag_name": f"bulkact-{s['suffix']}",
              "contact_business_ids": ids, "dry_run": True})
    assert dry["preview"]["found"] == 2
    assert dry["preview"]["not_found"] == 1
    done, _ = confirm("crm_bulk_contacts",
                      {"business_id": s["a"], "action": "add_tag",
                       "tag_name": f"bulkact-{s['suffix']}",
                       "contact_business_ids": ids})
    assert done["succeeded"] == 2 and done["failed"] == 1
    done, _ = confirm("crm_bulk_contacts",
                      {"business_id": s["a"], "action": "set_lifecycle",
                       "lifecycle_stage": "sql",
                       "contact_business_ids": [c1["id"], c2["id"]]})
    assert done["succeeded"] == 2
    done, _ = confirm("crm_bulk_contacts",
                      {"business_id": s["a"], "action": "assign_owner",
                       "owner_user_id": s["sales_id"],
                       "contact_business_ids": [c1["id"]]})
    assert done["succeeded"] == 1
    # Sales lacks contacts.delete: bulk delete denied in preview too.
    r = call("crm_bulk_contacts",
             {"business_id": s["a"], "action": "delete",
              "contact_business_ids": [c2["id"]]},
             token=s["sales_token"])
    assert r.status_code == 403
    assert r.json()["error"]["data"]["code"] == "forbidden_permission"
    done, preview = confirm("crm_bulk_contacts",
                            {"business_id": s["a"], "action": "delete",
                             "contact_business_ids": [c2["id"]]})
    assert preview["soft_delete"] is True and done["succeeded"] == 1
    db = SessionLocal()
    assert db.get(ContactBusiness, c2["id"]).deleted_at is not None
    db.close()


def test_delete_and_merge_contact():
    s = seed()
    target = make_contact(tag_names=[f"keep-{s['suffix']}"])
    source = make_contact()
    ok("crm_add_contact_note",
       {"business_id": s["a"], "contact_business_id": source["id"],
        "body": "merge me"})
    deal = ok("crm_create_deal",
              {"business_id": s["a"], "title": f"Merge deal {s['suffix']}",
               "contact_business_id": source["id"]})
    merged, preview = confirm(
        "crm_merge_contacts",
        {"business_id": s["a"], "source_id": source["id"],
         "target_id": target["id"]})
    assert preview["moves"]["deals"] == 1
    assert preview["moves"]["notes"] == 1
    assert merged["id"] == target["id"] and merged["merged"] is True
    db = SessionLocal()
    assert db.get(ContactBusiness, source["id"]).deleted_at is not None
    assert db.get(Deal, deal["id"]).contact_business_id == target["id"]
    assert db.query(Note).filter_by(
        contact_business_id=target["id"]).count() == 1
    db.close()
    # Delete preview shows the linked deal; confirm soft-deletes.
    first = ok("crm_delete_contact",
               {"business_id": s["a"],
                "contact_business_id": target["id"]})
    assert first["confirmation_required"] is True
    assert first["preview"]["linked"]["deals"] == 1
    db = SessionLocal()
    assert db.get(ContactBusiness, target["id"]).deleted_at is None
    db.close()
    done = ok("crm_delete_contact",
              {"business_id": s["a"],
               "contact_business_id": target["id"],
               "confirmation_token": first["confirmation_token"]})
    assert done["soft_deleted"] is True


def test_deal_lifecycle_won_lost_delete_product_snapshot():
    s = seed()
    contact = make_contact()
    deal = ok("crm_create_deal",
              {"business_id": s["a"], "title": f"Al-Noor {s['suffix']}",
               "contact_business_id": contact["id"],
               "line_items": [{"product_id": s["product"],
                               "quantity": 1}]})
    assert deal["created"] is True and deal["stage_name"] == "New"
    assert deal["mrr_minor"] == 4000 and deal["setup_fee_minor"] == 1000
    assert "description" not in deal
    updated = ok("crm_update_deal",
                 {"business_id": s["a"], "deal_id": deal["id"],
                  "probability": 70, "next_action": "Call"})
    assert updated["probability"] == 70
    # Line items: add custom, update, remove.
    items = ok("crm_deal_line_items",
               {"business_id": s["a"], "deal_id": deal["id"],
                "action": "add",
                "line_items": [{"name": "Setup help", "quantity": 2,
                                "unit_price_minor": 5000,
                                "interval": "one_time"}]})
    assert items["one_time_minor"] == 10000
    custom = [i for i in items["line_items"]
              if i["name"] == "Setup help"][0]
    items = ok("crm_deal_line_items",
               {"business_id": s["a"], "deal_id": deal["id"],
                "action": "update", "line_item_id": custom["id"],
                "quantity": 1})
    assert items["one_time_minor"] == 5000
    items = ok("crm_deal_line_items",
               {"business_id": s["a"], "deal_id": deal["id"],
                "action": "remove", "line_item_id": custom["id"]})
    assert items["one_time_minor"] == 0
    # Move to open stage writes history; Won via move is rejected.
    moved = ok("crm_move_deal_stage",
               {"business_id": s["a"], "deal_id": deal["id"],
                "stage_name": "Demo"})
    assert moved["stage_name"] == "Demo" and moved["moved"] is True
    r = call("crm_move_deal_stage",
             {"business_id": s["a"], "deal_id": deal["id"],
              "stage_name": "Won"})
    assert r.status_code == 422
    # Product price change (confirm) leaves the snapshot untouched.
    product, preview = confirm(
        "crm_upsert_product",
        {"business_id": s["a"], "product_id": s["product"],
         "price_minor": 4500})
    assert product["price_minor"] == 4500
    assert preview["existing_line_item_snapshots_untouched"] >= 1
    db = SessionLocal()
    line = db.query(DealLineItem).filter_by(deal_id=deal["id"]).first()
    assert line.unit_price_minor == 4000
    db.close()
    # Won: confirm preview + execute.
    won, preview = confirm("crm_mark_deal_won",
                           {"business_id": s["a"], "deal_id": deal["id"],
                            "won_reason": "Signed"})
    assert preview["totals"]["mrr_minor"] == 4000
    assert preview["subscription"] == "pending_setup"
    assert won["status"] == "won" and won["stage_name"] == "Won"
    assert won["subscription_status"] == "pending_setup"
    db = SessionLocal()
    history = db.query(DealStageHistory).filter_by(
        deal_id=deal["id"]).order_by(
        DealStageHistory.created_at).all()
    assert [h.to_stage_name for h in history] == ["New", "Demo", "Won"]
    db.close()
    # Lost requires a reason; with category+competitor it closes.
    deal2 = ok("crm_create_deal",
               {"business_id": s["a"], "title": f"Lost {s['suffix']}"})
    r = call("crm_mark_deal_lost",
             {"business_id": s["a"], "deal_id": deal2["id"]})
    assert r.status_code == 422  # preview validation, before confirm
    lost, preview = confirm(
        "crm_mark_deal_lost",
        {"business_id": s["a"], "deal_id": deal2["id"],
         "category": "competitor", "competitor": "RivalCo",
         "note": "Chose rival"})
    assert lost["status"] == "lost" and lost["stage_name"] == "Lost"
    assert preview["competitor"] == "RivalCo"
    # Delete deal: confirm + reason, soft delete.
    deal3 = ok("crm_create_deal",
               {"business_id": s["a"], "title": f"Del {s['suffix']}"})
    done, preview = confirm(
        "crm_delete_deal",
        {"business_id": s["a"], "deal_id": deal3["id"],
         "category": "other"})
    assert done["soft_deleted"] is True
    db = SessionLocal()
    assert db.get(Deal, deal3["id"]).deleted_at is not None
    db.close()


def test_pipelines_stages_and_exit_reasons():
    s = seed()
    pipe, _ = confirm(
        "crm_manage_pipeline_stages",
        {"business_id": s["a"], "action": "create_pipeline",
         "name": f"Onboarding {s['suffix']}",
         "stages": [{"name": "Intake", "probability": 10},
                    {"name": "Done", "probability": 100,
                     "is_won": True}]})
    assert pipe["created"] is True and len(pipe["stages"]) == 2
    stage, _ = confirm(
        "crm_manage_pipeline_stages",
        {"business_id": s["a"], "action": "create_stage",
         "pipeline_id": pipe["id"], "name": "Pilot", "position": 1,
         "probability": 40})
    assert stage["sort_order"] == 1
    deal = ok("crm_create_deal",
              {"business_id": s["a"], "pipeline_id": pipe["id"],
               "stage_id": stage["id"], "title": f"Pilot {s['suffix']}"})
    # Delete stage with deals needs a move target (preview rejects).
    r = call("crm_manage_pipeline_stages",
             {"business_id": s["a"], "action": "delete_stage",
              "pipeline_id": pipe["id"], "stage_id": stage["id"]})
    assert r.status_code == 422
    intake = pipe["stages"][0]
    done, preview = confirm(
        "crm_manage_pipeline_stages",
        {"business_id": s["a"], "action": "delete_stage",
         "pipeline_id": pipe["id"], "stage_id": stage["id"],
         "move_to_stage_id": intake["id"]})
    assert preview["deals_in_stage"] == 1 and done["moved_deals"] == 1
    db = SessionLocal()
    assert db.get(Deal, deal["id"]).stage_id == intake["id"]
    db.close()
    # Reorder + update stage.
    db = SessionLocal()
    stage_ids = [r.id for r in db.query(PipelineStage).filter_by(
        pipeline_id=pipe["id"]).order_by(
        PipelineStage.sort_order).all()]
    db.close()
    reordered, _ = confirm(
        "crm_manage_pipeline_stages",
        {"business_id": s["a"], "action": "reorder_stages",
         "pipeline_id": pipe["id"],
         "stage_ids": list(reversed(stage_ids))})
    assert reordered["reordered"] is True
    # Exit reasons: read auto for sales, write confirm+pipelines.manage.
    listed = ok("crm_exit_reasons", {"business_id": s["a"]},
                token=s["sales_token"])
    assert "items" in listed
    r = call("crm_exit_reasons",
             {"business_id": s["a"], "action": "create",
              "name": f"No budget {s['suffix']}", "category": "no_budget"},
             token=s["sales_token"])
    assert r.status_code == 403
    reason, _ = confirm(
        "crm_exit_reasons",
        {"business_id": s["a"], "action": "create",
         "name": f"No budget {s['suffix']}", "category": "no_budget"})
    assert reason["created"] is True
    updated, _ = confirm(
        "crm_exit_reasons",
        {"business_id": s["a"], "action": "update",
         "reason_id": reason["id"], "sort_order": 5})
    assert updated["sort_order"] == 5
    gone, _ = confirm(
        "crm_exit_reasons",
        {"business_id": s["a"], "action": "delete",
         "reason_id": reason["id"]})
    assert gone["deactivated"] is True
    db = SessionLocal()
    assert db.get(ExitReason, reason["id"]).is_active is False
    db.close()


def test_permission_scope_isolation():
    s = seed()
    # Viewer cannot write.
    r = call("crm_create_contact", {"business_id": s["a"]},
             token=s["viewer_token"])
    assert r.status_code == 403
    assert r.json()["error"]["data"]["code"] == "forbidden_permission"
    # API key scoped contacts.edit: create ok, delete forbidden_scope,
    # other business = business_mismatch.
    key = s["key_contacts_edit"]
    created = ok("crm_create_contact",
                 {"first_name": "Key",
                  "email": f"key-{s['suffix']}@example.hu"}, key=key)
    assert created["business_id"] == s["a"]
    r = call("crm_delete_contact",
             {"contact_business_id": created["id"]}, key=key)
    assert r.status_code == 403
    assert r.json()["error"]["data"]["code"] == "forbidden_scope"
    r = call("crm_create_contact", {"business_id": s["b"]}, key=key)
    assert r.status_code == 403
    assert r.json()["error"]["data"]["code"] == "business_mismatch"
    # Cross-business contact id = not_found, no existence leak.
    beta_contact = ok("crm_create_contact",
                      {"business_id": s["b"], "first_name": "Beta",
                       "email": f"beta-{s['suffix']}@example.hu"})
    r = call("crm_update_contact",
             {"business_id": s["a"],
              "contact_business_id": beta_contact["id"],
              "lifecycle_stage": "customer"})
    assert r.status_code == 404
    assert r.json()["error"]["data"]["code"] == "not_found"
    # Cross-business tag id on create = validation failure.
    r = call("crm_create_contact",
             {"business_id": s["a"],
              "email": f"x-{s['suffix']}@example.hu",
              "tag_ids": [s["beta_tag"]]})
    assert r.status_code == 422
    # Writes require one business: "all" rejected for multi-business
    # owner without a target.
    r = call("crm_create_contact",
             {"business_id": "all",
              "email": f"all-{s['suffix']}@example.hu"})
    assert r.status_code == 422


def test_chatbot_shares_registry_and_confirm_pause():
    s = seed()
    from app.chat_service import offered_tools
    db = SessionLocal()
    owner = db.get(User, s["owner_id"])
    caller = mcp_service.user_caller(db, owner, source="chatbot",
                                     business_id=s["a"])
    offered = [t.name for t in offered_tools(db, caller)]
    assert set(P2) <= set(offered)
    contact = make_contact()
    # Confirm-tier tool pauses with the exact preview, executes nothing.
    try:
        mcp_service.execute_tool(
            db, caller, "crm_delete_contact",
            {"business_id": s["a"],
             "contact_business_id": contact["id"]})
        raise AssertionError("expected PendingConfirmation")
    except mcp_service.PendingConfirmation as pending:
        assert pending.tier == "confirm"
        assert pending.preview["contact_business_id"] == contact["id"]
        assert "linked" in pending.preview
    db.commit()
    assert db.get(ContactBusiness, contact["id"]).deleted_at is None
    result = mcp_service.execute_tool(
        db, caller, "crm_delete_contact",
        {"business_id": s["a"],
         "contact_business_id": contact["id"]}, confirmed=True)
    assert result["soft_deleted"] is True
    db.commit(); db.close()


def test_bulk_rate_limit_and_audit_redaction():
    s = seed()
    contact = make_contact(email=f"audit-{s['suffix']}@example.hu")
    db = SessionLocal()
    logs = db.query(McpCallLog).filter_by(
        tool_name="crm_create_contact").order_by(
        McpCallLog.created_at.desc()).limit(5).all()
    assert logs
    assert f"audit-{s['suffix']}@example.hu" not in json.dumps(
        [log.args_summary for log in logs])
    db.close()
    # Bulk class: 2 executions/min per credential. Previews (dry-run
    # + confirm) are reads and never consume the bulk budget, so the
    # dry-run -> confirm -> execute flow cannot rate-limit itself.
    mcp_service._rate_hits.clear()
    args = {"business_id": s["a"], "action": "set_lifecycle",
            "lifecycle_stage": "lead",
            "contact_business_ids": [contact["id"]]}
    for _ in range(3):
        r = call("crm_bulk_contacts", {**args, "dry_run": True},
                 clear_rate=False)
        assert r.status_code == 200, r.text
    for stage in ("mql", "sql"):
        first = ok("crm_bulk_contacts",
                   {**args, "lifecycle_stage": stage}, clear_rate=False)
        done = ok("crm_bulk_contacts",
                  {**args, "lifecycle_stage": stage,
                   "confirmation_token": first["confirmation_token"]},
                  clear_rate=False)
        assert done["succeeded"] == 1
    first = ok("crm_bulk_contacts",
               {**args, "lifecycle_stage": "customer"},
               clear_rate=False)
    r = call("crm_bulk_contacts",
             {**args, "lifecycle_stage": "customer",
              "confirmation_token": first["confirmation_token"]},
             clear_rate=False)
    assert r.status_code == 429
    assert r.json()["error"]["data"]["code"] == "rate_limited"
    mcp_service._rate_hits.clear()
