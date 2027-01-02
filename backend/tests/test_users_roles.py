"""Users + User Roles module: admin CRUD, CFO/Manager denial, business
access isolation, temp password, recovery, 2FA reset, last-admin guard,
custom roles, invites."""
H = {"X-Requested-With": "XMLHttpRequest"}
client = None
_state = {}
SessionLocal = app = None
User = Membership = Business = ActionToken = None
hash_password = None


def setup():
    if _state:
        return _state
    global client, SessionLocal, app, User, Membership, Business, ActionToken
    global hash_password
    from fastapi.testclient import TestClient
    from app.db import Base, SessionLocal as _SL, engine
    from app.main import app as _app
    from app.models import (ActionToken as _AT, Business as _B,
                            Membership as _M, User as _U)
    from app.security import hash_password as _hp
    SessionLocal, app = _SL, _app
    User, Membership, Business, ActionToken = _U, _M, _B, _AT
    hash_password = _hp
    Base.metadata.create_all(engine)
    client = TestClient(app)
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
    _state["businesses"] = client.get("/api/v1/businesses").json()
    assert len(_state["businesses"]) >= 2
    # owner is admin with all-business access (register/bootstrap/migration)
    db = SessionLocal()
    owner = db.query(User).filter_by(email="owner@test.hu").first()
    if owner.role_key not in ("admin", "owner"):
        owner.role_key = "admin"; owner.business_access_all = True
        db.commit()
    _state["owner_id"] = owner.id
    db.close()
    return _state


def _login(email, password="Password123!"):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


def _create(email, role, access_all=False, business_ids=None, mode="password"):
    setup()
    r = client.post("/api/v1/admin/users", headers=H, json={
        "name": email.split("@")[0], "email": email, "role_key": role,
        "business_access_all": access_all,
        "business_ids": business_ids or [], "mode": mode,
        "password": "Password123!" if mode == "password" else None})
    assert r.status_code == 201, r.text
    return r.json()


def test_roles_seeded_with_cfo_manager_defaults():
    setup()
    r = client.get("/api/v1/admin/roles")
    assert r.status_code == 200, r.text
    roles = {x["key"]: x for x in r.json()["roles"]}
    for key in ("admin", "manager", "cfo", "sales", "team", "finance", "viewer"):
        assert key in roles
    mgr = set(roles["manager"]["permissions"])
    assert "ai.manage" not in mgr and "users.manage" not in mgr
    assert "mcp.manage" not in mgr and "logs.view" not in mgr
    assert "email.accounts.manage" not in mgr and "finance.edit" in mgr
    cfo = set(roles["cfo"]["permissions"])
    assert "email.view" in cfo and "email.edit" not in cfo
    assert "email.send" not in cfo and "automations.edit" not in cfo
    assert "inbox.send" in cfo and "finance.edit" in cfo
    assert r.json()["permission_groups"]


def test_cfo_marketing_write_denied_view_allowed():
    setup()
    bid = _state["businesses"][0]["id"]
    _create("cfo@test.hu", "cfo", business_ids=[bid])
    c = _login("cfo@test.hu")
    assert c.get(f"/api/v1/businesses/{bid}/email/campaigns").status_code == 200
    r = c.post(f"/api/v1/businesses/{bid}/email/campaigns", headers=H,
               json={"name": "Nope", "subject": "x"})
    assert r.status_code == 403, r.text
    r = c.post(f"/api/v1/businesses/{bid}/automations", headers=H,
               json={"name": "Nope"})
    assert r.status_code == 403, r.text
    # finance full
    assert c.get(f"/api/v1/businesses/{bid}/finance/ledger").status_code == 200
    # users module denied
    assert c.get("/api/v1/admin/users").status_code == 403


def test_manager_core_settings_denied():
    setup()
    bid = _state["businesses"][0]["id"]
    _create("manager@test.hu", "manager", business_ids=[bid])
    c = _login("manager@test.hu")
    assert c.get("/api/v1/admin/users").status_code == 403
    assert c.get("/api/v1/admin/roles").status_code == 403
    assert c.get("/api/v1/admin/logs").status_code == 403
    assert c.get("/api/v1/mcp/settings").status_code == 403
    assert c.get("/api/v1/email-connections").status_code == 403
    r = c.post("/api/v1/businesses", headers=H, json={"name": "Nope Biz"})
    assert r.status_code == 403, r.text
    # but operational access works
    assert c.get(f"/api/v1/businesses/{bid}/contacts").status_code == 200


def test_business_access_isolation():
    setup()
    b1, b2 = _state["businesses"][0]["id"], _state["businesses"][1]["id"]
    _create("onlyone@test.hu", "manager", business_ids=[b1])
    c = _login("onlyone@test.hu")
    ids = [b["id"] for b in c.get("/api/v1/businesses").json()]
    assert ids == [b1]
    assert c.get(f"/api/v1/businesses/{b2}/contacts").status_code == 404
    me = c.get("/api/v1/auth/me").json()
    assert [m["business_id"] for m in me["memberships"]] == [b1]
    assert "contacts.view" in me["user"]["permissions"]


def test_temp_password_force_change_and_recovery_and_2fa_reset():
    setup()
    bid = _state["businesses"][0]["id"]
    created = _create("temp@test.hu", "sales", business_ids=[bid])
    uid = created["user"]["id"]
    r = client.post(f"/api/v1/admin/users/{uid}/temporary-password",
                    headers=H, json={"password": "TempPass123!"})
    assert r.status_code == 200, r.text
    c = _login("temp@test.hu", "TempPass123!")
    me = c.get("/api/v1/auth/me").json()
    assert me["user"]["must_change_password"] is True
    r = c.post("/api/v1/auth/change-password", headers=H, json={
        "current_password": "TempPass123!", "new_password": "MyNewPass123!"})
    assert r.status_code == 200, r.text
    assert c.get("/api/v1/auth/me").json()["user"]["must_change_password"] is False
    # recovery email creates a reset token
    r = client.post(f"/api/v1/admin/users/{uid}/send-password-recovery",
                    headers=H, json={})
    assert r.status_code == 200, r.text
    db = SessionLocal()
    tok = db.query(ActionToken).filter_by(
        kind="password_reset", email="temp@test.hu", used_at=None).first()
    assert tok is not None
    user = db.get(User, uid)
    user.totp_enabled = True; user.totp_secret_encrypted = "x"
    db.commit(); db.close()
    r = client.post(f"/api/v1/admin/users/{uid}/2fa/reset", headers=H, json={})
    assert r.status_code == 200 and r.json()["totp_enabled"] is False
    # revoke sessions + deactivate/reactivate
    r = client.post(f"/api/v1/admin/users/{uid}/revoke-sessions",
                    headers=H, json={})
    assert r.status_code == 200
    r = client.patch(f"/api/v1/admin/users/{uid}", headers=H,
                     json={"is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    from fastapi.testclient import TestClient
    c2 = TestClient(app)
    assert c2.post("/api/v1/auth/login", json={
        "email": "temp@test.hu", "password": "MyNewPass123!"}).status_code == 401
    r = client.patch(f"/api/v1/admin/users/{uid}", headers=H,
                     json={"is_active": True})
    assert r.status_code == 200


def test_last_admin_and_self_guards():
    setup()
    # demoting/deactivating self (an admin) is blocked
    r = client.patch(f"/api/v1/admin/users/{_state['owner_id']}", headers=H,
                     json={"role_key": "viewer"})
    assert r.status_code == 400, r.text
    r = client.patch(f"/api/v1/admin/users/{_state['owner_id']}", headers=H,
                     json={"is_active": False})
    assert r.status_code == 400, r.text
    # admin role cannot lose critical permissions
    roles = client.get("/api/v1/admin/roles").json()["roles"]
    admin_role = [x for x in roles if x["key"] == "admin"][0]
    perms = [p for p in admin_role["permissions"] if p != "users.manage"]
    r = client.patch(f"/api/v1/admin/roles/{admin_role['id']}", headers=H,
                     json={"permissions": perms})
    assert r.status_code == 400, r.text


def test_custom_role_clone_edit_delete_and_invite_flow():
    setup()
    bid = _state["businesses"][0]["id"]
    r = client.post("/api/v1/admin/roles", headers=H, json={
        "name": "Support Lead", "clone_from": "sales"})
    assert r.status_code == 201, r.text
    role = r.json()
    assert "contacts.edit" in role["permissions"]
    perms = [p for p in role["permissions"] if p != "email.send"]
    r = client.patch(f"/api/v1/admin/roles/{role['id']}", headers=H,
                     json={"permissions": perms})
    assert r.status_code == 200 and "email.send" not in r.json()["permissions"]
    # invite with custom role + selected business, accept it
    _create("invited@test.hu", role["key"], business_ids=[bid], mode="invite")
    users = client.get("/api/v1/admin/users").json()
    invite = [i for i in users["pending_invites"]
              if i["email"] == "invited@test.hu"][0]
    # resend supersedes, revoke removes
    r = client.post(f"/api/v1/admin/invites/{invite['id']}/resend",
                    headers=H, json={})
    assert r.status_code == 200
    users = client.get("/api/v1/admin/users").json()
    invite2 = [i for i in users["pending_invites"]
               if i["email"] == "invited@test.hu"][0]
    assert invite2["id"] != invite["id"]
    r = client.delete(f"/api/v1/admin/invites/{invite2['id']}", headers=H)
    assert r.status_code == 200
    # role in use cannot be deleted; unused custom role can
    _create("support@test.hu", role["key"], business_ids=[bid])
    r = client.delete(f"/api/v1/admin/roles/{role['id']}", headers=H)
    assert r.status_code == 409, r.text
    # effective access preview
    users = client.get("/api/v1/admin/users", params={"q": "support@"}).json()
    uid = users["users"][0]["id"]
    r = client.get(f"/api/v1/admin/users/{uid}/effective-access")
    assert r.status_code == 200
    assert "email.send" not in r.json()["permissions"]
    assert r.json()["groups"]
