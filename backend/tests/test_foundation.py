import os, tempfile
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mktemp(suffix='.db')}"
os.environ["SECRET_KEY"] = "test-secret-key-at-least-32-characters-long"
from fastapi.testclient import TestClient
from app.db import Base, engine
from app.main import app

Base.metadata.create_all(engine)
client = TestClient(app)
H = {"X-Requested-With": "XMLHttpRequest"}

def test_health():
    r = client.get("/health"); assert r.status_code == 200 and r.json()["status"] == "ok"

def test_register_owner_login_me_and_businesses():
    r = client.post("/api/v1/auth/register", json={"name":"Gerald","email":"owner@test.hu","password":"Password123!"})
    assert r.status_code == 201, r.text
    assert len(r.json()["memberships"]) == 3
    assert client.get("/api/v1/auth/me").status_code == 200
    biz = client.get("/api/v1/businesses").json()
    assert {b["name"] for b in biz} == {"Khutbif AI","Sellwithmi","Agency Services"}
    # second public registration closed
    assert client.post("/api/v1/auth/register", json={"name":"X","email":"x@test.hu","password":"Password123!"}).status_code == 403

def test_create_business_and_csrf_guard():
    assert client.post("/api/v1/businesses", json={"name":"New SaaS"}).status_code == 403  # no CSRF header
    r = client.post("/api/v1/businesses", json={"name":"New SaaS"}, headers=H)
    assert r.status_code == 201 and r.json()["role"] == "admin"

def test_invite_isolation_and_permission_denial():
    biz = client.get("/api/v1/businesses").json()
    khutbif = next(b for b in biz if b["name"]=="Khutbif AI")
    sell = next(b for b in biz if b["name"]=="Sellwithmi")
    # invite viewer to Khutbif only (existing-user path after they register via invite is covered by token flow below)
    r = client.post(f"/api/v1/businesses/{khutbif['id']}/invites", json={"email":"viewer@test.hu","role":"viewer"}, headers=H)
    assert r.status_code == 201, r.text
    # grab token from DB (email is logged in dev)
    from app.db import SessionLocal
    from app.models import ActionToken
    from app.security import hash_token
    # token plaintext unknown; instead create a known invite directly
    from datetime import datetime, timedelta, timezone
    db = SessionLocal()
    db.add(ActionToken(kind="invite", email="viewer2@test.hu", token_hash=hash_token("known-invite-token"),
        business_id=khutbif["id"], role="viewer", expires_at=datetime.now(timezone.utc)+timedelta(days=1)))
    db.commit(); db.close()
    c2 = TestClient(app)
    r = c2.post("/api/v1/auth/invite/accept", json={"token":"known-invite-token","name":"Viewer","password":"Password123!"})
    assert r.status_code == 200, r.text
    # isolation: viewer sees only Khutbif, Sellwithmi is 404
    names = [b["name"] for b in c2.get("/api/v1/businesses").json()]
    assert names == ["Khutbif AI"]
    assert c2.get(f"/api/v1/businesses/{sell['id']}").status_code == 404
    # permission denial: viewer cannot invite or view audit log
    assert c2.post(f"/api/v1/businesses/{khutbif['id']}/invites", json={"email":"a@b.hu","role":"viewer"}, headers=H).status_code == 403
    assert c2.get(f"/api/v1/businesses/{khutbif['id']}/audit-logs").status_code == 403
    # owner can view audit log
    assert client.get(f"/api/v1/businesses/{khutbif['id']}/audit-logs").status_code == 200

def test_password_reset_flow():
    assert client.post("/api/v1/auth/password-reset/request", json={"email":"owner@test.hu"}).status_code == 200
    from app.db import SessionLocal
    from app.models import ActionToken
    from app.security import hash_token
    from datetime import datetime, timedelta, timezone
    db = SessionLocal()
    db.add(ActionToken(kind="password_reset", email="owner@test.hu", token_hash=hash_token("known-reset-token"),
        expires_at=datetime.now(timezone.utc)+timedelta(hours=1)))
    db.commit(); db.close()
    assert client.post("/api/v1/auth/password-reset/confirm", json={"token":"known-reset-token","password":"NewPassword123!"}).status_code == 200
    c = TestClient(app)
    assert c.post("/api/v1/auth/login", json={"email":"owner@test.hu","password":"NewPassword123!"}).status_code == 200
    assert c.post("/api/v1/auth/login", json={"email":"owner@test.hu","password":"wrong"}).status_code == 401
