"""MCP P0 foundation: registry, toggles/tiers, /mcp endpoint, auth,
isolation, admin API, usage. Shared-DB suite: creates its own users/
businesses and resets MCP settings to defaults in setup."""
import json, os, tempfile, uuid
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app import mcp_service
from app.db import Base, SessionLocal, engine
from app.main import app
from app.mcp_registry import REGISTRY, ToolDef, get_tool
from app.models import (ApiKey, AuditLog, Business, McpBusinessSettings,
                        McpCallLog, McpSettings, McpToolSetting, Membership,
                        User)
from app.security import create_access_token, hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
_state = {}


def setup():
    if _state:
        return _state
    suffix = uuid.uuid4().hex[:8]
    db = SessionLocal()
    # Reset global MCP control plane to shipped defaults.
    db.query(McpToolSetting).delete()
    db.query(McpBusinessSettings).delete()
    settings = db.query(McpSettings).filter_by(singleton_key="global").first()
    if settings:
        settings.enabled = False
        settings.external_enabled = True
        settings.chatbot_enabled = True
    owner = User(email=f"mcp-owner-{suffix}@test.hu", name="MCP Owner",
                 password_hash=hash_password("Password123!"))
    viewer = User(email=f"mcp-viewer-{suffix}@test.hu", name="MCP Viewer",
                  password_hash=hash_password("Password123!"))
    biz_a = Business(name=f"MCP Alpha {suffix}", slug=f"mcp-alpha-{suffix}")
    biz_b = Business(name=f"MCP Beta {suffix}", slug=f"mcp-beta-{suffix}")
    db.add_all([owner, viewer, biz_a, biz_b]); db.flush()
    db.add_all([
        Membership(user_id=owner.id, business_id=biz_a.id, role="owner"),
        Membership(user_id=owner.id, business_id=biz_b.id, role="owner"),
        Membership(user_id=viewer.id, business_id=biz_a.id, role="viewer")])
    db.commit()
    _state.update(owner_id=owner.id, viewer_id=viewer.id,
                  a=biz_a.id, b=biz_b.id, suffix=suffix)
    db.close()
    client = TestClient(app)
    r = client.post("/api/v1/auth/login",
                    json={"email": owner.email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    _state["owner_client"] = client

    def make_key(scopes, name):
        r = client.post(f"/api/v1/businesses/{biz_a.id}/api-keys",
                        json={"name": name, "scopes": scopes}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    _state["key_mcp"] = make_key(["mcp"], "mcp full")
    _state["key_legacy"] = make_key(["contacts:read"], "legacy")
    _state["key_scoped"] = make_key(["crm:business.view"], "scoped")
    _state["key_bundle"] = make_key(["read-only"], "bundle")
    return _state


def rpc(method, params=None, key=None, token=None, rpc_id=1):
    headers = {}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return TestClient(app).post(
        "/mcp", headers=headers,
        json={"jsonrpc": "2.0", "id": rpc_id, "method": method,
              "params": params or {}})


def call_tool(name, arguments=None, **kw):
    return rpc("tools/call", {"name": name, "arguments": arguments or {}},
               **kw)


def admin_patch_settings(**kw):
    s = setup()
    r = s["owner_client"].patch("/api/v1/mcp/settings", json=kw, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def admin_patch_tool(**kw):
    s = setup()
    r = s["owner_client"].patch("/api/v1/mcp/tools", json=kw, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def enable_proof_tools():
    admin_patch_settings(enabled=True, external_enabled=True,
                         chatbot_enabled=True)
    admin_patch_tool(tool_name="crm_health", enabled=True)
    admin_patch_tool(tool_name="crm_list_businesses", enabled=True)


def tool_names(key=None, token=None):
    r = rpc("tools/list", key=key, token=token)
    assert r.status_code == 200, r.text
    return [t["name"] for t in r.json()["result"]["tools"]]


def test_registry_metadata_and_defaults_off():
    setup()
    health = get_tool("crm_health")
    assert health.group == "system" and health.read_write == "read"
    assert health.scope == "business.view"
    assert health.default_enabled is False
    assert get_tool("crm_list_businesses").group == "admin"
    # P0 proof + 43 P1 read + 20 P2 + 16 P3 (14 write) + 10 P4 + 14 P5
    # write + 13 P6 admin/system (3 write, rest dual/read) + 1 won-paid
    # write + 5 smart-links (3 write).
    assert {"crm_health", "crm_list_businesses"} <= set(REGISTRY)
    assert len(REGISTRY) == 124
    assert sum(1 for t in REGISTRY.values()
               if t.read_write == "write") == 65
    s = setup()
    r = s["owner_client"].get("/api/v1/mcp/settings")
    assert r.status_code == 200 and r.json()["enabled"] is False
    # Master off: nothing listed, direct call rejected tool_disabled.
    assert tool_names(key=s["key_mcp"]["api_key"]) == []
    r = call_tool("crm_health", key=s["key_mcp"]["api_key"])
    assert r.status_code == 403, r.text
    assert r.json()["error"]["data"]["code"] == "tool_disabled"
    r = s["owner_client"].get("/api/v1/mcp/tools")
    groups = {g["group"]: g for g in r.json()["groups"]}
    assert groups["system"]["default_enabled"] is False
    tool = next(x for x in groups["system"]["tools"]
                if x["name"] == "crm_health")
    assert tool["effective_enabled"] is False
    assert tool["default_approval_tier"] == "auto"


def test_unauthenticated_and_protocol():
    setup()
    r = rpc("tools/list")
    assert r.status_code == 401
    assert "oauth-protected-resource" in r.headers["www-authenticate"]
    r = rpc("initialize", {"protocolVersion": "2024-11-05"},
            key=setup()["key_mcp"]["api_key"])
    assert r.status_code == 200, r.text
    assert r.json()["result"]["protocolVersion"] == "2024-11-05"
    assert r.headers.get("mcp-session-id")
    r = rpc("initialize", {"protocolVersion": "1999-01-01"},
            key=setup()["key_mcp"]["api_key"])
    assert r.json()["result"]["protocolVersion"] in (
        "2025-06-18", "2025-03-26", "2024-11-05")
    assert rpc("ping", key=setup()["key_mcp"]["api_key"]).json()["result"] == {}


def test_enabled_tools_isolation_and_auth_types():
    s = setup()
    enable_proof_tools()
    key = s["key_mcp"]["api_key"]
    # Proof tools explicitly enabled + P1-P5 default-on; P6 admin/
    # system tools default OFF and admin-only, so an API key never
    # lists them even with the mcp scope.
    p6 = {n for n, tool in REGISTRY.items()
          if tool.group in ("admin", "system")
          and n not in ("crm_health", "crm_list_businesses")}
    assert len(p6) == 13
    assert set(tool_names(key=key)) == set(REGISTRY) - p6
    r = call_tool("crm_health", key=key)
    assert r.status_code == 200, r.text
    assert r.json()["result"]["structuredContent"]["status"] == "ok"
    # API key sees only its bound business.
    r = call_tool("crm_list_businesses", key=key)
    items = r.json()["result"]["structuredContent"]["items"]
    assert [i["id"] for i in items] == [s["a"]]
    r = call_tool("crm_list_businesses", {"business_id": s["b"]}, key=key)
    assert r.status_code == 403
    assert r.json()["error"]["data"]["code"] == "business_mismatch"
    # Legacy-scope key: no MCP tools, forbidden_scope on call.
    assert tool_names(key=s["key_legacy"]["api_key"]) == []
    r = call_tool("crm_health", key=s["key_legacy"]["api_key"])
    assert r.json()["error"]["data"]["code"] == "forbidden_scope"
    # Scoped key works.
    assert set(tool_names(key=s["key_scoped"]["api_key"])) == {
        "crm_health", "crm_list_businesses", "crm_dashboard_summary",
        "crm_activity_digest"}
    # User JWT: owner sees both businesses, viewer only A, B is 404.
    owner_token = create_access_token(s["owner_id"])
    r = call_tool("crm_list_businesses", token=owner_token)
    ids = {i["id"] for i in r.json()["result"]["structuredContent"]["items"]}
    assert {s["a"], s["b"]} <= ids
    viewer_token = create_access_token(s["viewer_id"])
    r = call_tool("crm_list_businesses", token=viewer_token)
    ids = [i["id"] for i in r.json()["result"]["structuredContent"]["items"]]
    assert ids == [s["a"]]
    r = call_tool("crm_list_businesses", {"business_id": s["b"]},
                  token=viewer_token)
    assert r.status_code == 404
    assert r.json()["error"]["data"]["code"] == "not_found"


def test_toggle_resolution_business_override_and_group():
    s = setup()
    enable_proof_tools()
    key = s["key_mcp"]["api_key"]
    # Global tool off hides + rejects.
    admin_patch_tool(tool_name="crm_health", enabled=False)
    assert "crm_health" not in tool_names(key=key)
    assert call_tool("crm_health", key=key).status_code == 403
    # Per-business override on re-enables for that business only.
    admin_patch_tool(tool_name="crm_health", business_id=s["a"], enabled=True)
    assert "crm_health" in tool_names(key=key)
    assert call_tool("crm_health", key=key).status_code == 200
    # Clear override -> inherits global off again.
    admin_patch_tool(tool_name="crm_health", business_id=s["a"], enabled=None)
    assert "crm_health" not in tool_names(key=key)
    # Group enable alone never exposes a default-off tool.
    admin_patch_tool(tool_name="crm_health", enabled=None)
    admin_patch_tool(group="system", enabled=True)
    assert "crm_health" not in tool_names(key=key)
    # Explicit tool enable does.
    admin_patch_tool(tool_name="crm_health", enabled=True)
    assert "crm_health" in tool_names(key=key)
    # Per-business external channel off disables for that business.
    admin_patch_settings(businesses=[{"business_id": s["a"],
                                      "external_enabled": False}])
    assert tool_names(key=key) == []
    admin_patch_settings(businesses=[{"business_id": s["a"],
                                      "external_enabled": None}])
    assert "crm_health" in tool_names(key=key)
    # Master off wins over everything.
    admin_patch_settings(enabled=False)
    assert tool_names(key=key) == []
    admin_patch_settings(enabled=True)


def test_tier_raise_confirm_flow_and_floor_clamp():
    s = setup()
    enable_proof_tools()
    key = s["key_mcp"]["api_key"]
    r = s["owner_client"].patch(
        "/api/v1/mcp/tools",
        json={"tool_name": "crm_health", "approval_tier": "bogus"},
        headers=H)
    assert r.status_code == 422
    admin_patch_tool(tool_name="crm_health", approval_tier="confirm")
    r = call_tool("crm_health", key=key)
    result = r.json()["result"]["structuredContent"]
    assert result["confirmation_required"] is True
    token = result["confirmation_token"]
    r = call_tool("crm_health", {"confirmation_token": token}, key=key)
    assert r.json()["result"]["structuredContent"]["status"] == "ok"
    # Token is payload-bound: different args need a fresh preview.
    r = call_tool("crm_health",
                  {"business_id": s["a"], "confirmation_token": token},
                  key=key)
    assert r.json()["result"]["structuredContent"][
        "confirmation_required"] is True
    # Admin-only: API keys can never satisfy it.
    admin_patch_tool(tool_name="crm_health", approval_tier="admin-only")
    r = call_tool("crm_health", key=key)
    assert r.status_code == 403
    assert r.json()["error"]["data"]["code"] == "forbidden_permission"
    admin_patch_tool(tool_name="crm_health", approval_tier=None)
    # Floor clamp: a confirm-floor tool can never resolve to auto.
    db = SessionLocal()
    fake = ToolDef(name="crm_fake_floor", group="email",
                   read_write="write", scope="email.send",
                   approval_tier="confirm", tier_floor="confirm",
                   default_enabled=True, description="fake",
                   input_schema={"type": "object", "properties": {}},
                   handler=lambda ctx, args: {})
    mcp_service.upsert_tool_setting(db, tool_name="crm_fake_floor",
                                    approval_tier="auto")
    db.flush()
    assert mcp_service.effective_tier(db, fake) == "confirm"
    db.rollback(); db.close()


def test_usage_aggregates_redaction_and_admin_only():
    s = setup()
    enable_proof_tools()
    key = s["key_mcp"]["api_key"]
    call_tool("crm_health", key=key)
    # Unknown arg with an email: rejected, and the log masks the email.
    r = call_tool("crm_health", {"note": "mail ahmed@mosque.example"},
                  key=key)
    assert r.status_code == 422
    r = s["owner_client"].get("/api/v1/mcp/usage?days=30")
    assert r.status_code == 200, r.text
    usage = r.json()
    assert usage["totals"]["calls"] >= 2
    assert usage["totals"]["p95_latency_ms"] is not None
    assert any(t["tool"] == "crm_health" for t in usage["by_tool"])
    assert any(src["source"] == "mcp_external" for src in usage["by_source"])
    assert usage["by_day"] and usage["by_business"]
    assert "ahmed@mosque.example" not in json.dumps(usage["recent_logs"])
    assert any("a***@mosque.example" in json.dumps(log["args_summary"])
               for log in usage["recent_logs"])
    # Audit rows exist incl. rejections.
    db = SessionLocal()
    audits = db.query(AuditLog).filter(
        AuditLog.action == "mcp_external.tool_call").count()
    logs = db.query(McpCallLog).filter_by(source="mcp_external").count()
    db.close()
    assert audits >= 2 and logs >= 2
    # Non-admin cannot use the control plane.
    viewer = TestClient(app)
    db = SessionLocal()
    email = db.get(User, s["viewer_id"]).email
    db.close()
    assert viewer.post("/api/v1/auth/login", json={
        "email": email, "password": "Password123!"}).status_code == 200
    for path in ("/api/v1/mcp/settings", "/api/v1/mcp/tools",
                 "/api/v1/mcp/usage"):
        assert viewer.get(path).status_code == 403, path


def test_bundle_scopes_expanded_not_stored():
    s = setup()
    scopes = s["key_bundle"]["scopes"]
    assert "read-only" not in scopes
    assert "crm:business.view" in scopes
    assert "crm:finance.view" in scopes
    assert "crm:finance.edit" not in scopes
    db = SessionLocal()
    stored = json.loads(db.get(ApiKey, s["key_bundle"]["id"]).scopes)
    db.close()
    assert stored == scopes


def test_rate_limit():
    s = setup()
    enable_proof_tools()
    db = SessionLocal()
    user = db.get(User, s["viewer_id"])
    caller = mcp_service.user_caller(db, user, business_id=s["a"])
    mcp_service._rate_hits.pop(f"{caller.rate_key}:read", None)
    old = mcp_service.RATE_LIMITS["read"]
    mcp_service.RATE_LIMITS["read"] = 2
    try:
        mcp_service.execute_tool(db, caller, "crm_health", {})
        mcp_service.execute_tool(db, caller, "crm_health", {})
        try:
            mcp_service.execute_tool(db, caller, "crm_health", {})
            raise AssertionError("expected rate_limited")
        except mcp_service.ToolError as exc:
            assert exc.code == "rate_limited" and exc.status == 429
    finally:
        mcp_service.RATE_LIMITS["read"] = old
        db.commit(); db.close()
