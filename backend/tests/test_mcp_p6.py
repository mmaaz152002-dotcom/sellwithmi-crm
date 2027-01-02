"""MCP P6 admin/system tools: catalog, default-OFF (group enable is
not enough), admin-only tier (manager + API-key callers rejected and
unlisted), businesses/users/email-health/LLM/API-keys/webhooks/jobs/
audit/admin-logs/MCP-meta flows, one-time secret shown exactly once
(never in preview/list/audit/usage/idempotency/chat history), tier
floors, toggles via the meta tool, chatbot confirm pause.
Shared-DB suite: own users/businesses/data, resets MCP settings."""
import json, os, tempfile, uuid
from datetime import datetime, timedelta, timezone
os.environ.setdefault(
    "DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault(
    "SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

import app.ai_service as ai
import app.mcp_tools_admin as admin_tools
from app import mcp_service
from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.email_service import encrypt_secret
from app.main import app
from app.mcp_registry import REGISTRY, get_tool
from app.models import (ActionToken, ApiKey, AuditLog, Business,
                        ChatMessage, EmailConnection, EmailIdentity,
                        EmailIdentityAssignment, EmailJob,
                        McpBusinessSettings, McpCallLog,
                        McpIdempotencyRecord, McpSettings, McpToolSetting,
                        Membership, SystemLog, User, WebhookSubscription)
from app.security import create_access_token, hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
_state = {}
NOW = datetime.now(timezone.utc)
SENTINEL_SMTP = "SENTINEL-SMTP-PASSWORD-123"
SENTINEL_WEBHOOK = "whsec_SENTINEL-WEBHOOK-SECRET-123"

# name -> (group, scope)
P6 = {
    "crm_business_settings": ("admin", "settings.edit"),
    "crm_list_users": ("admin", "users.manage"),
    "crm_manage_user_role": ("admin", "users.manage"),
    "crm_email_connections_status": ("admin", "email.accounts.manage"),
    "crm_llm_settings": ("admin", "ai.view"),
    "crm_api_keys_status": ("admin", "api_keys.manage"),
    "crm_manage_api_key": ("admin", "api_keys.manage"),
    "crm_webhooks_status": ("admin", "api_keys.manage"),
    "crm_mcp_settings": ("admin", "settings.edit"),
    "crm_jobs_status": ("system", "audit.view"),
    "crm_audit_log": ("system", "audit.view"),
    "crm_admin_logs": ("system", "audit.view"),
    "crm_clear_admin_logs": ("system", "audit.view"),
}


def reset_mcp(master=True):
    db = SessionLocal()
    db.query(McpToolSetting).delete()
    db.query(McpBusinessSettings).delete()
    settings = db.query(McpSettings).filter_by(
        singleton_key="global").first()
    if not settings:
        settings = McpSettings(singleton_key="global")
        db.add(settings)
    settings.enabled = master
    settings.external_enabled = True
    settings.chatbot_enabled = True
    db.commit(); db.close()


def enable_tools(*names):
    s = seed()
    for name in names:
        r = s["owner_client"].patch(
            "/api/v1/mcp/tools",
            json={"tool_name": name, "enabled": True,
                  "approval_tier": None}, headers=H)
        assert r.status_code == 200, (name, r.text)


def enable_all_p6():
    enable_tools(*P6.keys())


def seed():
    if _state:
        return _state
    reset_mcp()
    suffix = uuid.uuid4().hex[:8]
    db = SessionLocal()
    users = {}
    for role in ("owner", "admin", "manager", "sales", "other",
                 "target", "invitee"):
        users[role] = User(
            email=f"p6-{role}-{suffix}@test.hu", name=f"P6 {role}",
            password_hash=hash_password("Password123!"))
    a = Business(name=f"P6 Alpha {suffix}", slug=f"p6-alpha-{suffix}",
                 timezone="Europe/Budapest", currency="EUR")
    b = Business(name=f"P6 Beta {suffix}", slug=f"p6-beta-{suffix}",
                 currency="EUR")
    c = Business(name=f"P6 Gamma {suffix}", slug=f"p6-gamma-{suffix}",
                 currency="EUR")
    db.add_all([*users.values(), a, b, c]); db.flush()
    db.add_all([
        Membership(user_id=users["owner"].id, business_id=a.id,
                   role="owner"),
        Membership(user_id=users["owner"].id, business_id=b.id,
                   role="owner"),
        Membership(user_id=users["admin"].id, business_id=a.id,
                   role="admin"),
        Membership(user_id=users["manager"].id, business_id=a.id,
                   role="manager"),
        Membership(user_id=users["manager"].id, business_id=b.id,
                   role="manager"),
        Membership(user_id=users["sales"].id, business_id=a.id,
                   role="sales"),
        Membership(user_id=users["other"].id, business_id=c.id,
                   role="owner"),
        Membership(user_id=users["target"].id, business_id=a.id,
                   role="viewer")])
    conn = EmailConnection(
        name=f"P6 SMTP {suffix}", provider="smtp", host="smtp.test.hu",
        port=587, username="smtp-user-sentinel",
        password_encrypted=encrypt_secret(SENTINEL_SMTP),
        health_status="ok", health_message="Connection OK",
        last_checked_at=NOW)
    db.add(conn); db.flush()
    ident = EmailIdentity(connection_id=conn.id, name="P6 sender",
                          from_name="P6", from_email=f"send-{suffix}@test.hu",
                          signature="secret-ish signature body",
                          health_status="ok")
    db.add(ident); db.flush()
    db.add(EmailIdentityAssignment(
        identity_id=ident.id, business_id=a.id, can_campaign=True,
        can_transactional=True, is_default_campaign=True,
        is_default_transactional=True))
    hook = WebhookSubscription(
        business_id=a.id, name=f"P6 hook {suffix}",
        url="https://example.hu/hook",
        events=json.dumps(["contact.created"]),
        secret_encrypted=encrypt_secret(SENTINEL_WEBHOOK),
        secret_prefix=SENTINEL_WEBHOOK[:14], is_active=True)
    job = EmailJob(business_id=a.id, job_type="campaign_send",
                   dedupe_key=f"p6-job-{suffix}", status="failed",
                   attempts=3, last_error="SMTP refused password=hunter2")
    db.add_all([hook, job]); db.flush()
    logs = {}
    for label, bid in (("a", a.id), ("b", b.id), ("c", c.id),
                       ("global", None)):
        row = SystemLog(
            level="error", source="email",
            message=f"P6 log {label} {suffix} token=abc123secret",
            business_id=bid, fingerprint=f"p6-{label}-{suffix}",
            occurrence_count=2, first_seen_at=NOW, last_seen_at=NOW)
        db.add(row); logs[label] = row
    db.flush()
    _state.update(
        suffix=suffix, a=a.id, b=b.id, c=c.id, conn=conn.id,
        ident=ident.id, hook=hook.id,
        log_a=logs["a"].id, log_c=logs["c"].id,
        log_global=logs["global"].id,
        **{f"{r}_id": u.id for r, u in users.items()},
        **{f"{r}_email": u.email for r, u in users.items()},
        **{f"{r}_token": create_access_token(u.id)
           for r, u in users.items()})
    db.commit(); db.close()
    client = TestClient(app)
    r = client.post("/api/v1/auth/login",
                    json={"email": _state["owner_email"],
                          "password": "Password123!"})
    assert r.status_code == 200, r.text
    _state["owner_client"] = client
    r = client.post(f"/api/v1/businesses/{_state['a']}/api-keys",
                    json={"name": "p6 mcp key", "scopes": ["mcp"]},
                    headers=H)
    assert r.status_code == 201, r.text
    _state["key_mcp"] = r.json()["api_key"]
    _state["key_id"] = r.json()["id"]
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
    assert first["approval_tier"] == "admin-only", (name, first)
    assert first["preview"], (name, first)
    done = ok(name, {**args,
                     "confirmation_token": first["confirmation_token"]},
              **kw)
    return done, first


def tool_names(token=None, key=None):
    s = seed()
    r = rpc("tools/list",
            token=token or (None if key else s["owner_token"]), key=key)
    assert r.status_code == 200, r.text
    return [t["name"] for t in r.json()["result"]["tools"]]


def blob(value):
    return json.dumps(value, default=str)


# ------------------------------------------------------------------ tests
def test_catalog_all_admin_only_default_off():
    seed()
    assert len(REGISTRY) == 124  # 105 through P5 + 13 P6 + 1 won-paid + 5 smart-links
    for name, (group, scope) in P6.items():
        tool = get_tool(name)
        assert tool is not None, name
        assert (tool.group, tool.scope) == (group, scope), name
        assert tool.approval_tier == "admin-only", name
        assert tool.tier_floor == "admin-only", name
        assert tool.default_enabled is False, name
        if tool.write_actions:
            assert tool.write_tier == "admin-only", name
            assert tool.write_tier_floor == "admin-only", name
    assert get_tool("crm_manage_api_key").sensitive_result is True
    assert get_tool("crm_webhooks_status").sensitive_result is True
    # P0 proof tools keep their catalog tier, still default off.
    assert get_tool("crm_health").default_enabled is False
    assert get_tool("crm_list_businesses").default_enabled is False


def test_default_off_group_enable_not_enough():
    s = seed(); reset_mcp(master=True)
    names = tool_names()
    assert not (set(P6) & set(names)), names
    assert err("crm_list_users", {"business_id": s["a"]}) == \
        "tool_disabled"
    # Enabling the admin/system GROUPS alone must not expose them.
    for group in ("admin", "system"):
        r = s["owner_client"].patch(
            "/api/v1/mcp/tools",
            json={"group": group, "enabled": True}, headers=H)
        assert r.status_code == 200, r.text
    names = tool_names()
    assert not (set(P6) & set(names)), names
    assert err("crm_audit_log", {"business_id": s["a"]}) == \
        "tool_disabled"
    # Explicit tool-level enable exposes exactly that tool.
    enable_tools("crm_list_users")
    names = tool_names()
    assert "crm_list_users" in names
    assert "crm_audit_log" not in names
    enable_all_p6()


def test_admin_only_manager_and_api_key_rejected():
    s = seed(); reset_mcp(); enable_all_p6()
    # Manager holds email.accounts.manage + ai.view but is not
    # owner/admin: unlisted + rejected.
    manager_names = tool_names(token=s["manager_token"])
    assert not (set(P6) & set(manager_names)), manager_names
    assert err("crm_email_connections_status",
               {"business_id": s["a"]},
               token=s["manager_token"]) == "forbidden_permission"
    assert err("crm_llm_settings", {"action": "get",
                                    "business_id": s["a"]},
               token=s["manager_token"]) == "forbidden_permission"
    assert err("crm_list_users", {"business_id": s["a"]},
               token=s["sales_token"]) == "forbidden_permission"
    # API key with the all-powerful mcp scope: never admin-only.
    key_names = tool_names(key=s["key_mcp"])
    assert not (set(P6) & set(key_names)), key_names
    for name, args in (
            ("crm_list_users", {"business_id": s["a"]}),
            ("crm_manage_api_key",
             {"business_id": s["a"], "action": "create",
              "name": "evil", "scopes": ["mcp"]}),
            ("crm_mcp_settings", {"action": "get"}),
            ("crm_audit_log", {"business_id": s["a"]})):
        assert err(name, args, key=s["key_mcp"]) == \
            "forbidden_permission", name
    # Admin (not just owner) JWT works.
    done, _ = confirm("crm_list_users", {"business_id": s["a"]},
                      token=s["admin_token"])
    assert done["total"] >= 5


def test_businesses_get_create_update_isolation():
    s = seed(); reset_mcp(); enable_all_p6()
    done, _ = confirm("crm_business_settings", {"action": "get"})
    ids = {b["id"] for b in done["items"]}
    assert {s["a"], s["b"]} <= ids and s["c"] not in ids
    slug = f"p6-new-{s['suffix']}"
    done, first = confirm(
        "crm_business_settings",
        {"action": "create", "name": f"P6 New {s['suffix']}",
         "slug": slug, "currency": "huf",
         "timezone": "Europe/Budapest"})
    assert first["preview"]["creator_role"] == "owner"
    new_id = done["business"]["id"]
    assert done["business"]["currency"] == "HUF"
    assert done["business"]["role"] == "owner"
    db = SessionLocal()
    assert db.query(Membership).filter_by(
        user_id=s["owner_id"], business_id=new_id,
        role="owner").count() == 1
    db.close()
    # Duplicate slug fails at preview, before any token executes.
    assert err("crm_business_settings",
               {"action": "create", "name": "Dup", "slug": slug}) == \
        "idempotency_conflict"
    done, first = confirm(
        "crm_business_settings",
        {"action": "update", "business_id": new_id,
         "name": "P6 Renamed", "status": "archived"})
    assert done["business"]["name"] == "P6 Renamed"
    assert first["preview"]["changes"]["status"] == "archived"
    # Admin of Gamma cannot see or update Alpha.
    done, _ = confirm("crm_business_settings", {"action": "get"},
                      token=s["other_token"])
    assert {b["id"] for b in done["items"]} == {s["c"]}
    assert err("crm_business_settings",
               {"action": "update", "business_id": s["a"],
                "name": "Hijack"}, token=s["other_token"]) == \
        "not_found"


def test_users_list_invite_role_remove_guards():
    s = seed(); reset_mcp(); enable_all_p6()
    done, _ = confirm("crm_list_users",
                      {"business_id": s["a"], "role": "owner"})
    assert [u["email"] for u in done["items"]] == [s["owner_email"]]
    # Invite existing user -> immediate membership.
    done, _ = confirm(
        "crm_manage_user_role",
        {"action": "invite", "business_id": s["a"],
         "email": s["invitee_email"], "role": "sales"})
    assert done["added_existing_user"] is True
    assert done["member"]["role"] == "sales"
    assert err("crm_manage_user_role",
               {"action": "invite", "business_id": s["a"],
                "email": s["invitee_email"], "role": "sales"}) == \
        "idempotency_conflict"
    # Invite new user: token only in the (captured) email.
    captured = {}
    orig_send, orig_system = (admin_tools.send_system_email,
                              admin_tools.system_identity)
    admin_tools.system_identity = lambda db: object()
    admin_tools.send_system_email = (
        lambda db, to, subject, body: captured.update(
            to=to, body=body) or True)
    try:
        new_email = f"p6-new-{s['suffix']}@test.hu"
        done, first = confirm(
            "crm_manage_user_role",
            {"action": "invite", "business_id": s["a"],
             "email": new_email, "role": "viewer"})
    finally:
        admin_tools.send_system_email = orig_send
        admin_tools.system_identity = orig_system
    assert done["email_delivery"] == "sent_system_identity"
    assert "token=" in captured["body"]
    token_value = captured["body"].split("token=")[1].strip()
    assert token_value not in blob(done)
    assert token_value not in blob(first)
    db = SessionLocal()
    invite = db.query(ActionToken).filter_by(email=new_email).first()
    assert invite and invite.token_hash != token_value
    audit_blob = blob([r.details for r in db.query(AuditLog).filter(
        AuditLog.business_id == s["a"]).all()])
    assert token_value not in audit_blob
    db.close()
    # Role change + guards.
    done, _ = confirm(
        "crm_manage_user_role",
        {"action": "change_role", "business_id": s["a"],
         "user_id": s["target_id"], "role": "team"})
    assert done["member"]["role"] == "team"
    assert done["old_role"] == "viewer"
    # Admin cannot grant owner, change an owner, or self-remove.
    assert err("crm_manage_user_role",
               {"action": "change_role", "business_id": s["a"],
                "user_id": s["target_id"], "role": "owner"},
               token=s["admin_token"]) == "forbidden_permission"
    assert err("crm_manage_user_role",
               {"action": "change_role", "business_id": s["a"],
                "user_id": s["owner_id"], "role": "admin"},
               token=s["admin_token"]) == "forbidden_permission"
    assert err("crm_manage_user_role",
               {"action": "remove", "business_id": s["a"],
                "user_id": s["owner_id"]}) == "validation_failed"
    done, _ = confirm(
        "crm_manage_user_role",
        {"action": "remove", "business_id": s["a"],
         "user_id": s["invitee_id"]})
    assert done["removed"]["email"] == s["invitee_email"]


def test_email_status_health_no_secrets():
    s = seed(); reset_mcp(); enable_all_p6()
    done, first = confirm("crm_email_connections_status",
                          {"action": "status", "business_id": s["a"]})
    text = blob(done) + blob(first)
    assert SENTINEL_SMTP not in text
    assert "smtp-user-sentinel" not in text
    assert "secret-ish signature" not in text
    conn = next(c for c in done["connections"] if c["id"] == s["conn"])
    assert conn["has_password"] is True
    assert "username" not in conn and "password_encrypted" not in conn
    assert done["coverage_by_business"][s["a"]][
        "has_default_campaign"] is True
    # DNS + test-connection: preview performs no network call.
    calls = []
    orig_dns, orig_test = admin_tools.dns_check, \
        admin_tools.test_connection
    admin_tools.dns_check = lambda ident, selector=None: (
        calls.append("dns") or {"domain": "test.hu",
                                "spf": {"status": "ok"}})
    admin_tools.test_connection = lambda conn, ident=None: \
        calls.append("test")
    try:
        first = ok("crm_email_connections_status",
                   {"action": "dns_check", "business_id": s["a"],
                    "identity_id": s["ident"]})
        assert first["confirmation_required"] is True
        assert calls == []
        done = ok("crm_email_connections_status",
                  {"action": "dns_check", "business_id": s["a"],
                   "identity_id": s["ident"],
                   "confirmation_token":
                       first["confirmation_token"]})
        assert done["dns"]["spf"]["status"] == "ok"
        done, _ = confirm(
            "crm_email_connections_status",
            {"action": "test_connection", "business_id": s["a"],
             "connection_id": s["conn"]})
        assert done["ok"] is True
        assert done["health_status"] == "ok"
        assert calls == ["dns", "test"]
    finally:
        admin_tools.dns_check, admin_tools.test_connection = \
            orig_dns, orig_test


def test_llm_get_update_no_key():
    s = seed(); reset_mcp(); enable_all_p6()
    done, _ = confirm("crm_llm_settings",
                      {"action": "get", "target": "business",
                       "business_id": s["a"]})
    assert done["target"] == "business"
    assert isinstance(done["key_present"], bool)
    assert "openrouter" not in blob(done).lower() or \
        "OPENROUTER_API_KEY" in blob(done)  # setup hint only
    assert "sk-" not in blob(done)
    done, first = confirm(
        "crm_llm_settings",
        {"action": "update", "target": "business",
         "business_id": s["a"], "monthly_budget_microusd": 30000000,
         "task_configs": {"classify": {"model": "test/model-x",
                                       "temperature": 0.5}}})
    assert done["monthly_budget_microusd"] == 30000000
    assert done["task_configs"]["classify"]["model"] == "test/model-x"
    assert first["preview"]["changes"][
        "monthly_budget_microusd"] == 30000000
    done, _ = confirm(
        "crm_llm_settings",
        {"action": "update", "target": "global",
         "default_model": "test/global-model",
         "budget_alert_percent": 90})
    assert done["default_model"] == "test/global-model"
    # Wrong-scope field + key-setting attempt both rejected.
    assert err("crm_llm_settings",
               {"action": "update", "target": "global",
                "monthly_budget_microusd": 1}) == "validation_failed"
    assert err("crm_llm_settings",
               {"action": "update", "target": "global",
                "api_key": "sk-evil"}) == "validation_failed"
    assert err("crm_llm_settings",
               {"action": "update", "target": "business",
                "business_id": s["a"],
                "task_configs": {"nope": {"model": "x"}}}) == \
        "validation_failed"


def test_api_keys_lifecycle_secret_once():
    s = seed(); reset_mcp(); enable_all_p6()
    done, _ = confirm("crm_api_keys_status", {"business_id": s["a"]})
    assert SENTINEL_WEBHOOK not in blob(done)
    assert all("key_hash" not in k and "api_key" not in k
               for k in done["items"])
    args = {"action": "create", "business_id": s["a"],
            "name": f"p6 created {s['suffix']}",
            "scopes": ["crm:contacts.view"],
            "idempotency_key": f"p6-create-{s['suffix']}"}
    done, first = confirm("crm_manage_api_key", args)
    full = done["api_key"]
    assert full.startswith("crm_live_")
    assert full not in blob(first)  # preview never contains it
    assert done["secret_shown_once"] is True
    key_id = done["key"]["id"]
    # Idempotent replay: metadata only, secret stripped, no new key.
    replay = ok("crm_manage_api_key", args)
    assert replay["idempotent_replay"] is True
    assert full not in blob(replay)
    db = SessionLocal()
    assert db.query(ApiKey).filter_by(
        business_id=s["a"], name=args["name"]).count() == 1
    stored = blob([r.response_body for r in
                   db.query(McpIdempotencyRecord).all()])
    assert full not in stored
    audit_blob = blob([r.details for r in db.query(AuditLog).filter(
        AuditLog.business_id == s["a"]).all()])
    usage_blob = blob([r.args_summary for r in
                       db.query(McpCallLog).all()])
    assert full not in audit_blob and full not in usage_blob
    db.close()
    # Scope wider than the caller (admin lacks users.view) rejected.
    assert err("crm_manage_api_key",
               {"action": "create", "business_id": s["a"],
                "name": "wide", "scopes": ["crm:users.view"]},
               token=s["admin_token"]) == "forbidden_permission"
    # Rotate: old revoked, new secret once. Then revoke the new one.
    done, first = confirm(
        "crm_manage_api_key",
        {"action": "rotate", "business_id": s["a"], "key_id": key_id})
    rotated = done["api_key"]
    assert rotated != full and rotated not in blob(first)
    db = SessionLocal()
    assert db.get(ApiKey, key_id).revoked_at is not None
    db.close()
    done, _ = confirm(
        "crm_manage_api_key",
        {"action": "revoke", "business_id": s["a"],
         "key_id": done["key"]["id"]})
    assert done["key"]["is_active"] is False
    # Cross-business key id is not_found for Gamma's owner.
    assert err("crm_manage_api_key",
               {"action": "revoke", "business_id": s["c"],
                "key_id": key_id}, token=s["other_token"]) == \
        "not_found"


def test_webhooks_lifecycle_secret_once():
    s = seed(); reset_mcp(); enable_all_p6()
    done, _ = confirm("crm_webhooks_status",
                      {"action": "list", "business_id": s["a"]})
    assert SENTINEL_WEBHOOK not in blob(done)
    seeded = next(w for w in done["items"] if w["id"] == s["hook"])
    assert seeded["deliveries"]["total"] == 0
    args = {"action": "create", "business_id": s["a"],
            "name": f"p6 hook2 {s['suffix']}",
            "url": "https://example.hu/hook2",
            "events": ["deal.won"],
            "idempotency_key": f"p6-hook-{s['suffix']}"}
    done, first = confirm("crm_webhooks_status", args)
    secret = done["secret"]
    assert secret.startswith("whsec_") and secret not in blob(first)
    hook_id = done["webhook"]["id"]
    replay = ok("crm_webhooks_status", args)
    assert secret not in blob(replay)
    db = SessionLocal()
    assert db.query(WebhookSubscription).filter_by(
        business_id=s["a"], name=args["name"]).count() == 1
    assert secret not in blob(
        [r.response_body for r in
         db.query(McpIdempotencyRecord).all()])
    db.close()
    done, _ = confirm(
        "crm_webhooks_status",
        {"action": "update", "business_id": s["a"],
         "webhook_id": hook_id, "events": ["deal.won", "deal.lost"]})
    assert set(done["webhook"]["events"]) == {"deal.won", "deal.lost"}
    done, first = confirm(
        "crm_webhooks_status",
        {"action": "rotate_secret", "business_id": s["a"],
         "webhook_id": hook_id})
    assert done["secret"] != secret
    assert done["secret"] not in blob(first)
    done, _ = confirm(
        "crm_webhooks_status",
        {"action": "delete", "business_id": s["a"],
         "webhook_id": hook_id})
    assert done["deleted"]["id"] == hook_id
    assert err("crm_webhooks_status",
               {"action": "create", "business_id": s["a"],
                "name": "bad", "url": "https://user:pw@example.hu/x",
                "events": ["deal.won"]}) == "validation_failed"
    assert err("crm_webhooks_status",
               {"action": "create", "business_id": s["a"],
                "name": "bad", "url": "https://example.hu/x",
                "events": ["nope.event"]}) == "validation_failed"


def test_jobs_audit_admin_logs_scoped_and_clear():
    s = seed(); reset_mcp(); enable_all_p6()
    done, _ = confirm("crm_jobs_status", {"business_id": s["a"]})
    assert done["worker_status"] == "unknown_no_heartbeat"
    assert done["queues"]["email_jobs"].get("failed", 0) >= 1
    assert "hunter2" not in blob(done)
    # Audit search sees MCP calls themselves, details redacted.
    done, _ = confirm(
        "crm_audit_log",
        {"business_id": s["a"], "action": "mcp_external.tool_call",
         "limit": 5})
    assert done["total"] >= 1
    assert all(i["action"] == "mcp_external.tool_call"
               for i in done["items"])
    # Admin logs: Alpha + global visible, Gamma's log is not.
    done, _ = confirm(
        "crm_admin_logs",
        {"business_id": s["a"], "search": s["suffix"]})
    messages = blob(done)
    assert f"P6 log a {s['suffix']}" in messages
    assert f"P6 log c {s['suffix']}" not in messages
    assert "abc123secret" not in messages
    done, _ = confirm("crm_admin_logs", {"log_id": s["log_a"]})
    assert done["log"]["id"] == s["log_a"]
    assert err("crm_admin_logs", {"log_id": s["log_c"]}) == "not_found"
    # Clear is scoped: preview count exact, Gamma row survives.
    args = {"business_id": s["a"], "search": s["suffix"],
            "level": "error", "source": "email"}
    done, first = confirm("crm_clear_admin_logs", args)
    assert done["deleted"] == first["preview"]["would_delete"] >= 1
    db = SessionLocal()
    assert db.get(SystemLog, s["log_a"]) is None
    assert db.get(SystemLog, s["log_c"]) is not None
    db.close()


def test_mcp_settings_meta_toggles_and_floors():
    s = seed(); reset_mcp(); enable_all_p6()
    done, _ = confirm("crm_mcp_settings",
                      {"action": "get", "group": "admin"})
    assert done["enabled"] is True
    names = {t["name"] for t in done["tools"]}
    assert "crm_mcp_settings" in names
    meta = next(t for t in done["tools"]
                if t["name"] == "crm_mcp_settings")
    assert meta["tier_floor"] == "admin-only"
    assert meta["effective_enabled"] is True
    # Tier floor: cannot lower an admin-only tool.
    assert err("crm_mcp_settings",
               {"action": "set_tool", "tool_name": "crm_manage_api_key",
                "approval_tier": "confirm"}) == "validation_failed"
    assert err("crm_mcp_settings",
               {"action": "set_group", "group": "admin",
                "approval_tier": "auto"}) == "validation_failed"
    # Toggle a tool off via meta -> unlisted + rejected; back on.
    done, first = confirm(
        "crm_mcp_settings",
        {"action": "set_tool", "tool_name": "crm_list_users",
         "enabled": False})
    assert done["effective_enabled"] is False
    assert "crm_list_users" not in tool_names()
    assert err("crm_list_users", {"business_id": s["a"]}) == \
        "tool_disabled"
    done, _ = confirm(
        "crm_mcp_settings",
        {"action": "set_tool", "tool_name": "crm_list_users",
         "enabled": True})
    assert "crm_list_users" in tool_names()
    # Group enable alone still does not expose a default-off tool
    # whose tool-level setting was cleared.
    confirm("crm_mcp_settings",
            {"action": "set_tool", "tool_name": "crm_jobs_status",
             "enabled": None})
    confirm("crm_mcp_settings",
            {"action": "set_group", "group": "system",
             "enabled": True})
    assert "crm_jobs_status" not in tool_names()
    enable_tools("crm_jobs_status")
    # Per-business channel override + foreign business rejected.
    done, _ = confirm(
        "crm_mcp_settings",
        {"action": "set_channel", "channel": "chatbot",
         "target_business_id": s["a"], "enabled": False})
    assert done["chatbot_enabled"] is False
    assert err("crm_mcp_settings",
               {"action": "set_tool", "tool_name": "crm_list_users",
                "target_business_id": s["c"], "enabled": False}) == \
        "forbidden_permission"
    confirm("crm_mcp_settings",
            {"action": "set_channel", "channel": "chatbot",
             "target_business_id": s["a"], "enabled": None})
    # Master off via meta blocks everything; REST re-enables.
    confirm("crm_mcp_settings",
            {"action": "set_master", "enabled": False})
    assert tool_names() == []
    assert err("crm_mcp_settings", {"action": "get"}) == \
        "tool_disabled"
    r = s["owner_client"].patch("/api/v1/mcp/settings",
                                json={"enabled": True}, headers=H)
    assert r.status_code == 200, r.text
    assert "crm_mcp_settings" in tool_names()


def test_chatbot_admin_only_pause_and_secret_not_in_history():
    s = seed(); reset_mcp(); enable_all_p6()
    captured = []

    def fake_transport(payload, headers, timeout):
        captured.append(payload)
        messages = payload["messages"]
        if messages[-1]["role"] == "tool":
            return {"choices": [{"message": {
                "content": "Done: " + messages[-1]["content"][:150]}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                          "total_tokens": 15, "cost": 0.0001}}
        call = {"id": "call_key", "type": "function",
                "function": {"name": "crm_manage_api_key",
                             "arguments": json.dumps({
                                 "action": "create",
                                 "business_id": s["a"],
                                 "name": f"chat key {s['suffix']}",
                                 "scopes": ["crm:contacts.view"]})}}
        return {"choices": [{"message": {"content": None,
                                         "tool_calls": [call]}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                          "total_tokens": 15, "cost": 0.0001}}

    settings = get_settings()
    old_key = settings.openrouter_api_key
    settings.openrouter_api_key = "test-openrouter-key"
    ai.set_transport(fake_transport)
    try:
        client = s["owner_client"]
        r = client.post(f"/api/v1/businesses/{s['a']}/chat",
                        json={"message": "create an api key"},
                        headers=H)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["status"] == "pending_confirmation", data
        assert data["pending_confirmation"]["tool"] == \
            "crm_manage_api_key"
        assert data["pending_confirmation"]["approval_tier"] == \
            "admin-only"
        assert "crm_manage_api_key" in data["tools_offered"]
        r = client.post(
            f"/api/v1/businesses/{s['a']}/chat/confirm",
            json={"id": data["pending_confirmation"]["id"],
                  "conversation_id": data["conversation_id"],
                  "approve": True}, headers=H)
        assert r.status_code == 200, r.text
        out = r.json()
        secret = out["tool_calls"][0]["sensitive_result"]["api_key"]
        assert secret.startswith("crm_live_")
        # Secret reaches only the direct response: not the assistant
        # message, not LLM payloads, not persisted chat history.
        assert secret not in out["message"]["content"]
        assert secret not in blob(captured)
        db = SessionLocal()
        history = blob([m.content for m in db.query(ChatMessage)
                        .filter_by(
                            conversation_id=data["conversation_id"])
                        .all()])
        assert secret not in history
        db.close()
        # Manager is never offered P6 tools in chat.
        manager = TestClient(app)
        r = manager.post("/api/v1/auth/login",
                         json={"email": s["manager_email"],
                               "password": "Password123!"})
        assert r.status_code == 200, r.text
        r = manager.post(f"/api/v1/businesses/{s['a']}/chat",
                         json={"message": "hello"}, headers=H)
        assert r.status_code == 200, r.text
        assert not (set(P6) & set(r.json()["tools_offered"]))
    finally:
        ai.set_transport(None)
        settings.openrouter_api_key = old_key
