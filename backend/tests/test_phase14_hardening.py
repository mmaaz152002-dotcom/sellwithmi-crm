import os, tempfile
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mkdtemp()}/phase14.db")
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")
from fastapi.testclient import TestClient
from app.db import Base, engine, SessionLocal
from app.main import app
from app.config import Settings, validate_settings
from app.security import totp_code

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)

PW = "NewPassword123!"  # foundation tests reset the shared owner password
def _owner():
    # Shared test DB across phase files: reuse foundation owner, never register.
    r = client.post("/api/v1/auth/login", json={"email":"owner@test.hu","password":PW})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/register", json={"name":"Owner","email":"owner@test.hu","password":PW})
    assert r.status_code in (200, 201), r.text
    return client

def test_security_headers_and_request_id():
    r = client.get("/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers.get("x-request-id")
    assert r.json()["phase"] == "0-14"
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["database"] == "ok"

def test_production_config_validation():
    bad = Settings(environment="production", secret_key="change-me", debug=True,
                   cors_origins="*", cookie_secure=False, seed_owner_password="ChangeMe123!")
    problems = validate_settings(bad)
    assert len(problems) >= 4
    good = Settings(environment="production", secret_key="x"*48, debug=False,
                    cors_origins="https://crm.example.com", frontend_url="https://crm.example.com",
                    cookie_secure=True, seed_owner_password="Str0ng!Unique#42",
                    email_credential_encryption_key="test-fernet-key")
    assert validate_settings(good) == []

def test_2fa_full_flow_and_recovery_code():
    c = _owner()
    assert c.get("/api/v1/auth/2fa/status").json()["enabled"] is False
    r = c.post("/api/v1/auth/2fa/setup", json={"password":PW}, headers=H)
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    bad = c.post("/api/v1/auth/2fa/enable", json={"password":PW,"code":"000000"}, headers=H)
    assert bad.status_code == 401
    r = c.post("/api/v1/auth/2fa/enable", json={"password":PW,"code":totp_code(secret)}, headers=H)
    assert r.status_code == 200, r.text
    recovery = r.json()["recovery_codes"]; assert len(recovery) == 8
    # secret not stored in plaintext
    from app.models import User
    db = SessionLocal(); u = db.query(User).filter_by(email="owner@test.hu").first()
    assert secret not in (u.totp_secret_encrypted or ""); db.close()
    # login now requires 2FA challenge
    c2 = TestClient(app)
    r = c2.post("/api/v1/auth/login", json={"email":"owner@test.hu","password":PW})
    assert r.status_code == 200 and r.json().get("requires_2fa") is True
    challenge = r.json()["challenge_token"]
    assert c2.post("/api/v1/auth/2fa/verify", json={"challenge_token":challenge,"code":"000000"}).status_code == 401
    r = c2.post("/api/v1/auth/2fa/verify", json={"challenge_token":challenge,"code":totp_code(secret)})
    assert r.status_code == 200, r.text
    # recovery code works once
    c3 = TestClient(app)
    r = c3.post("/api/v1/auth/login", json={"email":"owner@test.hu","password":PW,"totp_code":recovery[0]})
    assert r.status_code == 200 and "memberships" in r.json()
    c4 = TestClient(app)
    r = c4.post("/api/v1/auth/login", json={"email":"owner@test.hu","password":PW,"totp_code":recovery[0]})
    assert r.status_code == 401  # reused recovery code rejected
    # disable with password + code
    r = c.post("/api/v1/auth/2fa/disable", json={"password":PW,"code":totp_code(secret)}, headers=H)
    assert r.status_code == 200 and r.json()["enabled"] is False

def test_sessions_list_and_revoke():
    c = _owner()
    sessions = c.get("/api/v1/auth/sessions").json()
    assert sessions and any(s["current"] for s in sessions)
    other = next((s for s in sessions if not s["current"]), None)
    if other:
        assert c.delete(f"/api/v1/auth/sessions/{other['id']}", headers=H).status_code == 200
    r = c.post("/api/v1/auth/sessions/revoke-others", headers=H)
    assert r.status_code == 200
    remaining = c.get("/api/v1/auth/sessions").json()
    assert all(s["current"] for s in remaining)

def test_login_rate_limit():
    c = TestClient(app)
    codes = [c.post("/api/v1/auth/login", json={"email":"nobody@test.hu","password":"wrong"}).status_code
             for _ in range(25)]
    assert 429 in codes
    from app.main import _hits; _hits.clear()  # don't poison later phase files

def test_remove_sample_data_dry_run():
    import subprocess, sys
    r = subprocess.run([sys.executable, "-m", "app.remove_sample_data"],
                       capture_output=True, text=True, cwd=os.path.join(os.path.dirname(__file__), ".."),
                       env={**os.environ})
    assert r.returncode == 0, r.stderr
    assert "Dry run" in r.stdout
