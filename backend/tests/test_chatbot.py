"""Chatbot backend: tool-calling loop with fake OpenRouter transport,
confirm pause/resume/reject, disabled tools not offered, isolation.
Shared-DB suite: own users/businesses, resets MCP settings in setup."""
import json, os, tempfile, uuid
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

import pytest
from fastapi.testclient import TestClient

import app.ai_service as ai
from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import (AiUsageLog, Business, McpBusinessSettings, McpCallLog,
                        McpSettings, McpToolSetting, Membership, User)
from app.security import hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
_state = {}
CAPTURED = []


def fake_transport(payload, headers, timeout):
    assert "tools" in payload or payload.get("tools") == []
    CAPTURED.append(payload)
    messages = payload["messages"]
    last = messages[-1]
    if last["role"] == "tool":
        content = f"Tool said: {last['content'][:200]}"
        return {"choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 20,
                          "total_tokens": 70, "cost": 0.0001}}
    user_text = " ".join(m.get("content") or "" for m in messages
                         if m["role"] == "user").lower()
    if "businesses" in user_text:
        call = {"id": "call_biz", "type": "function",
                "function": {"name": "crm_list_businesses",
                             "arguments": "{}"}}
    elif "health" in user_text:
        call = {"id": "call_health", "type": "function",
                "function": {"name": "crm_health", "arguments": "{}"}}
    else:
        return {"choices": [{"message": {"content": "Plain answer."}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                          "total_tokens": 15, "cost": 0.00005}}
    return {"choices": [{"message": {"content": None,
                                     "tool_calls": [call]}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 10,
                      "total_tokens": 50, "cost": 0.0001}}


@pytest.fixture(autouse=True)
def ai_fake():
    get_settings().openrouter_api_key = "test-openrouter-key"
    ai.set_transport(fake_transport)
    CAPTURED.clear()
    yield
    ai.set_transport(None)
    get_settings().openrouter_api_key = ""


def setup():
    if _state:
        return _state
    suffix = uuid.uuid4().hex[:8]
    db = SessionLocal()
    db.query(McpToolSetting).delete()
    db.query(McpBusinessSettings).delete()
    settings = db.query(McpSettings).filter_by(singleton_key="global").first()
    if settings:
        settings.enabled = True
        settings.external_enabled = True
        settings.chatbot_enabled = True
    owner = User(email=f"chat-owner-{suffix}@test.hu", name="Chat Owner",
                 password_hash=hash_password("Password123!"))
    sales = User(email=f"chat-sales-{suffix}@test.hu", name="Chat Sales",
                 password_hash=hash_password("Password123!"))
    viewer = User(email=f"chat-viewer-{suffix}@test.hu", name="Chat Viewer",
                  password_hash=hash_password("Password123!"))
    biz_a = Business(name=f"Chat Alpha {suffix}", slug=f"chat-alpha-{suffix}")
    biz_b = Business(name=f"Chat Beta {suffix}", slug=f"chat-beta-{suffix}")
    db.add_all([owner, sales, viewer, biz_a, biz_b]); db.flush()
    db.add_all([
        Membership(user_id=owner.id, business_id=biz_a.id, role="owner"),
        Membership(user_id=owner.id, business_id=biz_b.id, role="owner"),
        Membership(user_id=sales.id, business_id=biz_a.id, role="sales"),
        Membership(user_id=viewer.id, business_id=biz_a.id, role="viewer")])
    db.commit()
    _state.update(owner_id=owner.id, sales_id=sales.id,
                  viewer_id=viewer.id, a=biz_a.id, b=biz_b.id)
    emails = {u.id: u.email for u in (owner, sales, viewer)}
    db.close()
    for name, uid in (("owner", owner.id), ("sales", sales.id),
                      ("viewer", viewer.id)):
        client = TestClient(app)
        r = client.post("/api/v1/auth/login",
                        json={"email": emails[uid],
                              "password": "Password123!"})
        assert r.status_code == 200, r.text
        _state[f"{name}_client"] = client
    enable_all()
    return _state


def enable_all():
    s = _state
    r = s["owner_client"].patch(
        "/api/v1/mcp/settings",
        json={"enabled": True, "external_enabled": True,
              "chatbot_enabled": True,
              "businesses": [{"business_id": s["a"],
                              "chatbot_enabled": None,
                              "external_enabled": None}]}, headers=H)
    assert r.status_code == 200, r.text
    for tool in ("crm_health", "crm_list_businesses"):
        r = s["owner_client"].patch(
            "/api/v1/mcp/tools",
            json={"tool_name": tool, "enabled": True,
                  "approval_tier": None}, headers=H)
        assert r.status_code == 200, r.text


def chat(client, business_id, message, conversation_id=None):
    body = {"message": message}
    if conversation_id:
        body["conversation_id"] = conversation_id
    return client.post(f"/api/v1/businesses/{business_id}/chat",
                       json=body, headers=H)


def test_chat_loop_persists_and_logs():
    s = setup(); enable_all()
    r = chat(s["sales_client"], s["a"], "Which businesses can I see?")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "completed"
    assert data["pending_confirmation"] is None
    assert len(data["tool_calls"]) == 1
    call = data["tool_calls"][0]
    assert call["tool"] == "crm_list_businesses"
    assert call["success"] is True and call["error_code"] is None
    assert isinstance(call["duration_ms"], int)
    assert "crm_list_businesses" in data["tools_offered"]
    assert data["usage"]["total_tokens"] == 120
    assert data["usage"]["model"]
    # Sales user is only in Alpha: tool result must not leak Beta.
    assert s["b"] not in data["message"]["content"]
    conv_id = data["conversation_id"]
    r = s["sales_client"].get(
        f"/api/v1/businesses/{s['a']}/chat/conversations/{conv_id}/messages")
    roles = [m["role"] for m in r.json()["items"]]
    assert roles == ["user", "assistant", "tool", "assistant"]
    r = s["sales_client"].get(
        f"/api/v1/businesses/{s['a']}/chat/conversations")
    assert any(c["id"] == conv_id for c in r.json()["items"])
    db = SessionLocal()
    assert db.query(McpCallLog).filter_by(
        source="chatbot", tool_name="crm_list_businesses",
        success=True).count() >= 1
    assert db.query(AiUsageLog).filter_by(
        business_id=s["a"], task="copilot").count() >= 2
    db.close()
    # Follow-up in same conversation keeps history.
    r = chat(s["sales_client"], s["a"], "Thanks", conv_id)
    assert r.status_code == 200 and r.json()["status"] == "completed"


def test_disabled_tool_not_offered_and_rejected():
    s = setup(); enable_all()
    r = s["owner_client"].patch(
        "/api/v1/mcp/tools",
        json={"tool_name": "crm_health", "enabled": False}, headers=H)
    assert r.status_code == 200
    try:
        r = chat(s["sales_client"], s["a"], "Check health please")
        assert r.status_code == 200, r.text
        data = r.json()
        assert "crm_health" not in data["tools_offered"]
        offered = [t["function"]["name"]
                   for p in CAPTURED for t in p.get("tools", [])]
        assert "crm_health" not in offered
        # Model tried anyway: error fed back, logged tool_disabled.
        assert data["tool_calls"][0]["error_code"] == "tool_disabled"
        assert "tool_disabled" in data["message"]["content"]
    finally:
        enable_all()


def _pending_health(s):
    r = s["owner_client"].patch(
        "/api/v1/mcp/tools",
        json={"tool_name": "crm_health", "approval_tier": "confirm"},
        headers=H)
    assert r.status_code == 200, r.text
    r = chat(s["sales_client"], s["a"], "Check health now")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["status"] == "pending_confirmation", data
    pending = data["pending_confirmation"]
    assert pending["tool"] == "crm_health"
    assert pending["approval_tier"] == "confirm"
    assert pending["id"] and pending["expires_at"]
    return data, pending


def test_confirm_pause_resume_and_reject():
    s = setup(); enable_all()
    try:
        data, pending = _pending_health(s)
        db = SessionLocal()
        before = db.query(McpCallLog).filter_by(
            source="chatbot", tool_name="crm_health",
            success=True, error_code=None).count()
        db.close()
        r = s["sales_client"].post(
            f"/api/v1/businesses/{s['a']}/chat/confirm",
            json={"id": pending["id"],
                  "conversation_id": data["conversation_id"],
                  "approve": True}, headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "completed"
        assert r.json()["tool_calls"][0]["success"] is True
        db = SessionLocal()
        after = db.query(McpCallLog).filter_by(
            source="chatbot", tool_name="crm_health",
            success=True, error_code=None).count()
        db.close()
        assert after == before + 1
        # Reject path: nothing executes.
        data, pending = _pending_health(s)
        r = s["sales_client"].post(
            f"/api/v1/businesses/{s['a']}/chat/confirm",
            json={"confirmation_id": pending["id"], "approve": False},
            headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "completed"
        assert "won't run" in r.json()["message"]["content"]
        db = SessionLocal()
        final = db.query(McpCallLog).filter_by(
            source="chatbot", tool_name="crm_health",
            success=True, error_code=None).count()
        db.close()
        assert final == after
    finally:
        enable_all()


def test_chatbot_isolation_permission_and_disabled():
    s = setup(); enable_all()
    # Viewer has no ai.use.
    assert chat(s["viewer_client"], s["a"], "hi").status_code == 403
    # Sales is not a member of Beta.
    assert chat(s["sales_client"], s["b"], "hi").status_code == 404
    # Owner's conversation is invisible to sales.
    r = chat(s["owner_client"], s["a"], "hello")
    conv_id = r.json()["conversation_id"]
    assert s["sales_client"].get(
        f"/api/v1/businesses/{s['a']}/chat/conversations/{conv_id}"
    ).status_code == 404
    # Per-business chatbot off -> 403 tool_disabled.
    r = s["owner_client"].patch(
        "/api/v1/mcp/settings",
        json={"businesses": [{"business_id": s["a"],
                              "chatbot_enabled": False}]}, headers=H)
    assert r.status_code == 200, r.text
    try:
        r = chat(s["sales_client"], s["a"], "hi")
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "tool_disabled"
    finally:
        enable_all()


def test_chat_not_configured():
    s = setup(); enable_all()
    ai.set_transport(None)
    get_settings().openrouter_api_key = ""
    r = chat(s["sales_client"], s["a"], "hi")
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "not_configured"


def test_chat_stream_events_and_money_prompt():
    s = setup(); enable_all()
    with s["sales_client"].stream(
            "POST", f"/api/v1/businesses/{s['a']}/chat/stream",
            json={"message": "Which businesses can I see?"}, headers=H) as r:
        assert r.status_code == 200, r.read()
        assert "text/event-stream" in r.headers["content-type"]
        events = [json.loads(line[6:]) for line in r.iter_lines()
                  if line.startswith("data: ")]
    stages = [e.get("stage") for e in events if e["type"] == "status"]
    assert stages[0] == "thinking"
    assert "selecting_tool" in stages and "running_tool" in stages
    assert stages[-1] == "writing"
    results = [e for e in events if e["type"] == "tool_result"]
    assert results and results[0]["tool"] == "crm_list_businesses"
    assert results[0]["success"] is True
    final = [e for e in events if e["type"] == "final"]
    assert final and final[0]["response"]["status"] == "completed"
    # System prompt carries the minor-unit money rule.
    system = CAPTURED[0]["messages"][0]["content"]
    assert "10,000 HUF" in system and "_formatted" in system
