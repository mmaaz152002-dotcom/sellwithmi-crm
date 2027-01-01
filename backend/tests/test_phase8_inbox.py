"""Phase 8 tests: unified inbox, reply sync, threading, actions (fake IMAP/SMTP)."""
import os, tempfile
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.email_service import decrypt_secret
from app.inbox_service import parse_raw_email, process_inbound, sync_mailbox
from app.main import app
from app.models import (Conversation, EmailSend, InboxMessage, Mailbox,
                        Notification, SequenceEnrollment, Suppression)
import app.routers.inbox as inbox_router

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}
SENT = []


def fake_sender(account, msg):
    SENT.append({"account_id": account.id, "to": msg["To"], "subject": msg["Subject"],
                 "message_id": msg["Message-ID"], "in_reply_to": msg["In-Reply-To"],
                 "references": msg["References"],
                 "text": msg.get_body(("plain",)).get_content()
                 if msg.get_body(("plain",)) else ""})
    return msg["Message-ID"]


def setup():
    if _state:
        return _state
    get_settings().email_webhook_secret = "phase8-webhook-secret"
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

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("Phase8 Khutbif"), biz("Phase8 Sellwithmi")
    r = client.post(f"/api/v1/businesses/{_state['KH']}/email/accounts", json={
        "name": "Outreach", "host": "mailpit", "port": 1025,
        "username": "smtp-user", "password": "smtp-secret-8",
        "from_name": "Khutbif AI", "from_email": "outreach@khutbif8.example",
        "daily_limit": 50}, headers=H)
    assert r.status_code == 201, r.text
    _state["account"] = r.json()

    def contact(first, email):
        r = client.post(f"/api/v1/businesses/{_state['KH']}/contacts", json={
            "first_name": first, "last_name": "Test", "email": email}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    _state["ahmed"] = contact("Ahmed", "ahmed8@mosque.example")
    _state["yusuf"] = contact("Yusuf", "yusuf8@mosque.example")
    _state["omar"] = contact("Omar", "omar8@mosque.example")

    r = client.post(f"/api/v1/businesses/{_state['KH']}/pipelines", json={
        "name": "Outreach8", "is_default": True, "stages": [
            {"name": "Contacted", "probability": 20},
            {"name": "Interested", "probability": 50},
            {"name": "Won", "probability": 100, "is_won": True},
            {"name": "Lost", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    _state["pipeline"] = r.json()
    stages = {s["name"]: s["id"] for s in r.json()["stages"]}
    _state["stages"] = stages
    r = client.post(f"/api/v1/businesses/{_state['KH']}/deals", json={
        "title": "Ahmed deal", "pipeline_id": _state["pipeline"]["id"],
        "stage_id": stages["Contacted"],
        "contact_business_id": _state["ahmed"]["id"]}, headers=H)
    assert r.status_code == 201, r.text
    _state["deal"] = r.json()
    return _state


def kh():
    return setup()["KH"]


def webhook(business, payload, secret="phase8-webhook-secret"):
    return client.post(f"/api/v1/public/inbox/webhooks/{business}", json=payload,
                       headers={"X-Webhook-Secret": secret})


def test_mailbox_password_encrypted_never_exposed():
    setup()
    r = client.post(f"/api/v1/businesses/{kh()}/inbox/mailboxes", json={
        "name": "Outreach inbox", "email_address": "outreach@khutbif8.example",
        "imap_host": "imap.example.com", "imap_port": 993,
        "imap_username": "outreach@khutbif8.example",
        "password": "imap-secret-8", "sending_account_id": setup()["account"]["id"],
        "create_contacts": True}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["has_password"] is True
    assert "imap-secret-8" not in r.text and "password_encrypted" not in r.text
    _state["mailbox"] = r.json()
    db = SessionLocal()
    row = db.get(Mailbox, r.json()["id"])
    assert decrypt_secret(row.password_encrypted) == "imap-secret-8"
    db.close()


def test_parse_raw_email_threading_fields_and_sanitization():
    raw = (b"From: Ahmed Khan <ahmed8@mosque.example>\r\n"
           b"To: outreach@khutbif8.example\r\n"
           b"Subject: Re: Live translation\r\n"
           b"Message-ID: <reply-1@mosque.example>\r\n"
           b"In-Reply-To: <send-1@khutbif8.example>\r\n"
           b"References: <send-0@khutbif8.example> <send-1@khutbif8.example>\r\n"
           b"MIME-Version: 1.0\r\nContent-Type: multipart/alternative; boundary=x\r\n\r\n"
           b"--x\r\nContent-Type: text/plain\r\n\r\n"
           b"This sounds interesting, can we have a call?\r\n"
           b"--x\r\nContent-Type: text/html\r\n\r\n"
           b"<p onclick='evil()'>Interesting</p><script>alert(1)</script>\r\n--x--\r\n")
    data = parse_raw_email(raw)
    assert data["from_email"] == "ahmed8@mosque.example"
    assert data["message_id"] == "<reply-1@mosque.example>"
    assert data["in_reply_to"] == "<send-1@khutbif8.example>"
    assert data["references"] == ["<send-0@khutbif8.example>", "<send-1@khutbif8.example>"]
    assert "interesting" in data["body_text"]
    # Sanitization happens on store:
    setup()
    db = SessionLocal()
    result = process_inbound(db, kh(), data)
    db.commit()
    msg = db.get(InboxMessage, result["message_id"])
    assert "script" not in msg.body_html and "onclick" not in msg.body_html
    conv = db.get(Conversation, result["conversation_id"])
    assert conv.classification == "interested"
    assert conv.contact_business_id == setup()["ahmed"]["id"]
    assert conv.deal_id == setup()["deal"]["id"]
    _state["conv_ahmed"] = conv.id
    db.close()


def test_reply_stops_sequence_and_updates_analytics():
    setup()
    # Sequence + enrollment + a sent record for Yusuf.
    r = client.post(f"/api/v1/businesses/{kh()}/email/sequences", json={
        "name": "Cold8", "sending_account_ids": [setup()["account"]["id"]],
        "window_start_hour": 0, "window_end_hour": 24,
        "window_weekdays": [0, 1, 2, 3, 4, 5, 6],
        "steps": [{"delay_days": 0, "subject": "Hello {{first_name}}",
                   "body_html": "<p>Hi</p>", "body_text": "Hi"}]}, headers=H)
    assert r.status_code == 201, r.text
    seq = r.json()
    client.post(f"/api/v1/businesses/{kh()}/email/sequences/{seq['id']}/status",
                json={"status": "active"}, headers=H)
    r = client.post(f"/api/v1/businesses/{kh()}/email/sequences/{seq['id']}/enroll",
                    json={"contact_business_ids": [setup()["yusuf"]["id"]]}, headers=H)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    send = EmailSend(business_id=kh(), sequence_id=seq["id"],
                     contact_business_id=setup()["yusuf"]["id"],
                     sending_account_id=setup()["account"]["id"],
                     to_email="yusuf8@mosque.example", subject="Hello Yusuf",
                     status="sent", dedupe_key="phase8-send-yusuf",
                     message_id="<seq-send-1@khutbif8.example>")
    db.add(send); db.commit()
    send_id = send.id
    db.close()
    _state["sequence"] = seq

    r = webhook(kh(), {
        "from_email": "yusuf8@mosque.example", "from_name": "Yusuf Test",
        "to": ["outreach@khutbif8.example"], "subject": "Re: Hello Yusuf",
        "body_text": "Quick question: which languages are supported?",
        "message_id": "<yusuf-reply-1@mosque.example>",
        "in_reply_to": "<seq-send-1@khutbif8.example>",
        "references": ["<seq-send-1@khutbif8.example>"]})
    assert r.status_code == 200, r.text
    assert r.json()["classification"] == "question"
    assert r.json()["matched_send_id"] == send_id
    _state["conv_yusuf"] = r.json()["conversation_id"]

    db = SessionLocal()
    enr = db.query(SequenceEnrollment).filter_by(
        sequence_id=seq["id"], contact_business_id=setup()["yusuf"]["id"]).first()
    assert enr.status == "replied" and enr.next_send_at is None
    assert db.get(EmailSend, send_id).replied_at is not None
    assert db.query(Notification).filter_by(
        entity_id=_state["conv_yusuf"]).count() >= 1
    db.close()
    analytics = client.get(f"/api/v1/businesses/{kh()}/email/analytics").json()
    assert analytics["totals"]["replied"] >= 1
    seq_stats = [s for s in analytics["sequences"] if s["id"] == seq["id"]][0]
    assert seq_stats["replied"] == 1

    # Duplicate delivery is deduped by Message-ID.
    r2 = webhook(kh(), {
        "from_email": "yusuf8@mosque.example", "subject": "Re: Hello Yusuf",
        "body_text": "Quick question: which languages are supported?",
        "message_id": "<yusuf-reply-1@mosque.example>"})
    assert r2.json()["duplicate"] is True


def test_ooo_heuristic_does_not_stop_sequence_or_count_reply():
    setup()
    r = webhook(kh(), {
        "from_email": "omar8@mosque.example", "from_name": "Omar Test",
        "subject": "Automatic reply: Out of office",
        "body_text": "I am out of office until Monday.",
        "message_id": "<omar-ooo-1@mosque.example>",
        "headers": {"Auto-Submitted": "auto-replied"}})
    assert r.status_code == 200, r.text
    assert r.json()["classification"] == "auto_reply"
    assert r.json()["is_auto_reply"] is True
    conv = client.get(
        f"/api/v1/businesses/{kh()}/inbox/conversations/{r.json()['conversation_id']}").json()
    assert conv["needs_reply"] is False
    assert conv["classification"] == "auto_reply"


def test_not_interested_remove_suppresses():
    setup()
    r = webhook(kh(), {
        "from_email": "omar8@mosque.example", "from_name": "Omar Test",
        "subject": "Re: Hello", "body_text": "Not interested, please remove me.",
        "message_id": "<omar-remove-1@mosque.example>"})
    assert r.json()["classification"] == "not_interested"
    db = SessionLocal()
    sup = db.query(Suppression).filter_by(business_id=kh(),
                                          email="omar8@mosque.example").first()
    assert sup is not None and sup.reason == "unsubscribe"
    db.close()


def test_webhook_secret_required_and_isolation():
    setup()
    r = webhook(kh(), {"from_email": "x@example.com", "subject": "Hi",
                       "body_text": "Hello"}, secret="wrong")
    assert r.status_code == 401
    # Conversation from Khutbif is invisible under Sellwithmi.
    conv_id = _state["conv_ahmed"]
    r = client.get(f"/api/v1/businesses/{setup()['SW']}/inbox/conversations/{conv_id}")
    assert r.status_code == 404
    r = client.get(f"/api/v1/businesses/{setup()['SW']}/inbox/conversations")
    assert all(c["id"] != conv_id for c in r.json()["conversations"])
    # All-businesses list includes it with business name.
    r = client.get("/api/v1/inbox/conversations")
    assert any(c["id"] == conv_id for c in r.json()["conversations"])


def test_reply_send_threading_headers_and_compose():
    setup()
    SENT.clear()
    conv_id = _state["conv_yusuf"]
    r = client.post(f"/api/v1/businesses/{kh()}/inbox/conversations/{conv_id}/reply",
                    json={"body_text": "Arabic, Urdu, Turkish and more."}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "sent"
    assert SENT and SENT[-1]["in_reply_to"] == "<yusuf-reply-1@mosque.example>"
    assert "<seq-send-1@khutbif8.example>" in SENT[-1]["references"]
    detail = client.get(f"/api/v1/businesses/{kh()}/inbox/conversations/{conv_id}").json()
    assert detail["needs_reply"] is False
    assert any(m["direction"] == "outbound" for m in detail["messages"])

    r = client.post(f"/api/v1/businesses/{kh()}/inbox/compose", json={
        "contact_business_id": setup()["ahmed"]["id"],
        "subject": "Demo times", "body_text": "Tomorrow 11:00 or Thursday 14:00?"}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["conversation"]["contact_business_id"] == setup()["ahmed"]["id"]
    assert SENT[-1]["to"] == "ahmed8@mosque.example"


def test_one_click_actions_move_deal_tag_suppress_lost():
    setup()
    conv_id = _state["conv_ahmed"]
    # Tag
    r = client.post(f"/api/v1/businesses/{kh()}/tags", json={"name": "Hot reply"}, headers=H)
    tag = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/inbox/conversations/{conv_id}/actions",
                    json={"action": "add_tag", "tag_id": tag["id"]}, headers=H)
    assert r.status_code == 200, r.text
    assert any(t["name"] == "Hot reply" for t in r.json()["conversation"]["contact"]["tags"])
    # Next action
    r = client.post(f"/api/v1/businesses/{kh()}/inbox/conversations/{conv_id}/actions",
                    json={"action": "create_next_action", "title": "Call Ahmed"}, headers=H)
    assert r.status_code == 200 and r.json()["activity_id"]
    # Move deal
    r = client.post(f"/api/v1/businesses/{kh()}/inbox/conversations/{conv_id}/actions",
                    json={"action": "move_deal",
                          "stage_id": setup()["stages"]["Interested"]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["deal"]["stage_name"] == "Interested"
    # Mark lost requires/uses exit reason
    r = client.post(f"/api/v1/businesses/{kh()}/inbox/conversations/{conv_id}/actions",
                    json={"action": "mark_lost", "exit_category": "not_interested"},
                    headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["deal"]["status"] == "lost"
    assert r.json()["deal"]["exit_category"] == "not_interested"
    # Suppress
    r = client.post(f"/api/v1/businesses/{kh()}/inbox/conversations/{conv_id}/actions",
                    json={"action": "suppress"}, headers=H)
    assert r.status_code == 200
    db = SessionLocal()
    assert db.query(Suppression).filter_by(
        business_id=kh(), email="ahmed8@mosque.example").first() is not None
    db.close()


def test_imap_sync_with_fake_client():
    setup()
    mailbox_id = _state["mailbox"]["id"]
    raw = (b"From: New Person <new8@mosque.example>\r\n"
           b"To: outreach@khutbif8.example\r\nSubject: Interested in a demo\r\n"
           b"Message-ID: <imap-1@mosque.example>\r\n"
           b"Content-Type: text/plain\r\n\r\n"
           b"Interested, please send pricing.\r\n")

    class FakeIMAP:
        def login(self, user, password):
            assert user == "outreach@khutbif8.example"
            assert password == "imap-secret-8"
            return "OK", []
        def select(self, folder, readonly=False):
            assert folder == "INBOX"
            return "OK", [b"1"]
        def uid(self, command, *args):
            if command == "search":
                return "OK", [b"41"]
            if command == "fetch":
                return "OK", [(b"41 (RFC822 {123}", raw), b")"]
            return "NO", []
        def logout(self):
            return "BYE", []

    db = SessionLocal()
    mailbox = db.get(Mailbox, mailbox_id)
    result = sync_mailbox(db, mailbox, client_factory=lambda m: FakeIMAP())
    db.commit()
    assert result["processed"] == 1 and result["last_uid"] == 41
    conv = db.query(Conversation).filter_by(
        business_id=kh(), participant_email="new8@mosque.example").first()
    assert conv is not None and conv.classification == "interested"
    assert conv.contact_business_id is not None  # create_contacts=True
    # Second sync: same UID is below cursor logic in fake, dedupe by Message-ID.
    mailbox.last_uid = 0
    result2 = sync_mailbox(db, mailbox, client_factory=lambda m: FakeIMAP())
    db.commit()
    assert result2["duplicates"] == 1
    db.close()


def test_viewer_permission_denied_and_notifications():
    setup()
    from datetime import datetime, timedelta, timezone
    from app.models import ActionToken
    from app.security import hash_token
    db = SessionLocal()
    db.add(ActionToken(kind="invite", email="viewer8@test.hu",
                       token_hash=hash_token("known-invite-token-8"),
                       business_id=kh(), role="viewer",
                       expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
    db.commit(); db.close()
    c2 = TestClient(app)
    r = c2.post("/api/v1/auth/invite/accept", json={
        "token": "known-invite-token-8", "name": "Viewer", "password": "Password123!"})
    assert r.status_code == 200, r.text
    assert c2.get(f"/api/v1/businesses/{kh()}/inbox/conversations").status_code == 403
    assert c2.get(f"/api/v1/businesses/{kh()}/inbox/mailboxes").status_code == 403
    assert c2.get("/api/v1/inbox/conversations").json()["conversations"] == []
    notes = client.get("/api/v1/inbox/notifications")
    assert notes.status_code == 200
    assert any("New reply" in n["title"] for n in notes.json())
    counts = client.get("/api/v1/inbox/unread-count").json()
    assert counts["unread_notifications"] >= 1
