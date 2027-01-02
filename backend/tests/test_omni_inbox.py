"""Omni inbox + AI segmentation: shared mailboxes, per-user read state,
reply-from correctness, rules/AI segmentation, correction rules,
notification filtering, backfill cost guard."""
import os, tempfile
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.email_connections_service import sync_identity_shadows
from app.inbox_service import process_inbound
from app.main import app
from app.models import (Business, Conversation, EmailConnection, EmailIdentity,
                        EmailIdentityAssignment, Mailbox, Membership,
                        Notification, User)
from app.security import hash_password
import app.routers.inbox as inbox_router

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}
SENT = []


def fake_sender(account, msg):
    SENT.append({"from": msg["From"], "to": msg["To"]})
    return msg["Message-ID"]


def _login(email, password="Password123!"):
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


def setup():
    if _state:
        return _state
    inbox_router.send_smtp = fake_sender
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/register", json={
            "name": "Gerald", "email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code in (200, 201), r.text
    r = client.post("/api/v1/businesses", json={"name": "Omni Biz"}, headers=H)
    assert r.status_code == 201, r.text
    biz = r.json()["id"]
    db = SessionLocal()
    users = {}
    for name, email in [("Anna", "anna@omni.example"), ("Bela", "bela@omni.example"),
                        ("Csaba", "csaba@omni.example")]:
        u = db.query(User).filter_by(email=email).first()
        if u is None:
            u = User(name=name, email=email,
                     password_hash=hash_password("Password123!"),
                     role_key="manager")
            db.add(u); db.flush()
        if not db.query(Membership).filter_by(user_id=u.id, business_id=biz).first():
            db.add(Membership(user_id=u.id, business_id=biz, role="manager"))
        users[name] = u.id
    conn = EmailConnection(name="Omni conn", provider="smtp", host="mailpit",
                           port=1025, username="u", imap_host="imap.example.com",
                           imap_username="u")
    db.add(conn); db.flush()
    boxes = {}
    for label, email, assignees in [
            ("info", "info@omni.example", ["Anna", "Bela"]),
            ("sales", "sales@omni.example", ["Anna"])]:
        ident = EmailIdentity(connection_id=conn.id, name=label,
                              from_name="Omni", from_email=email)
        db.add(ident); db.flush()
        for name in assignees:
            db.add(EmailIdentityAssignment(
                identity_id=ident.id, business_id=biz, user_id=users[name],
                can_inbox=True, is_default_inbox=(label == "info")))
        db.flush()
        sync_identity_shadows(db, ident)
        box = db.query(Mailbox).filter_by(business_id=biz,
                                          email_identity_id=ident.id).one()
        boxes[label] = box.id
    db.commit(); db.close()
    _state.update({"biz": biz, "users": users, "boxes": boxes})
    return _state


def inbound(box_label, sender, subject, body="Hello", headers=None, mid=None):
    st = setup()
    db = SessionLocal()
    box = db.get(Mailbox, st["boxes"][box_label])
    result = process_inbound(db, st["biz"], {
        "from_email": sender, "from_name": sender.split("@")[0],
        "to": [box.email_address], "subject": subject, "body_text": body,
        "headers": headers or {}, "message_id": mid or f"<{subject}@x>"}, mailbox=box)
    db.commit(); db.close()
    return result


def test_shared_mailbox_one_shadow_multi_user():
    st = setup()
    db = SessionLocal()
    boxes = db.query(Mailbox).filter_by(business_id=st["biz"]).all()
    assert len(boxes) == 2  # info + sales, info shared by Anna+Bela = 1 box
    info = db.get(Mailbox, st["boxes"]["info"])
    assert info.assignment_user_id is None
    db.close()
    anna = _login("anna@omni.example")
    r = anna.get("/api/v1/inbox/mailboxes")
    assert r.status_code == 200, r.text
    emails = {m["email_address"] for m in r.json()["mailboxes"]}
    assert emails == {"info@omni.example", "sales@omni.example"}  # multi per user
    bela = _login("bela@omni.example")
    emails = {m["email_address"] for m in bela.get("/api/v1/inbox/mailboxes").json()["mailboxes"]}
    assert emails == {"info@omni.example"}  # isolation: no sales@
    csaba = _login("csaba@omni.example")
    assert csaba.get("/api/v1/inbox/mailboxes").json()["mailboxes"] == []


def test_segmentation_rules_and_views_and_notifications():
    st = setup()
    inbound("info", "news@vendor.example", "Weekly digest",
            headers={"List-Unsubscribe": "<https://x/unsub>"})
    inbound("sales", "lead@mosque.example", "Interested in display",
            body="Please send pricing, we want a demo")
    inbound("info", "no-reply@bank.example", "Your receipt",
            body="Payment received, invoice attached")
    db = SessionLocal()
    cats = {c.subject: c.category for c in db.query(Conversation).filter_by(
        business_id=st["biz"]).all()}
    db.close()
    assert cats["Weekly digest"] == "newsletter"
    assert cats["Your receipt"] == "billing"
    anna = _login("anna@omni.example")
    r = anna.get(f"/api/v1/businesses/{st['biz']}/inbox/conversations?view=customers")
    subjects = {c["subject"] for c in r.json()["conversations"]}
    assert "Weekly digest" not in subjects  # newsletter segregated
    assert "Interested in display" in subjects
    r = anna.get(f"/api/v1/businesses/{st['biz']}/inbox/conversations?view=newsletters")
    assert {c["subject"] for c in r.json()["conversations"]} == {"Weekly digest"}
    # mailbox filter + badge fields
    r = anna.get(f"/api/v1/businesses/{st['biz']}/inbox/conversations"
                 f"?view=all&mailbox_id={st['boxes']['sales']}")
    rows = r.json()["conversations"]
    assert rows and all(c["mailbox_email"] == "sales@omni.example" for c in rows)
    assert all(c["mailbox_color"] for c in rows)
    # notification filtering: newsletter/billing did not notify Anna
    db = SessionLocal()
    notes = db.query(Notification).filter_by(user_id=st["users"]["Anna"]).all()
    titles = " ".join(n.title + (n.body or "") for n in notes)
    assert "Weekly digest" not in titles
    db.close()


def test_per_user_read_state_shared():
    st = setup()
    res = inbound("info", "customer@shop.example", "Shared thread question",
                  body="Can you help with setup?")
    conv_id = res["conversation_id"]
    anna, bela = _login("anna@omni.example"), _login("bela@omni.example")
    for c in (anna, bela):
        r = c.get(f"/api/v1/businesses/{st['biz']}/inbox/conversations?view=all")
        row = next(x for x in r.json()["conversations"] if x["id"] == conv_id)
        assert row["unread_count"] >= 1
    r = anna.patch(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{conv_id}",
                   json={"unread": False}, headers=H)
    assert r.status_code == 200 and r.json()["unread_count"] == 0
    r = bela.get(f"/api/v1/businesses/{st['biz']}/inbox/conversations?view=all")
    row = next(x for x in r.json()["conversations"] if x["id"] == conv_id)
    assert row["unread_count"] >= 1  # Bela still unread
    # assignee + internal note on shared thread
    r = anna.patch(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{conv_id}",
                   json={"assigned_user_id": st["users"]["Bela"]}, headers=H)
    assert r.status_code == 200 and r.json()["assigned_name"] == "Bela"
    r = anna.post(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{conv_id}/notes",
                  json={"body": "I called them, Bela please reply"}, headers=H)
    assert r.status_code == 201
    # Csaba (no mailbox access) cannot see it
    csaba = _login("csaba@omni.example")
    r = csaba.get(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{conv_id}")
    assert r.status_code == 404


def test_reply_from_receiving_mailbox_and_correction_rule():
    st = setup()
    res = inbound("sales", "buyer@shop.example", "Sales question",
                  body="What is the price?")
    conv_id = res["conversation_id"]
    anna = _login("anna@omni.example")
    SENT.clear()
    r = anna.post(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{conv_id}/reply",
                  json={"body_text": "Here is pricing"}, headers=H)
    assert r.status_code == 201, r.text
    assert "sales@omni.example" in SENT[-1]["from"]  # not default info@
    # manual correction -> sender rule applies to next mail
    r = anna.patch(f"/api/v1/businesses/{st['biz']}/inbox/conversations/{conv_id}",
                   json={"category": "support"}, headers=H)
    assert r.status_code == 200 and r.json()["category"] == "support"
    res2 = inbound("sales", "buyer@shop.example", "Another thing",
                   body="thanks", mid="<another@x>")
    db = SessionLocal()
    conv = db.get(Conversation, res2["conversation_id"])
    assert conv.category == "support" and conv.category_source == "rule"
    assert "Sender rule" in (conv.category_reason or "")
    db.close()


def test_ai_segmentation_only_when_uncertain(monkeypatch):
    st = setup()
    import app.ai_service as ai
    import app.inbox_segmentation as seg
    calls = []
    monkeypatch.setattr(ai, "is_configured", lambda: True)
    class S: auto_classify = True
    monkeypatch.setattr(ai, "get_ai_settings", lambda db, bid: S())
    def fake_ai(db, conv, data):
        calls.append(data["subject"])
        return {"category": "support", "confidence": 88, "reason": "fake AI"}
    monkeypatch.setattr(ai, "segment_conversation_ai", fake_ai)
    # uncertain sender/subject -> AI
    res = inbound("info", "random@person.example", "Hello there",
                  body="I have a thing to discuss", mid="<uncertain@x>")
    db = SessionLocal()
    conv = db.get(Conversation, res["conversation_id"])
    assert conv.category == "support" and conv.category_source == "ai"
    db.close()
    assert calls == ["Hello there"]
    # rule-confident newsletter -> no AI call
    inbound("info", "news2@vendor.example", "Digest 2",
            headers={"List-Unsubscribe": "<https://x>"}, mid="<digest2@x>")
    assert calls == ["Hello there"]


def test_backfill_and_settings():
    st = setup()
    db = SessionLocal()
    conv = Conversation(business_id=st["biz"], subject="Old thread",
                        normalized_subject="old thread",
                        participant_email="old@person.example")
    db.add(conv); db.commit(); conv_id = conv.id; db.close()
    anna = _login("anna@omni.example")
    r = anna.post(f"/api/v1/businesses/{st['biz']}/inbox/segment-backfill",
                  json={"limit": 100, "use_ai": False}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["processed"] >= 1
    db = SessionLocal()
    assert db.get(Conversation, conv_id).category is not None
    db.close()
    r = anna.patch(f"/api/v1/businesses/{st['biz']}/inbox/settings",
                   json={"auto_archive_newsletters_days": 0,
                         "notify_categories": ["customer_lead"]}, headers=H)
    assert r.status_code == 200, r.text
    res = inbound("info", "news3@vendor.example", "Digest 3",
                  headers={"List-Unsubscribe": "<https://x>"}, mid="<digest3@x>")
    db = SessionLocal()
    assert db.get(Conversation, res["conversation_id"]).status == "archived"
    db.close()
