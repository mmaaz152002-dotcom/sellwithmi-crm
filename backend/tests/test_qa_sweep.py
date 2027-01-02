"""QA sweep regressions (2027-01-02 live click-through).

- Header timer pill polls GET /api/v1/time-entries/timer/current; the
  endpoint did not exist (404 every 30s, pill never showed).
- Settings -> MCP first load raced the lazy singleton insert (500).
- OpenRouter httpx client inherited proxy env; a malformed NO_PROXY
  broke every AI call with an opaque error.
"""
import threading

from fastapi.testclient import TestClient

from app.main import app

H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)


def login():
    for pw in ("NewPassword123!", "Password123!"):
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": pw})
        if r.status_code == 200:
            return r
    raise AssertionError(r.text)


def test_global_timer_current_null_then_running():
    login()
    r = client.get("/api/v1/time-entries/timer/current")
    assert r.status_code == 200, r.text
    assert r.json() == {"timer": None}
    biz = client.get("/api/v1/businesses").json()[0]
    r = client.post(
        f"/api/v1/businesses/{biz['id']}/time-entries/timer/start",
        json={"notes": "qa timer"}, headers=H)
    assert r.status_code == 201, r.text
    try:
        r = client.get("/api/v1/time-entries/timer/current")
        assert r.status_code == 200
        timer = r.json()["timer"]
        assert timer and timer["business_id"] == biz["id"]
        assert timer["is_running"] is True
    finally:
        client.post(f"/api/v1/businesses/{biz['id']}/time-entries/timer/stop",
                    headers=H)
    assert client.get("/api/v1/time-entries/timer/current").json() == {
        "timer": None}


def test_mcp_settings_singleton_race():
    from app.db import SessionLocal
    from app.mcp_service import get_mcp_settings
    from app.models import McpSettings
    db = SessionLocal()
    db.query(McpSettings).delete()
    db.commit(); db.close()
    errors, ids = [], []

    def worker():
        s = SessionLocal()
        try:
            row = get_mcp_settings(s)
            s.commit()
            ids.append(row.id)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
            s.rollback()
        finally:
            s.close()

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    assert len(set(ids)) == 1


def test_ai_transport_ignores_proxy_env(monkeypatch):
    import app.ai_service as ai
    captured = {}

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"ok": True}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            return FakeResp()

        def get(self, *a, **k):
            return FakeResp()

    monkeypatch.setattr(ai.httpx, "Client", FakeClient)
    assert ai._default_transport({}, {}, 5) == {"ok": True}
    assert captured.get("trust_env") is False
    captured.clear()
    assert ai._default_get_transport("/models", {}, 5) == {"ok": True}
    assert captured.get("trust_env") is False


def test_placeholder_email_body_blocks_publish_validation():
    from app.automation_service import _has_email_body
    assert not _has_email_body({})
    assert not _has_email_body(
        {"body_text": "Write something…\n\nYou are receiving this email "
                      "because you subscribed or contacted us."})
    assert not _has_email_body({"body_html": "<p>Write something…</p>"})
    assert _has_email_body({"body_text": "Real welcome text"})
    assert _has_email_body({"body_html": "<p>Hello</p>"})
