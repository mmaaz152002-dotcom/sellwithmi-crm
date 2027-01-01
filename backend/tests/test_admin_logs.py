"""Admin Logs backend: system_logs capture (redaction, fingerprint
dedupe, warning toggle), owner/admin-only API, pagination/filters/
counts, delete one/filtered/all, retention, unhandled + HTTP 5xx capture.
AuditLog is a separate store and is not touched by these endpoints."""

# NOTE: app imports deferred to setup() — collected before test_foundation,
# importing app.db here would bind the engine before DATABASE_URL is set.
H = {"X-Requested-With": "XMLHttpRequest"}
client = None
_state = {}
Base = SessionLocal = engine = app = None
Business = Membership = SystemLog = User = None
hash_password = log_system_event = log_warning = None


def setup():
    if _state:
        return _state
    global client, Base, SessionLocal, engine, app
    global Business, Membership, SystemLog, User
    global hash_password, log_system_event, log_warning
    from fastapi.testclient import TestClient
    from app.db import Base as _Base, SessionLocal as _SL, engine as _engine
    from app.main import app as _app
    from app.models import (Business as _Biz, Membership as _Mem,
                            SystemLog as _SL2, User as _User)
    from app.security import hash_password as _hp
    from app.system_log_service import (log_system_event as _lse,
                                        log_warning as _lw)
    Base, SessionLocal, engine, app = _Base, _SL, _engine, _app
    Business, Membership, SystemLog, User = _Biz, _Mem, _SL2, _User
    hash_password, log_system_event, log_warning = _hp, _lse, _lw
    Base.metadata.create_all(engine)
    client = TestClient(app)
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/register", json={
            "name": "Gerald", "email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code in (200, 201), r.text
    _state["businesses"] = client.get("/api/v1/businesses").json()
    assert _state["businesses"]
    # deterministic settings for the whole file
    r = client.put("/api/v1/admin/logs/settings", headers=H, json={
        "capture_warnings": True, "retention_days": 90, "max_rows": 10000})
    assert r.status_code == 200, r.text
    return _state


def _list(**params):
    setup()
    r = client.get("/api/v1/admin/logs", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def _make_user(email, role):
    setup()
    db = SessionLocal()
    user = db.query(User).filter_by(email=email).first()
    if user is None:
        user = User(name=email.split("@")[0], email=email,
                    password_hash=hash_password("Password123!"))
        db.add(user); db.flush()
        db.add(Membership(user_id=user.id,
                          business_id=_state["businesses"][0]["id"], role=role))
        db.commit()
    db.close()
    from fastapi.testclient import TestClient
    c = TestClient(app)
    r = c.post("/api/v1/auth/login",
               json={"email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    return c


def test_redaction_and_fingerprint_dedupe():
    setup()
    secret = "hunter2supersecret"
    ids = []
    for _ in range(2):
        try:
            raise RuntimeError(f"SMTP auth failed password={secret} "
                               f"Authorization: Bearer abcdefghijklmnop")
        except RuntimeError as exc:
            ids.append(log_system_event(
                level="error", source="email",
                message=f"ALREDACT send failed password={secret}",
                exc=exc, business_id=_state["businesses"][0]["id"],
                context={"password": secret,
                         "nested": {"api_token": secret, "host": "smtp.x.hu"},
                         "note": f"token={secret} sk-live1234567890"}))
    assert ids[0] and ids[0] == ids[1]  # deduped to one row
    body = _list(search="ALREDACT")
    assert body["total"] == 1
    item = body["items"][0]
    assert item["occurrence_count"] == 2
    assert item["business_name"] == _state["businesses"][0]["name"]
    assert secret not in str(body)
    detail = client.get(f"/api/v1/admin/logs/{item['id']}").json()
    assert secret not in str(detail)
    assert "abcdefghijklmnop" not in str(detail)
    assert "sk-live1234567890" not in str(detail)
    assert detail["context"]["password"] == "[REDACTED]"
    assert detail["context"]["nested"]["api_token"] == "[REDACTED]"
    assert detail["context"]["nested"]["host"] == "smtp.x.hu"
    assert detail["exception_type"] == "RuntimeError"
    assert "RuntimeError" in detail["stack_trace"]
    assert detail["fingerprint"]
    # never breaks the caller, even with a broken session object
    assert log_system_event(object(), level="error", source="system",
                            message="ALREDACT broken db") is None


def test_warning_toggle_and_settings_validation():
    setup()
    r = client.put("/api/v1/admin/logs/settings", headers=H,
                   json={"capture_warnings": False})
    assert r.status_code == 200 and r.json()["capture_warnings"] is False
    assert log_warning(source="system", message="ALWARN hidden warning") is None
    assert _list(search="ALWARN")["total"] == 0
    # errors still captured while warnings are off
    assert log_system_event(level="error", source="system",
                            message="ALWARN error still captured")
    assert _list(search="ALWARN")["total"] == 1
    r = client.put("/api/v1/admin/logs/settings", headers=H,
                   json={"capture_warnings": True})
    assert r.json()["capture_warnings"] is True
    assert log_warning(source="system", message="ALWARN visible warning")
    body = _list(search="ALWARN")
    assert body["total"] == 2
    assert body["counts"] == {"error": 1, "warning": 1, "critical": 0,
                              "total": 2}
    assert body["settings"]["capture_warnings"] is True
    # include_warnings=false hides warnings but counts stay stable
    body = _list(search="ALWARN", include_warnings="false")
    assert body["total"] == 1
    assert body["items"][0]["level"] == "error"
    assert body["counts"]["warning"] == 1
    # settings validation + GET
    assert client.put("/api/v1/admin/logs/settings", headers=H,
                      json={"retention_days": 0}).status_code == 422
    assert client.put("/api/v1/admin/logs/settings", headers=H,
                      json={"max_rows": 5}).status_code == 422
    got = client.get("/api/v1/admin/logs/settings").json()
    assert got == {"capture_warnings": True, "retention_days": 90,
                   "max_rows": 10000}


def test_admin_only_access():
    setup()
    viewer = _make_user("alogs-viewer@test.hu", "viewer")
    manager = _make_user("alogs-manager@test.hu", "manager")
    admin = _make_user("alogs-admin@test.hu", "admin")
    from fastapi.testclient import TestClient
    anon = TestClient(app)
    assert anon.get("/api/v1/admin/logs").status_code == 401
    for c in (viewer, manager):
        assert c.get("/api/v1/admin/logs").status_code == 403
        assert c.get("/api/v1/admin/logs/settings").status_code == 403
        assert c.put("/api/v1/admin/logs/settings", headers=H,
                     json={"capture_warnings": True}).status_code == 403
        assert c.delete("/api/v1/admin/logs", headers=H).status_code == 403
    # admin of a single business can see the global log store
    assert admin.get("/api/v1/admin/logs").status_code == 200
    assert client.get("/api/v1/admin/logs").status_code == 200  # owner


def test_pagination_filters_and_counts():
    setup()
    words = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot",
             "golf", "hotel", "india", "juliet", "kilo", "lima"]
    biz_id = _state["businesses"][0]["id"]
    for word in words:
        assert log_system_event(level="error", source="worker",
                                message=f"ALPAGE failure {word}",
                                business_id=biz_id)
    assert log_warning(source="imap", message="ALPAGE sync retry",
                       business_id=biz_id)
    assert log_system_event(level="critical", source="system",
                            message="ALPAGE database down")
    page1 = _list(search="ALPAGE", page=1, page_size=10)
    assert page1["total"] == 14 and len(page1["items"]) == 10
    assert page1["page"] == 1 and page1["page_size"] == 10
    assert page1["counts"] == {"error": 12, "warning": 1, "critical": 1,
                               "total": 14}
    page2 = _list(search="ALPAGE", page=2, page_size=10)
    assert len(page2["items"]) == 4
    assert {i["id"] for i in page1["items"]}.isdisjoint(
        i["id"] for i in page2["items"])
    assert len(_list(search="ALPAGE", page_size=50)["items"]) == 14
    assert len(_list(search="ALPAGE", page_size=100)["items"]) == 14
    # invalid pagination / filters
    assert client.get("/api/v1/admin/logs",
                      params={"page_size": 25}).status_code == 422
    assert client.get("/api/v1/admin/logs",
                      params={"page": 0}).status_code == 422
    assert client.get("/api/v1/admin/logs",
                      params={"level": "info"}).status_code == 422
    assert client.get("/api/v1/admin/logs",
                      params={"source": "nope"}).status_code == 422
    assert client.get("/api/v1/admin/logs",
                      params={"date_from": "not-a-date"}).status_code == 422
    # filters
    assert _list(search="ALPAGE", level="critical")["total"] == 1
    assert _list(search="ALPAGE", source="imap")["total"] == 1
    assert _list(search="ALPAGE", business_id=biz_id)["total"] == 13
    assert _list(search="ALPAGE", include_warnings="false")["total"] == 13
    assert _list(search="ALPAGE", date_from="2999-01-01")["total"] == 0
    assert _list(search="ALPAGE", date_from="2000-01-01",
                 date_to="2999-01-01")["total"] == 14
    item = _list(search="ALPAGE", level="warning")["items"][0]
    assert item["source"] == "imap" and item["user_name"] is None
    assert set(item) == {"id", "level", "source", "message",
                         "exception_type", "request_id", "method", "path",
                         "status_code", "user_id", "user_name", "business_id",
                         "business_name", "occurrence_count", "first_seen_at",
                         "last_seen_at", "created_at"}


def test_unhandled_and_http_5xx_capture_and_failed_login_warning():
    setup()
    from fastapi import HTTPException
    from fastapi.testclient import TestClient
    paths = {getattr(r, "path", "") for r in app.routes}
    if "/api/v1/__test_boom_admin_logs" not in paths:
        @app.get("/api/v1/__test_boom_admin_logs")
        def _boom():
            raise RuntimeError("ALBOOM kaboom password=neverleakthis")
    if "/api/v1/__test_502_admin_logs" not in paths:
        @app.get("/api/v1/__test_502_admin_logs")
        def _bad_gateway():
            raise HTTPException(502, "ALBOOM upstream provider failed")
    c = TestClient(app, raise_server_exceptions=False)
    # owner cookies so user_id is captured
    c.cookies.update(client.cookies)
    r = c.get("/api/v1/__test_boom_admin_logs")
    assert r.status_code == 500
    assert "neverleakthis" not in r.text  # generic client error
    r = c.get("/api/v1/__test_502_admin_logs")
    assert r.status_code == 502
    body = _list(search="ALBOOM", page_size=50)
    by_status = {i["status_code"]: i for i in body["items"]}
    assert by_status[500]["level"] == "critical"
    assert by_status[500]["exception_type"] == "RuntimeError"
    assert by_status[500]["path"] == "/api/v1/__test_boom_admin_logs"
    assert by_status[500]["method"] == "GET"
    assert by_status[500]["request_id"]
    assert by_status[500]["user_name"]
    assert "neverleakthis" not in str(body)
    assert by_status[502]["level"] == "error"
    detail = client.get(f"/api/v1/admin/logs/{by_status[500]['id']}").json()
    assert "RuntimeError" in detail["stack_trace"]
    assert "neverleakthis" not in detail["stack_trace"]
    # failed login -> meaningful warning (deduped)
    anon = TestClient(app)
    assert anon.post("/api/v1/auth/login", json={
        "email": "owner@test.hu", "password": "wrong-password"}
    ).status_code == 401
    body = _list(search="Failed login attempt", level="warning")
    assert body["total"] >= 1
    assert body["items"][0]["source"] == "api"
    assert body["items"][0]["status_code"] == 401


def test_retention_cleanup_on_settings_and_list():
    setup()
    from datetime import datetime, timedelta, timezone
    log_id = log_system_event(level="error", source="system",
                              message="ALOLD ancient failure")
    assert log_id
    db = SessionLocal()
    row = db.get(SystemLog, log_id)
    row.last_seen_at = datetime.now(timezone.utc) - timedelta(days=200)
    row.first_seen_at = row.last_seen_at
    db.commit(); db.close()
    # list runs retention cleanup (90 days) before answering
    assert _list(search="ALOLD")["total"] == 0
    # max_rows: seed rows directly, shrink cap via settings PUT
    db = SessionLocal()
    for i in range(105):
        db.add(SystemLog(level="error", source="system",
                         message=f"ALCAP row {i}",
                         fingerprint=f"alcap-{i:04d}" + "0" * 52,
                         occurrence_count=1))
    db.commit(); db.close()
    r = client.put("/api/v1/admin/logs/settings", headers=H,
                   json={"max_rows": 100})
    assert r.status_code == 200
    assert _list(page_size=100)["counts"]["total"] <= 100
    r = client.put("/api/v1/admin/logs/settings", headers=H,
                   json={"max_rows": 10000, "retention_days": 90,
                         "capture_warnings": True})
    assert r.status_code == 200


def test_delete_one_filtered_and_all():
    setup()
    for word in ("one", "two", "three"):
        assert log_system_event(level="error", source="api",
                                message=f"ALDEL removable {word}")
    assert log_warning(source="api", message="ALDEL removable warning")
    body = _list(search="ALDEL")
    assert body["total"] == 4
    victim = next(i["id"] for i in body["items"] if i["level"] == "error")
    r = client.delete(f"/api/v1/admin/logs/{victim}", headers=H)
    assert r.status_code == 200 and r.json() == {"deleted": 1}
    assert client.delete(f"/api/v1/admin/logs/{victim}",
                         headers=H).status_code == 404
    assert client.get(f"/api/v1/admin/logs/{victim}").status_code == 404
    # filtered delete honoring include_warnings=false keeps the warning
    r = client.delete("/api/v1/admin/logs", headers=H,
                      params={"search": "ALDEL", "include_warnings": "false"})
    assert r.json() == {"deleted": 2}
    assert _list(search="ALDEL")["total"] == 1
    r = client.delete("/api/v1/admin/logs", headers=H,
                      params={"search": "ALDEL"})
    assert r.json() == {"deleted": 1}
    assert _list(search="ALDEL")["total"] == 0
    # delete all errors + warnings (+critical): store empties
    assert log_system_event(level="critical", source="system",
                            message="ALDEL final critical")
    r = client.delete("/api/v1/admin/logs", headers=H)
    assert r.status_code == 200 and r.json()["deleted"] >= 1
    body = _list()
    assert body["total"] == 0
    assert body["counts"] == {"error": 0, "warning": 0, "critical": 0,
                              "total": 0}
    assert body["settings"] == {"capture_warnings": True,
                                "retention_days": 90, "max_rows": 10000}
