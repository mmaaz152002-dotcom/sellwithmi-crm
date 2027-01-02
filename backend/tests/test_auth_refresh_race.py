"""Regression: intermittent "Not authenticated" from access-token expiry +
refresh rotation races (parallel requests / multiple tabs).

Frontend now refreshes single-flight and retries once; backend must not
401 a tab that presented the same refresh token while another tab's
rotation was in flight, but reuse of a rotated token after the grace
window is still treated as theft.
"""
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import RefreshToken, User
from app.security import hash_password, hash_token

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
PASSWORD = "Password123!"


def _client_with_user():
    email = f"race-{uuid.uuid4().hex[:12]}@test.hu"
    db = SessionLocal()
    db.add(User(name="Race", email=email, password_hash=hash_password(PASSWORD)))
    db.commit(); db.close()
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return c, email


def _tab(refresh_cookie):
    t = TestClient(app)
    t.cookies.set("refresh_token", refresh_cookie)
    return t


def test_expired_access_then_refresh_restores_session():
    c, _ = _client_with_user()
    # Access cookie max_age == JWT TTL, so expiry means the cookie is gone.
    c.cookies.delete("access_token")
    r = c.get("/api/v1/auth/me")
    assert r.status_code == 401 and "Not authenticated" in r.text
    assert c.post("/api/v1/auth/refresh", headers=H).status_code == 200
    assert c.get("/api/v1/auth/me").status_code == 200


def test_parallel_refresh_same_token_all_succeed():
    c, _ = _client_with_user()
    token = c.cookies.get("refresh_token")
    results = []

    def tab():
        results.append(_tab(token).post("/api/v1/auth/refresh", headers=H).status_code)

    threads = [threading.Thread(target=tab) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [200, 200, 200, 200], results


def test_replay_within_grace_succeeds_and_session_survives():
    c, _ = _client_with_user()
    old = c.cookies.get("refresh_token")
    assert c.post("/api/v1/auth/refresh", headers=H).status_code == 200
    newest = c.cookies.get("refresh_token")
    assert newest != old
    # Second tab arriving late with the pre-rotation token.
    late = _tab(old)
    assert late.post("/api/v1/auth/refresh", headers=H).status_code == 200
    # The winner's session was not nuked by the replay.
    assert _tab(newest).post("/api/v1/auth/refresh", headers=H).status_code == 200


def test_reuse_after_grace_rejected_and_sessions_revoked():
    c, email = _client_with_user()
    old = c.cookies.get("refresh_token")
    assert c.post("/api/v1/auth/refresh", headers=H).status_code == 200
    newest = c.cookies.get("refresh_token")
    # Age the rotation beyond the grace window (successor aged with it so
    # the chain is still recognisable, as it would be in real time).
    past = datetime.now(timezone.utc) - timedelta(
        seconds=get_settings().refresh_reuse_grace_seconds + 3600)
    db = SessionLocal()
    rec = db.query(RefreshToken).filter_by(token_hash=hash_token(old)).one()
    rec.revoked_at = past
    rec.last_used_at = past
    succ = db.query(RefreshToken).filter_by(token_hash=hash_token(newest)).one()
    succ.created_at = past
    db.commit(); db.close()

    assert _tab(old).post("/api/v1/auth/refresh", headers=H).status_code == 401
    # Theft response: the live successor session is revoked too.
    assert _tab(newest).post("/api/v1/auth/refresh", headers=H).status_code == 401
    # A fresh login still works.
    fresh = TestClient(app)
    assert fresh.post("/api/v1/auth/login",
                      json={"email": email, "password": PASSWORD}).status_code == 200


def test_logout_revocation_is_not_grace_resurrected_or_nuking():
    c, email = _client_with_user()
    first = c.cookies.get("refresh_token")
    assert c.post("/api/v1/auth/refresh", headers=H).status_code == 200
    second = c.cookies.get("refresh_token")
    assert c.post("/api/v1/auth/logout", headers=H).status_code == 200
    # Neither the rotated predecessor (within grace) nor the logged-out
    # successor may resurrect the session.
    assert _tab(first).post("/api/v1/auth/refresh", headers=H).status_code == 401
    assert _tab(second).post("/api/v1/auth/refresh", headers=H).status_code == 401
    # Replaying them must not revoke a later fresh login.
    fresh = TestClient(app)
    assert fresh.post("/api/v1/auth/login",
                      json={"email": email, "password": PASSWORD}).status_code == 200
    assert _tab(first).post("/api/v1/auth/refresh", headers=H).status_code == 401
    assert fresh.get("/api/v1/auth/me").status_code == 200
    assert fresh.post("/api/v1/auth/refresh", headers=H).status_code == 200


def test_expired_refresh_token_rejected_without_nuking_session():
    c, email = _client_with_user()
    db = SessionLocal()
    user = db.query(User).filter_by(email=email).one()
    db.add(RefreshToken(user_id=user.id, token_hash=hash_token("long-expired-token"),
                        expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
    db.commit(); db.close()
    assert _tab("long-expired-token").post(
        "/api/v1/auth/refresh", headers=H).status_code == 401
    assert c.post("/api/v1/auth/refresh", headers=H).status_code == 200
