"""LLM configuration: global + per-business task configs, resolution
precedence, fallback model, catalog, test-connection/task, permissions.
Fake transports only (no real key/network); global settings are reset at
the end so other suites see defaults again."""
import json, os, tempfile
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

import app.ai_service as ai
from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import AuditLog, Membership, User
from app.permissions import PERMISSIONS, has_permission
from app.security import hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}
CALLS = []
GET_CALLS = []
KEY = "test-llm-secret-key"


def fake_transport(payload, headers, timeout):
    assert headers["Authorization"] == f"Bearer {KEY}"
    CALLS.append(payload)
    model = payload["model"]
    if model == "fail/primary":
        raise RuntimeError("provider down")
    if model == "invalid/primary":
        content = "not json at all"
    else:
        content = json.dumps({
            "output": f"hello from {model}",
            "first_line": "Hi there", "body_text": "Body {{first_name}}",
            "subject": "Subject",
            "subject_suggestions": ["Subj A", "Subj B"],
            "body_suggestions": ["Body A", "Body B"],
            "preheader_suggestions": ["Pre A"],
            "cta_suggestions": ["Book a demo"]})
    return {"choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                      "total_tokens": 15, "cost": 0.0001}}


def fake_get(path, headers, timeout):
    assert headers["Authorization"] == f"Bearer {KEY}"
    GET_CALLS.append(path)
    if path == "/models":
        return {"data": [
            {"id": "openai/gpt-4o-mini", "name": "GPT-4o Mini",
             "context_length": 128000,
             "pricing": {"prompt": "0.00000015", "completion": "0.0000006"}},
            {"id": "anthropic/claude", "name": "Claude",
             "context_length": 200000,
             "pricing": {"prompt": "0.000003", "completion": "0.000015"}},
            {"name": "no id, skipped"}]}
    if path == "/auth/key":
        # Includes a key-shaped field on purpose: must never be returned.
        return {"data": {"label": "crm-key", "limit": 50.0, "usage": 1.25,
                         "limit_remaining": 48.75, "is_free_tier": False,
                         "key": KEY}}
    raise AssertionError(path)


def setup():
    if _state:
        return _state
    r = client.post("/api/v1/auth/login", json={
        "email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login", json={
            "email": "owner@test.hu", "password": "Password123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/register", json={
            "name": "Gerald", "email": "owner@test.hu",
            "password": "Password123!"})
    assert r.status_code in (200, 201), r.text

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["B1"] = biz("LLM Settings One")
    _state["B2"] = biz("LLM Settings Two")
    r = client.post(f"/api/v1/businesses/{_state['B1']}/contacts", json={
        "first_name": "Lena", "email": "lena-llm@example.com"}, headers=H)
    assert r.status_code == 201, r.text
    _state["contact"] = r.json()
    db = SessionLocal()
    for email, role, biz_id in [
            ("manager-llm@test.hu", "manager", _state["B1"]),
            ("viewer-llm@test.hu", "viewer", _state["B1"]),
            ("admin-llm@test.hu", "admin", _state["B2"])]:
        user = db.query(User).filter_by(email=email).first()
        if not user:
            user = User(email=email, name=role.title(),
                        password_hash=hash_password("Password123!"))
            db.add(user); db.flush()
        if not db.query(Membership).filter_by(
                user_id=user.id, business_id=biz_id).first():
            db.add(Membership(user_id=user.id, business_id=biz_id, role=role))
    db.commit(); db.close()
    return _state


def b1():
    return setup()["B1"]


def login(email):
    c = TestClient(app)
    r = c.post("/api/v1/auth/login",
               json={"email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    return c


def configure():
    get_settings().openrouter_api_key = KEY
    get_settings().ai_max_retries = 0  # keep fallback tests fast
    ai.set_transport(fake_transport)
    ai.set_catalog_transport(fake_get)


def reset_all():
    configure()
    client.patch("/api/v1/ai/llm-settings", json={
        "default_model": None, "task_configs": {},
        "budget_alert_percent": 80}, headers=H)
    for biz_id in (setup()["B1"], setup()["B2"]):
        client.patch(f"/api/v1/businesses/{biz_id}/ai/settings", json={
            "enabled": True, "monthly_budget_microusd": 20000000,
            "model_overrides": {}, "task_configs": {},
            "budget_alert_percent": None}, headers=H)
    CALLS.clear(); GET_CALLS.clear()


def test_ai_manage_is_owner_admin_only():
    for role, perms in PERMISSIONS.items():
        if role in ("owner", "admin"):
            assert has_permission(role, "ai.manage"), role
        else:
            assert "ai.manage" not in perms, role
            assert not has_permission(role, "ai.manage"), role


def test_global_crud_permissions_and_audit():
    setup(); reset_all()
    r = client.get("/api/v1/ai/llm-settings")
    assert r.status_code == 200, r.text
    assert r.json()["default_model"] is None
    assert {t["id"] for t in r.json()["tasks"]} == set(ai.TASKS)
    assert len(ai.TASKS) == 9
    assert KEY not in r.text

    manager = login("manager-llm@test.hu")  # ai.view/use, no ai.manage
    assert manager.get("/api/v1/ai/llm-settings").status_code == 200
    r = manager.patch("/api/v1/ai/llm-settings",
                      json={"default_model": "x/y"}, headers=H)
    assert r.status_code == 403, r.text
    r = manager.post("/api/v1/ai/test-connection", headers=H)
    assert r.status_code == 403, r.text
    viewer = login("viewer-llm@test.hu")  # no ai.view anywhere
    assert viewer.get("/api/v1/ai/llm-settings").status_code == 403
    assert viewer.get("/api/v1/ai/models").status_code == 403

    # Admin of another business may manage global settings.
    admin = login("admin-llm@test.hu")
    r = admin.patch("/api/v1/ai/llm-settings", json={
        "default_model": "global/default",
        "task_configs": {"reply": {"model": "global/reply",
                                   "temperature": 0.7, "max_tokens": 500}},
        "budget_alert_percent": 70}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["default_model"] == "global/default"
    assert r.json()["effective_task_configs"]["reply"]["model"] == "global/reply"
    assert r.json()["effective_task_configs"]["classify"]["model"] == "global/default"

    r = client.patch("/api/v1/ai/llm-settings", json={
        "task_configs": {"nope": {"model": "x/y"}}}, headers=H)
    assert r.status_code == 422, r.text
    r = client.patch("/api/v1/ai/llm-settings", json={
        "task_configs": {"reply": {"temperature": 9}}}, headers=H)
    assert r.status_code == 422, r.text

    db = SessionLocal()
    rows = db.query(AuditLog).filter_by(
        action="ai.llm_settings_update").all()
    assert rows and "default_model" in (rows[-1].details or "")
    db.close()


def test_resolution_precedence_and_business_settings_out():
    setup(); reset_all()
    # env default
    r = client.get(f"/api/v1/businesses/{b1()}/ai/settings")
    assert r.json()["effective_task_configs"]["copilot"]["model_source"] == "env_default"
    # global default beats env
    client.patch("/api/v1/ai/llm-settings",
                 json={"default_model": "global/default"}, headers=H)
    # legacy business override beats global default
    client.patch(f"/api/v1/businesses/{b1()}/ai/settings",
                 json={"model_overrides": {"copilot": "legacy/copilot"}},
                 headers=H)
    # global task config beats legacy override
    client.patch("/api/v1/ai/llm-settings", json={
        "task_configs": {"copilot": {"model": "global/copilot",
                                     "temperature": 0.9}}}, headers=H)
    # business task config beats global task config (per-field merge)
    r = client.patch(f"/api/v1/businesses/{b1()}/ai/settings", json={
        "task_configs": {"copilot": {"model": "biz/copilot",
                                     "fallback_model": "biz/fallback",
                                     "max_tokens": 321}},
        "budget_alert_percent": 55}, headers=H)
    assert r.status_code == 200, r.text
    eff = r.json()["effective_task_configs"]["copilot"]
    assert eff["model"] == "biz/copilot"
    assert eff["model_source"] == "business_task_config"
    assert eff["fallback_model"] == "biz/fallback"
    assert eff["max_tokens"] == 321
    assert eff["temperature"] == 0.9  # inherited from global task config
    assert eff["enabled"] is True
    assert r.json()["models"]["copilot"] == "biz/copilot"
    assert r.json()["budget_alert_percent"] == 55
    assert r.json()["effective_budget_alert_percent"] == 55
    assert "budget_usage_percent" in r.json()
    assert r.json()["budget_alert"] is False
    # other business unaffected by business config, still sees global
    r = client.get(f"/api/v1/businesses/{setup()['B2']}/ai/settings")
    assert r.json()["effective_task_configs"]["copilot"]["model"] == "global/copilot"
    assert r.json()["effective_budget_alert_percent"] == 80
    # manager cannot patch business settings
    manager = login("manager-llm@test.hu")
    r = manager.patch(f"/api/v1/businesses/{b1()}/ai/settings",
                      json={"task_configs": {}}, headers=H)
    assert r.status_code == 403, r.text


def test_disabled_task_and_budget_alert():
    setup(); reset_all()
    client.patch(f"/api/v1/businesses/{b1()}/ai/settings", json={
        "task_configs": {"personalize": {"enabled": False}}}, headers=H)
    r = client.post(f"/api/v1/businesses/{b1()}/ai/personalize", json={
        "contact_business_id": setup()["contact"]["id"]}, headers=H)
    assert r.status_code == 503, r.text
    assert "disabled" in r.text
    # business enabled=true overrides a global disable
    client.patch("/api/v1/ai/llm-settings", json={
        "task_configs": {"personalize": {"enabled": False}}}, headers=H)
    client.patch(f"/api/v1/businesses/{b1()}/ai/settings", json={
        "task_configs": {"personalize": {"enabled": True}}}, headers=H)
    r = client.post(f"/api/v1/businesses/{b1()}/ai/personalize", json={
        "contact_business_id": setup()["contact"]["id"]}, headers=H)
    assert r.status_code == 200, r.text
    # budget alert flag: tiny budget + low threshold after a paid call
    client.patch(f"/api/v1/businesses/{b1()}/ai/settings", json={
        "monthly_budget_microusd": 100, "budget_alert_percent": 50},
        headers=H)
    r = client.get(f"/api/v1/businesses/{b1()}/ai/settings")
    assert r.json()["budget_usage_percent"] >= 50
    assert r.json()["budget_alert"] is True


def test_fallback_on_transport_and_invalid_output():
    setup(); reset_all()
    for primary in ("fail/primary", "invalid/primary"):
        CALLS.clear()
        client.patch(f"/api/v1/businesses/{b1()}/ai/settings", json={
            "task_configs": {"personalize": {
                "model": primary, "fallback_model": "good/fallback",
                "temperature": 0.33, "max_tokens": 123}}}, headers=H)
        r = client.post(f"/api/v1/businesses/{b1()}/ai/personalize", json={
            "contact_business_id": setup()["contact"]["id"]}, headers=H)
        assert r.status_code == 200, r.text
        assert CALLS[-1]["model"] == "good/fallback"
        assert CALLS[-1]["temperature"] == 0.33
        assert CALLS[-1]["max_tokens"] == 123
    # no fallback configured -> provider failure surfaces as 502
    client.patch(f"/api/v1/businesses/{b1()}/ai/settings", json={
        "task_configs": {"personalize": {"model": "fail/primary"}}},
        headers=H)
    r = client.post(f"/api/v1/businesses/{b1()}/ai/personalize", json={
        "contact_business_id": setup()["contact"]["id"]}, headers=H)
    assert r.status_code == 502, r.text


def test_catalog_parsing_and_cache():
    setup(); reset_all()
    r = client.get("/api/v1/ai/models")
    assert r.status_code == 200, r.text
    models = {m["id"]: m for m in r.json()["models"]}
    assert set(models) == {"openai/gpt-4o-mini", "anthropic/claude"}
    mini = models["openai/gpt-4o-mini"]
    assert mini["name"] == "GPT-4o Mini"
    assert mini["context_length"] == 128000
    assert mini["prompt_price_per_1m_usd"] == 0.15
    assert mini["completion_price_per_1m_usd"] == 0.6
    assert KEY not in r.text
    r = client.get("/api/v1/ai/models")
    assert r.status_code == 200
    assert GET_CALLS.count("/models") == 1  # 1h in-memory cache


def test_test_connection_never_returns_key():
    setup(); reset_all()
    r = client.post("/api/v1/ai/test-connection", headers=H)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["configured"] is True and data["ok"] is True
    assert data["label"] == "crm-key"
    assert data["limit"] == 50.0 and data["usage"] == 1.25
    assert KEY not in r.text and "key" not in data
    get_settings().openrouter_api_key = ""
    ai.set_catalog_transport(None)
    r = client.post("/api/v1/ai/test-connection", headers=H)
    assert r.json()["configured"] is False
    assert KEY not in r.text


def test_campaign_copy_test_task_and_usage_aggregates():
    setup(); reset_all()
    r = client.post(f"/api/v1/businesses/{b1()}/ai/campaign-copy", json={
        "brief": "Ramadan translation feature", "product": "Khutbif AI",
        "audience": "mosque boards", "goal": "book demos"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["subject_suggestions"] == ["Subj A", "Subj B"]
    assert r.json()["body_suggestions"]
    assert CALLS[-1]["model"] == get_settings().ai_model_campaign_copy

    client.patch(f"/api/v1/businesses/{b1()}/ai/settings", json={
        "task_configs": {"briefing": {"model": "biz/briefing"}}}, headers=H)
    r = client.post(f"/api/v1/businesses/{b1()}/ai/test-task", json={
        "task": "briefing", "prompt": "Say hi"}, headers=H)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["output"] == "hello from biz/briefing"
    assert data["model"] == "biz/briefing"
    assert data["cost_microusd"] == 100
    assert isinstance(data["latency_ms"], int)
    r = client.post(f"/api/v1/businesses/{b1()}/ai/test-task",
                    json={"task": "nope"}, headers=H)
    assert r.status_code == 422, r.text
    manager = login("manager-llm@test.hu")
    r = manager.post(f"/api/v1/businesses/{b1()}/ai/test-task",
                     json={"task": "briefing"}, headers=H)
    assert r.status_code == 403, r.text  # ai.manage only

    r = client.get(f"/api/v1/businesses/{b1()}/ai/usage")
    assert r.status_code == 200, r.text
    by_task = {g["task"]: g for g in r.json()["by_task"]}
    assert by_task["campaign_copy"]["calls"] >= 1
    assert by_task["briefing"]["cost_microusd"] >= 100
    by_model = {g["model"]: g for g in r.json()["by_model"]}
    assert "biz/briefing" in by_model
    assert "budget_usage_percent" in r.json()
    assert KEY not in r.text


def test_cleanup_global_state():
    setup(); reset_all()
    get_settings().openrouter_api_key = ""
    get_settings().ai_max_retries = 2
    ai.set_transport(None)
    ai.set_catalog_transport(None)
    r = client.get("/api/v1/ai/llm-settings")
    assert r.json()["default_model"] is None
    assert r.json()["task_configs"] == {}
