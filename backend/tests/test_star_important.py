"""Star/important emails: per-user star on shared mailboxes, Starred
filter + count, bulk star, auto-star rules (category + sender), MCP
starred filter schema."""
import os, tempfile
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.email_connections_service import sync_identity_shadows
from app.inbox_service import process_inbound
from app.main import app
from app.models import (Conversation, EmailConnection, EmailIdentity,
                        EmailIdentityAssignment, Mailbox, Membership, User)
from app.security import hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}


def _login(email, password="Password123!"):
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


def setup():
    if _state:
        return _state
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/register", json={
            "name": "Gerald", "email": "owner@test.hu",
            "password": "Password123!"})
    assert r.status_code in (200, 201), r.text
    r = client.post("/api/v1/businesses", json={"name": "Star Biz"}, headers=H)
    assert r.status_code == 201, r.text
    biz = r.json()["id"]
    db = SessionLocal()
    users = {}
    for name, email in [("Anna", "anna@star.example"),
                        ("Bela", "bela@star.example")]:
        u = db.query(User).filter_by(email=email).first()
        if u is None:
            u = User(name=name, email=email,
                     password_hash=hash_password("Password123!"),
                     role_key="manager")
            db.add(u); db.flush()
        if not db.query(Membership).filter_by(user_id=u.id,
                                              business_id=biz).first():
            db.add(Membership(user_id=u.id, business_id=biz, role="manager"))
        users[name] = u.id
    conn = EmailConnection(name="Star conn", provider="smtp", host="mailpit",
                           port=1025, username="u",
                           imap_host="imap.example.com", imap_username="u")
    db.add(conn); db.flush()
    ident = EmailIdentity(connection_id=conn.id, name="info",
                          from_name="Star", from_email="info@star.example")
    db.add(ident); db.flush()
    for name in ("Anna", "Bela"):
        db.add(EmailIdentityAssignment(
            identity_id=ident.id, business_id=biz, user_id=users[name],
            can_inbox=True, is_default_inbox=True))
    db.flush()
    sync_identity_shadows(db, ident)
    box = db.query(Mailbox).filter_by(business_id=biz,
                                      email_identity_id=ident.id).one()
    box_id = box.id
    db.commit(); db.close()
    _state.update({"biz": biz, "users": users, "box": box_id})
    return _state


def inbound(sender, subject, body="Hello", headers=None):
    st = setup()
    db = SessionLocal()
    box = db.get(Mailbox, st["box"])
    result = process_inbound(db, st["biz"], {
        "from_email": sender, "from_name": sender.split("@")[0],
        "to": [box.email_address], "subject": subject, "body_text": body,
        "headers": headers or {}, "message_id": f"<{subject}@x>"}, mailbox=box)
    db.commit(); db.close()
    return result


def _conv_id(subject):
    db = SessionLocal()
    conv = db.query(Conversation).filter_by(subject=subject).one()
    cid = conv.id
    db.close()
    return cid


def test_star_is_per_user_on_shared_mailbox():
    st = setup()
    inbound("customer@x.example", "Star me please")
    cid = _conv_id("Star me please")
    anna = _login("anna@star.example")
    bela = _login("bela@star.example")
    r = anna.patch(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{cid}",
                   json={"is_starred": True}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["is_starred"] is True
    # Bela shares the mailbox but not Anna's star.
    r = bela.get(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{cid}")
    assert r.json()["is_starred"] is False
    r = anna.get("/api/v1/inbox/conversations?starred=true&view=all")
    ids = [c["id"] for c in r.json()["conversations"]]
    assert cid in ids and r.json()["starred_count"] >= 1
    r = bela.get("/api/v1/inbox/conversations?starred=true&view=all")
    assert cid not in [c["id"] for c in r.json()["conversations"]]
    # Search + starred combine.
    r = anna.get("/api/v1/inbox/conversations?starred=true&view=all"
                 "&search=Star%20me")
    assert cid in [c["id"] for c in r.json()["conversations"]]
    # Unstar.
    r = anna.patch(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{cid}",
                   json={"is_starred": False}, headers=H)
    assert r.json()["is_starred"] is False


def test_bulk_star_and_skip_inaccessible():
    st = setup()
    inbound("a@x.example", "Bulk one")
    inbound("b@x.example", "Bulk two")
    anna = _login("anna@star.example")
    items = [{"business_id": st["biz"], "conversation_id": _conv_id(s)}
             for s in ("Bulk one", "Bulk two")]
    items.append({"business_id": st["biz"], "conversation_id": "missing"})
    r = anna.post("/api/v1/inbox/conversations/bulk-star",
                  json={"items": items, "starred": True}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json() == {"updated": 2, "skipped": 1, "starred": True}
    r = anna.get("/api/v1/inbox/conversations?filter=starred&view=all")
    subjects = {c["subject"] for c in r.json()["conversations"]}
    assert {"Bulk one", "Bulk two"} <= subjects


def test_auto_star_category_and_sender_rules():
    st = setup()
    owner = client
    r = owner.patch(f"/api/v1/businesses/{st['biz']}/inbox/settings",
                    json={"auto_star_categories": ["billing"],
                          "auto_star_senders": ["vip@x.example"]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["auto_star_categories"] == ["billing"]
    inbound("billing@host.example", "Invoice payment received",
            body="Your invoice payment received, thank you.")
    inbound("vip@x.example", "VIP hello")
    inbound("random@x.example", "Ordinary hello there friend")
    anna = _login("anna@star.example")
    r = anna.get("/api/v1/inbox/conversations?starred=true&view=all"
                 "&page_size=50")
    subjects = {c["subject"] for c in r.json()["conversations"]}
    assert "Invoice payment received" in subjects
    assert "VIP hello" in subjects
    assert "Ordinary hello there friend" not in subjects
    # Invalid category rejected.
    r = owner.patch(f"/api/v1/businesses/{st['biz']}/inbox/settings",
                    json={"auto_star_categories": ["nope"]}, headers=H)
    assert r.status_code == 422


def test_auto_star_applies_to_existing_on_settings_save():
    st = setup()
    inbound("late@x.example", "Existing support thread",
            body="I have a problem, it is not working, please help me.")
    anna = _login("anna@star.example")
    r = anna.get("/api/v1/inbox/conversations?starred=true&view=all"
                 "&search=Existing%20support")
    assert not r.json()["conversations"]
    r = client.patch(f"/api/v1/businesses/{st['biz']}/inbox/settings",
                     json={"auto_star_categories": ["billing", "support"]},
                     headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["auto_star_applied"] >= 1
    r = anna.get("/api/v1/inbox/conversations?starred=true&view=all"
                 "&search=Existing%20support")
    assert r.json()["conversations"]


def test_mcp_search_conversations_has_starred_filter():
    from app.mcp_registry import get_tool
    tool = get_tool("crm_search_conversations")
    assert tool is not None
    assert "starred" in tool.input_schema["properties"]
