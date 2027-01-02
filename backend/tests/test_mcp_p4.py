"""MCP P4 automations tools: catalog, structured/NL draft creation
(fake AI, never auto-publish), node/condition edits round-tripping the
canvas steps JSON, validate/simulate, publish/pause/enroll confirm
guardrails (structured publish errors, exact reach/enroll counts,
re-entry + conditions, pause-first live edits), clone/delete,
permission/scope/isolation, disabled hidden+rejected, chatbot confirm
pause, audit redaction. Shared-DB suite: own users/businesses/data,
fake AI transport (no network)."""
import json, os, tempfile, uuid
os.environ.setdefault(
    "DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault(
    "SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app import ai_service, mcp_service
from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.main import app
from app.mcp_registry import REGISTRY, get_tool
from app.models import (Automation, AutomationEnrollment, Business,
                        Contact, ContactBusiness, EmailTemplate,
                        McpBusinessSettings, McpCallLog, McpSettings,
                        McpToolSetting, Membership, Pipeline,
                        PipelineStage, SendingAccount, Tag, User)
from app.security import create_access_token, hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
_state = {}

# name -> tier (all group automations, scope automations.edit, write)
P4 = {
    "crm_create_automation_from_description": "confirm",
    "crm_create_automation": "auto",
    "crm_update_automation": "auto",
    "crm_edit_automation_nodes": "auto",
    "crm_edit_automation_conditions": "auto",
    "crm_publish_automation": "confirm",
    "crm_pause_automation": "confirm",
    "crm_enroll_in_automation": "confirm",
    "crm_clone_automation_template": "confirm",
    "crm_delete_automation": "confirm",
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
        users[role] = User(email=f"p4-{role}-{suffix}@test.hu",
                           name=f"P4 {role}",
                           password_hash=hash_password("Password123!"))
    a = Business(name=f"P4 Alpha {suffix}", slug=f"p4-alpha-{suffix}",
                 timezone="Europe/Budapest")
    b = Business(name=f"P4 Beta {suffix}", slug=f"p4-beta-{suffix}")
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
    stage = PipelineStage(business_id=a.id, pipeline_id=pipe.id,
                          name="Demo", sort_order=1, probability=50)
    account = SendingAccount(business_id=a.id, name="Alpha sender",
                             from_name="Alpha",
                             from_email=f"sender-{suffix}@alpha.hu",
                             daily_limit=50)
    beta_account = SendingAccount(business_id=b.id, name="Beta sender",
                                  from_name="Beta",
                                  from_email=f"sender-{suffix}@beta.hu",
                                  daily_limit=50)
    template = EmailTemplate(business_id=a.id, name=f"Intro {suffix}",
                             subject="Intro", body_text="Hello",
                             visibility="shared",
                             created_by_user_id=users["owner"].id)
    beta_template = EmailTemplate(business_id=b.id, name="Beta tpl",
                                  subject="Beta", body_text="Beta",
                                  visibility="shared",
                                  created_by_user_id=users["owner"].id)
    tag = Tag(business_id=a.id, name=f"Welcomed {suffix}")
    db.add_all([stage, account, beta_account, template, beta_template,
                tag]); db.flush()

    def contact(business_id, name, lifecycle="lead"):
        person = Contact(first_name=name, last_name=suffix,
                         email=f"{name.lower()}-{suffix}@example.hu")
        db.add(person); db.flush()
        cb = ContactBusiness(business_id=business_id,
                             contact_id=person.id,
                             email_status="subscribed",
                             lifecycle_stage=lifecycle)
        db.add(cb); db.flush()
        return cb

    cbs = {"lead1": contact(a.id, "Anna"),
           "lead2": contact(a.id, "Bela"),
           "customer": contact(a.id, "Kata", lifecycle="customer"),
           "beta": contact(b.id, "Beta")}
    _state.update(
        suffix=suffix, a=a.id, b=b.id, stage=stage.id,
        account=account.id, beta_account=beta_account.id,
        template=template.id, beta_template=beta_template.id,
        tag=tag.id, cbs={k: v.id for k, v in cbs.items()},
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
    for label, scopes in (("key_edit", ["crm:automations.edit"]),
                          ("key_view", ["crm:automations.view"])):
        r = client.post(f"/api/v1/businesses/{a_id}/api-keys",
                        json={"name": f"p4 {label}", "scopes": scopes},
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
    r = rpc("tools/list", token=token, key=key)
    assert r.status_code == 200, r.text
    return [t["name"] for t in r.json()["result"]["tools"]]


def make_draft(**extra):
    s = seed()
    args = {"business_id": s["a"],
            "name": f"Auto {uuid.uuid4().hex[:6]}",
            "trigger_type": "contact_created",
            "steps": [{"type": "add_tag",
                       "config": {"tag_name": f"Welcomed {s['suffix']}"}}],
            **extra}
    return ok("crm_create_automation", args)


def test_catalog_metadata():
    seed()
    assert len(REGISTRY) == 124  # 81 through P3 + 10 P4 + 14 P5 + 13 P6 + 1 won-paid + 5 smart-links
    for name, tier in P4.items():
        tool = get_tool(name)
        assert tool is not None, name
        assert (tool.group, tool.scope, tool.read_write) == \
            ("automations", "automations.edit", "write"), name
        assert tool.approval_tier == tier, name
        assert tool.tier_floor == tier, name  # confirm floors hold
        assert tool.default_enabled is True, name
        assert tool.preview_handler is not None, name
    enroll = get_tool("crm_enroll_in_automation")
    assert enroll.rate_class_override == "send"
    assert enroll.require_idempotency is True
    # P1 reads still there, not duplicated.
    for name in ("crm_list_automations", "crm_get_automation",
                 "crm_validate_automation", "crm_simulate_automation",
                 "crm_automation_runs", "crm_automation_stats"):
        assert get_tool(name) is not None, name


def test_listing_by_role_and_disabled():
    s = seed()
    owner_tools = tool_names(token=s["owner_token"])
    assert set(P4) <= set(owner_tools)
    # sales/viewer hold automations.view only: no write tools listed.
    for role in ("sales", "viewer"):
        names = tool_names(token=s[f"{role}_token"])
        assert not (set(P4) & set(names)), role
        if role == "sales":  # sales holds automations.view
            assert "crm_list_automations" in names
    assert set(P4) <= set(tool_names(key=s["key_edit"]))
    assert not (set(P4) & set(tool_names(key=s["key_view"])))
    r = s["owner_client"].patch(
        "/api/v1/mcp/tools",
        json={"tool_name": "crm_publish_automation", "enabled": False},
        headers=H)
    assert r.status_code == 200, r.text
    try:
        assert "crm_publish_automation" not in tool_names(
            token=s["owner_token"])
        assert err("crm_publish_automation",
                   {"business_id": s["a"],
                    "automation_id": "x"}) == "tool_disabled"
    finally:
        s["owner_client"].patch(
            "/api/v1/mcp/tools",
            json={"tool_name": "crm_publish_automation",
                  "enabled": None}, headers=H)
    assert "crm_publish_automation" in tool_names(
        token=s["owner_token"])


def test_create_structured_graph_roundtrip_and_invalid():
    s = seed()
    steps = [
        {"type": "send_custom_email",
         "config": {"subject": "Welcome {{first_name}}",
                    "body_text": "Hello and welcome.",
                    "sending_account_id": s["account"]}},
        {"type": "wait",
         "config": {"mode": "event", "event": "reply",
                    "timeout_days": 3,
                    "event_steps": [
                        {"type": "add_tag",
                         "config": {"tag_name": "Replied"}}],
                    "timeout_steps": [
                        {"type": "create_next_action",
                         "config": {"title": "Follow up",
                                    "due_in_days": 0}}]}},
        {"type": "branch",
         "config": {"conditions": {"match": "all", "conditions": [
                        {"field": "lifecycle", "op": "eq",
                         "value": "customer"}]},
                    "then_steps": [
                        {"type": "send_email",
                         "config": {"template_id": s["template"],
                                    "subject_override": "Thanks!",
                                    "sending_account_id": s["account"]}}],
                    "else_steps": [
                        {"type": "notify",
                         "config": {"target": "owner",
                                    "title": "Not a customer yet"}}]}},
        {"type": "goal",
         "config": {"conditions": {"match": "all", "conditions": [
             {"field": "lifecycle", "op": "eq", "value": "customer"}]}}},
    ]
    draft = make_draft(steps=steps, reentry_policy="cooldown",
                       cooldown_days=7)
    assert draft["status"] == "draft" and draft["created"] is True
    assert draft["validation"] == {"valid": True, "errors": []}
    fetched = ok("crm_get_automation",
                 {"business_id": s["a"], "automation_id": draft["id"]})
    assert fetched["steps"] == steps  # canvas JSON round-trips losslessly
    # Create can never activate; publish is the confirm gate.
    assert err("crm_create_automation",
               {"business_id": s["a"], "name": "Sneaky",
                "status": "active", "trigger_type": "manual",
                "steps": []}) == "validation_failed"
    # Structurally invalid graph is rejected, nothing saved.
    assert err("crm_create_automation",
               {"business_id": s["a"], "name": "Broken",
                "trigger_type": "manual",
                "steps": [{"type": "teleport", "config": {}}]}) == \
        "validation_failed"
    # Missing reference: draft saves with structured validation errors,
    # publish is blocked with node-pinned errors.
    broken = make_draft(steps=[
        {"type": "send_email",
         "config": {"template_id": "missing-template"}}])
    assert broken["validation"]["valid"] is False
    assert any(e["field"] == "template_name"
               and e["step_path"] == [0]
               for e in broken["validation"]["errors"])
    r = call("crm_publish_automation",
             {"business_id": s["a"], "automation_id": broken["id"]})
    assert r.status_code == 422, r.text
    data = r.json()["error"]["data"]
    assert data["code"] == "validation_failed"
    assert data["errors"], data  # details flattened into error.data
    still = ok("crm_get_automation",
               {"business_id": s["a"], "automation_id": broken["id"]})
    assert still["status"] == "draft"


def _ai_transport(content):
    def transport(payload, headers, timeout):
        return {"choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                          "total_tokens": 15, "cost": 0.00005}}
    return transport


def test_create_from_description_fake_ai_never_publishes():
    s = seed()
    settings = get_settings()
    old_key = settings.openrouter_api_key
    generated = {
        "name": "New lead follow-up",
        "description": "Intro email, wait for reply, task if none.",
        "trigger_type": "contact_created", "trigger_config": {},
        "conditions": {"match": "all", "conditions": []},
        "steps": [
            {"type": "send_custom_email",
             "config": {"subject": "Welcome",
                        "body_text": "Hello, thanks for joining."}},
            {"type": "wait",
             "config": {"mode": "event", "event": "reply",
                        "timeout_days": 3, "event_steps": [],
                        "timeout_steps": [
                            {"type": "create_next_action",
                             "config": {"title": "No reply - follow up",
                                        "due_in_days": 0}}]}}],
        "reentry_policy": "cooldown", "cooldown_days": 30}
    settings.openrouter_api_key = "test-key"
    ai_service.set_transport(_ai_transport(json.dumps(generated)))
    try:
        done, first = confirm(
            "crm_create_automation_from_description",
            {"business_id": s["a"],
             "description": "new lead -> intro email -> wait 3 days "
                            "for reply -> no reply = task for me"})
    finally:
        ai_service.set_transport(None)
        settings.openrouter_api_key = old_key
    assert first["preview"]["draft_only"] is True
    assert first["preview"]["never_auto_publishes"] is True
    assert done["status"] == "draft" and done["created"] is True
    assert done["validation"]["valid"] is True
    assert done["steps"][1]["config"]["timeout_days"] == 3
    # Validate + simulate the NL draft before publish is offered.
    valid = ok("crm_validate_automation",
               {"business_id": s["a"], "automation_id": done["id"]})
    assert valid["valid"] is True
    db = SessionLocal()
    enrollments_before = db.query(AutomationEnrollment).filter_by(
        automation_id=done["id"]).count()
    db.close()
    sim = ok("crm_simulate_automation",
             {"business_id": s["a"], "automation_id": done["id"],
              "contact_business_id": s["cbs"]["lead1"]})
    assert sim["simulated"] is True and sim["steps"]
    db = SessionLocal()
    assert db.query(AutomationEnrollment).filter_by(
        automation_id=done["id"]).count() == enrollments_before
    assert db.get(Automation, done["id"]).status == "draft"
    db.close()


def test_create_from_description_not_configured_and_invalid_ai():
    s = seed()
    settings = get_settings()
    old_key = settings.openrouter_api_key
    settings.openrouter_api_key = ""
    ai_service.set_transport(None)
    try:
        done, first = confirm(
            "crm_create_automation_from_description",
            {"business_id": s["a"],
             "description": "tag new leads and notify me"})
    finally:
        settings.openrouter_api_key = old_key
    assert first["preview"]["ai_configured"] is False
    assert done["status"] == "not_configured"
    assert done["created"] is False
    # Structurally invalid AI graph: rejected, nothing saved.
    db = SessionLocal()
    before = db.query(Automation).filter_by(business_id=s["a"]).count()
    db.close()
    settings.openrouter_api_key = "test-key"
    ai_service.set_transport(_ai_transport(json.dumps({
        "name": "Bad", "trigger_type": "manual",
        "steps": [{"type": "launch_missiles", "config": {}}]})))
    try:
        first = ok("crm_create_automation_from_description",
                   {"business_id": s["a"],
                    "description": "do something impossible"})
        r = call("crm_create_automation_from_description",
                 {"business_id": s["a"],
                  "description": "do something impossible",
                  "confirmation_token": first["confirmation_token"]})
        assert r.status_code == 422, r.text
        assert r.json()["error"]["data"]["errors"]
    finally:
        ai_service.set_transport(None)
        settings.openrouter_api_key = old_key
    db = SessionLocal()
    assert db.query(Automation).filter_by(
        business_id=s["a"]).count() == before
    db.close()


def test_update_edit_nodes_and_conditions():
    s = seed()
    draft = make_draft(steps=[
        {"type": "send_custom_email",
         "config": {"subject": "Hi", "body_text": "Hello"}},
        {"type": "branch",
         "config": {"conditions": {"match": "all", "conditions": [
                        {"field": "lead_score", "op": "gt",
                         "value": 50}]},
                    "then_steps": [{"type": "notify",
                                    "config": {"target": "owner"}}],
                    "else_steps": []}}])
    aid = draft["id"]
    updated = ok("crm_update_automation",
                 {"business_id": s["a"], "automation_id": aid,
                  "name": "Renamed flow", "reentry_policy": "once"})
    assert updated["name"] == "Renamed flow"
    assert updated["reentry_policy"] == "once"
    # Node edits: set sender, insert into branch column, duplicate,
    # move, remove, clear sender with null.
    edited = ok("crm_edit_automation_nodes",
                {"business_id": s["a"], "automation_id": aid,
                 "operations": [
                     {"op": "replace", "path": [0],
                      "config": {"sending_account_id": s["account"],
                                 "subject_override": "Override"}},
                     {"op": "add", "parent_path": [1, "else"], "index": 0,
                      "step": {"type": "add_tag",
                               "config": {"tag_name": "Cold"}}},
                     {"op": "add", "parent_path": [], "index": 2,
                      "step": {"type": "wait",
                               "config": {"mode": "delay", "days": 2}}},
                     {"op": "duplicate", "path": [2]},
                     {"op": "move", "path": [3], "to_index": 2},
                     {"op": "remove", "path": [3]}]})
    steps = edited["steps"]
    assert steps[0]["config"]["sending_account_id"] == s["account"]
    assert steps[1]["config"]["else_steps"][0]["type"] == "add_tag"
    assert steps[2]["type"] == "wait" and len(steps) == 3
    cleared = ok("crm_edit_automation_nodes",
                 {"business_id": s["a"], "automation_id": aid,
                  "operations": [
                      {"op": "replace", "path": [0],
                       "config": {"sending_account_id": None}}]})
    assert "sending_account_id" not in cleared["steps"][0]["config"]
    assert err("crm_edit_automation_nodes",
               {"business_id": s["a"], "automation_id": aid,
                "operations": [{"op": "remove", "path": [99]}]}) == \
        "validation_failed"
    # Condition edits: entry gate rows/groups + branch node conditions.
    cond = ok("crm_edit_automation_conditions",
              {"business_id": s["a"], "automation_id": aid,
               "operations": [
                   {"op": "add_row",
                    "condition": {"field": "lifecycle", "op": "eq",
                                  "value": "lead"}},
                   {"op": "add_group",
                    "group": {"match": "any", "conditions": [
                        {"field": "lead_score", "op": "gt",
                         "value": 10}]}},
                   {"op": "set_match", "match": "all"}]})
    assert cond["conditions"]["conditions"][0]["field"] == "lifecycle"
    assert cond["conditions"]["groups"][0]["match"] == "any"
    branch = ok("crm_edit_automation_conditions",
                {"business_id": s["a"], "automation_id": aid,
                 "node_path": [1],
                 "operations": [
                     {"op": "replace_row", "index": 0,
                      "condition": {"field": "lead_score", "op": "gte",
                                    "value": 80}}]})
    node_cond = branch["steps"][1]["config"]["conditions"]
    assert node_cond["conditions"][0]["value"] == 80
    # Full-graph update replaces steps wholesale.
    replaced = ok("crm_update_automation",
                  {"business_id": s["a"], "automation_id": aid,
                   "steps": [{"type": "end", "config": {}}],
                   "conditions": {"match": "all", "conditions": []}})
    assert replaced["steps"] == [{"type": "end", "config": {}}]


def test_publish_pause_enroll_flow():
    s = seed()
    draft = make_draft(
        conditions={"match": "all", "conditions": [
            {"field": "lifecycle", "op": "eq", "value": "lead"}]},
        reentry_policy="once",
        steps=[{"type": "add_tag",
                "config": {"tag_name": f"Welcomed {s['suffix']}"}},
               {"type": "create_next_action",
                "config": {"title": "Say hello", "due_in_days": 1}}])
    aid = draft["id"]
    # Enroll into a draft is refused.
    assert err("crm_enroll_in_automation",
               {"business_id": s["a"], "automation_id": aid,
                "contact_business_ids": [s["cbs"]["lead1"]]}) == \
        "validation_failed"
    # Publish needs confirm; preview reach is exact (2 leads of 3).
    first = ok("crm_publish_automation",
               {"business_id": s["a"], "automation_id": aid,
                "contact_business_id": s["cbs"]["lead1"]})
    assert first["confirmation_required"] is True
    preview = first["preview"]
    assert preview["validation"]["valid"] is True
    assert preview["audience_reach"] == {
        "contacts_total": 3, "contacts_matching": 2,
        "conditions_empty": False}
    assert preview["simulate"]["simulated"] is True
    assert ok("crm_get_automation",
              {"business_id": s["a"],
               "automation_id": aid})["status"] == "draft"
    published = ok("crm_publish_automation",
                   {"business_id": s["a"], "automation_id": aid,
                    "contact_business_id": s["cbs"]["lead1"],
                    "confirmation_token": first["confirmation_token"]})
    assert published["status"] == "active"
    # Live graph edits are pause-first.
    assert err("crm_edit_automation_nodes",
               {"business_id": s["a"], "automation_id": aid,
                "operations": [{"op": "remove", "path": [0]}]}) == \
        "validation_failed"
    assert err("crm_update_automation",
               {"business_id": s["a"], "automation_id": aid,
                "steps": []}) == "validation_failed"
    # Enroll: conditions + re-entry counted exactly in preview.
    enroll_args = {"business_id": s["a"], "automation_id": aid,
                   "contact_business_ids": [s["cbs"]["lead1"],
                                            s["cbs"]["lead2"],
                                            s["cbs"]["customer"]]}
    done, first = confirm("crm_enroll_in_automation", enroll_args)
    assert first["preview"]["counts"] == {
        "requested": 3, "eligible": 2, "skipped_conditions": 1,
        "skipped_reentry": 0}
    assert done["enrolled"] == 2
    assert {r["outcome"] for r in done["results"]} == \
        {"enrolled", "skipped_conditions"}
    again, first = confirm(
        "crm_enroll_in_automation",
        {"business_id": s["a"], "automation_id": aid,
         "contact_business_ids": [s["cbs"]["lead1"]]})
    assert first["preview"]["counts"]["skipped_reentry"] == 1
    assert again["enrolled"] == 0
    # Pause holds, resume continues; enroll while paused refused.
    paused, _ = confirm("crm_pause_automation",
                        {"business_id": s["a"], "automation_id": aid,
                         "action": "pause"})
    assert paused["status"] == "paused"
    assert err("crm_enroll_in_automation",
               {"business_id": s["a"], "automation_id": aid,
                "contact_business_ids": [s["cbs"]["lead2"]]}) == \
        "validation_failed"
    resumed, _ = confirm("crm_pause_automation",
                         {"business_id": s["a"], "automation_id": aid,
                          "action": "resume"})
    assert resumed["status"] == "active"
    runs = ok("crm_automation_runs",
              {"business_id": s["a"], "automation_id": aid})
    assert runs["total"] >= 2
    stats = ok("crm_automation_stats", {"business_id": s["a"]})
    assert stats["items"]


def test_pause_holds_waiting_enrollment():
    s = seed()
    draft = make_draft(steps=[
        {"type": "wait", "config": {"mode": "delay", "days": 5}},
        {"type": "notify", "config": {"target": "owner"}}])
    confirm("crm_publish_automation",
            {"business_id": s["a"], "automation_id": draft["id"]})
    done, _ = confirm("crm_enroll_in_automation",
                      {"business_id": s["a"],
                       "automation_id": draft["id"],
                       "contact_business_ids": [s["cbs"]["lead1"]]})
    assert done["results"][0]["run_status"] == "waiting"
    paused, first = confirm("crm_pause_automation",
                            {"business_id": s["a"],
                             "automation_id": draft["id"],
                             "action": "pause"})
    assert first["preview"]["enrollments"]["waiting"] == 1
    assert paused["status"] == "paused"
    db = SessionLocal()
    enrollment = db.query(AutomationEnrollment).filter_by(
        automation_id=draft["id"]).first()
    assert enrollment.status == "waiting"  # held, not cancelled
    db.close()


def test_clone_and_delete():
    s = seed()
    cloned, first = confirm("crm_clone_automation_template",
                            {"business_id": s["a"],
                             "template_key": "trial_ending"})
    assert cloned["status"] == "draft"
    assert cloned["template_key"] == "trial_ending"
    assert "trial_ending" in first["preview"]["available_templates"]
    src = make_draft()
    copy_, _ = confirm("crm_clone_automation_template",
                       {"business_id": s["a"],
                        "automation_id": src["id"]})
    assert copy_["status"] == "draft"
    assert copy_["name"].endswith("(copy)")
    assert copy_["steps"] == src["steps"]
    assert err("crm_clone_automation_template",
               {"business_id": s["a"],
                "template_key": "nope"}) == "not_found"
    deleted, first = confirm("crm_delete_automation",
                             {"business_id": s["a"],
                              "automation_id": copy_["id"]})
    assert deleted["deleted"] is True and deleted["soft_delete"] is True
    assert err("crm_get_automation",
               {"business_id": s["a"],
                "automation_id": copy_["id"]}) == "not_found"
    listed = ok("crm_list_automations", {"business_id": s["a"]})
    assert copy_["id"] not in [i["id"] for i in listed["items"]]


def test_permission_scope_and_isolation():
    s = seed()
    draft = make_draft()
    # Role without automations.edit cannot write (direct call too).
    for role in ("sales", "viewer"):
        code = err("crm_create_automation",
                   {"business_id": s["a"], "name": "Nope",
                    "trigger_type": "manual", "steps": []},
                   token=s[f"{role}_token"])
        assert code in ("forbidden_permission", "forbidden_scope"), code
    # API key scope caps: view-only key cannot write, edit key can.
    code = err("crm_create_automation",
               {"business_id": s["a"], "name": "Nope",
                "trigger_type": "manual", "steps": []}, key=s["key_view"])
    assert code in ("forbidden_permission", "forbidden_scope"), code
    via_key = ok("crm_create_automation",
                 {"business_id": s["a"], "name": "Via key",
                  "trigger_type": "manual", "steps": []},
                 key=s["key_edit"])
    assert via_key["status"] == "draft"
    # Cross-business: automation of A addressed under B is not_found.
    assert err("crm_publish_automation",
               {"business_id": s["b"],
                "automation_id": draft["id"]}) == "not_found"
    assert err("crm_delete_automation",
               {"business_id": s["b"],
                "automation_id": draft["id"]}) == "not_found"
    # Cross-business references fail publish validation on the draft.
    foreign = make_draft(steps=[
        {"type": "send_email",
         "config": {"template_id": s["beta_template"],
                    "sending_account_id": s["beta_account"]}}])
    fields = {e["field"] for e in foreign["validation"]["errors"]}
    assert "template_name" in fields
    assert "sending_account_id" in fields
    assert err("crm_publish_automation",
               {"business_id": s["a"],
                "automation_id": foreign["id"]}) == "validation_failed"
    # Enrolling another business's contact is not_found.
    confirm("crm_publish_automation",
            {"business_id": s["a"], "automation_id": draft["id"]})
    assert err("crm_enroll_in_automation",
               {"business_id": s["a"], "automation_id": draft["id"],
                "contact_business_ids": [s["cbs"]["beta"]]}) == \
        "not_found"


def test_chatbot_shares_registry_and_confirm_pause():
    s = seed()
    from app.chat_service import offered_tools
    db = SessionLocal()
    owner = db.get(User, s["owner_id"])
    caller = mcp_service.user_caller(db, owner, source="chatbot",
                                     business_id=s["a"])
    offered = [t.name for t in offered_tools(db, caller)]
    assert set(P4) <= set(offered)
    draft = make_draft()
    try:
        mcp_service.execute_tool(
            db, caller, "crm_publish_automation",
            {"business_id": s["a"], "automation_id": draft["id"]})
        raise AssertionError("expected PendingConfirmation")
    except mcp_service.PendingConfirmation as pending:
        assert pending.tier == "confirm"
        assert pending.preview["validation"]["valid"] is True
    db.commit()
    assert db.get(Automation, draft["id"]).status == "draft"
    result = mcp_service.execute_tool(
        db, caller, "crm_publish_automation",
        {"business_id": s["a"], "automation_id": draft["id"]},
        confirmed=True)
    assert result["status"] == "active"
    db.commit(); db.close()


def test_audit_redaction():
    s = seed()
    draft = make_draft(name="Redaction check")
    confirm("crm_delete_automation",
            {"business_id": s["a"], "automation_id": draft["id"]})
    db = SessionLocal()
    logs = db.query(McpCallLog).filter(
        McpCallLog.tool_name.in_(list(P4))).order_by(
        McpCallLog.created_at.desc()).limit(30).all()
    assert logs
    blob = json.dumps([log.args_summary for log in logs])
    assert "Password123" not in blob
    assert "webhook_secret" not in blob
    db.close()
