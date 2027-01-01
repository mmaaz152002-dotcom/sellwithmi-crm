"""Phase 7 tests: email sending engine with a fake SMTP sender (no real mail)."""
import os, re, tempfile
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix="-p7.db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.email_service import decrypt_secret, process_due_jobs
from app.main import app
from app.models import EmailSend, SendingAccount, Suppression
import app.routers.email as email_router
Base.metadata.create_all(engine)

H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}
SENT = []  # captured fake-SMTP messages


def fake_sender(account, msg):
    SENT.append({"account_id": account.id, "from": msg["From"], "to": msg["To"],
                 "subject": msg["Subject"], "message_id": msg["Message-ID"],
                 "html": msg.get_body(("html",)).get_content() if msg.get_body(("html",)) else "",
                 "text": msg.get_body(("plain",)).get_content() if msg.get_body(("plain",)) else ""})
    return msg["Message-ID"]


def setup():
    if _state:
        return _state
    get_settings().email_webhook_secret = "test-webhook-secret"
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    if r.status_code != 200:  # standalone run: first-owner registration
        r = client.post("/api/v1/auth/register", json={
            "name": "Gerald", "email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code in (200, 201), r.text

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("Phase7 Khutbif"), biz("Phase7 Sellwithmi")

    def account(business, name, email, cap=50):
        r = client.post(f"/api/v1/businesses/{business}/email/accounts", json={
            "name": name, "host": "mailpit", "port": 1025, "username": "smtp-user",
            "password": "super-secret-smtp-password", "from_name": "Khutbif AI",
            "from_email": email, "daily_limit": cap}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    _state["acc1"] = account(_state["KH"], "Outreach 1", "outreach1@khutbif.example")
    _state["acc2"] = account(_state["KH"], "Outreach 2", "outreach2@khutbif.example", cap=1)

    def contact(business, first, email, lifecycle="lead", status="subscribed"):
        r = client.post(f"/api/v1/businesses/{business}/contacts", json={
            "first_name": first, "last_name": "Test", "email": email,
            "lifecycle_stage": lifecycle, "email_status": status}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    _state["ahmed"] = contact(_state["KH"], "Ahmed", "ahmed7@mosque.example")
    _state["yusuf"] = contact(_state["KH"], "Yusuf", "yusuf7@mosque.example")
    _state["customer"] = contact(_state["KH"], "Cust", "customer7@mosque.example",
                                 lifecycle="customer")
    _state["unsub"] = contact(_state["KH"], "Uma", "uma7@mosque.example",
                              status="unsubscribed")
    return _state


def kh():
    return setup()["KH"]


def process():
    db = SessionLocal()
    try:
        return process_due_jobs(db, limit=100, sender=fake_sender)
    finally:
        db.close()


def test_account_password_encrypted_never_exposed():
    setup()
    acc = setup()["acc1"]
    assert acc["has_password"] is True
    assert "password" not in acc and "super-secret" not in str(acc)
    listed = client.get(f"/api/v1/businesses/{kh()}/email/accounts").json()
    assert "super-secret" not in str(listed)
    db = SessionLocal()
    row = db.get(SendingAccount, acc["id"])
    assert row.password_encrypted != "super-secret-smtp-password"
    assert decrypt_secret(row.password_encrypted) == "super-secret-smtp-password"
    db.close()


def test_template_render_sanitize_and_preview():
    r = client.post(f"/api/v1/businesses/{kh()}/email/templates", json={
        "name": "Intro", "subject": "Salam {{first_name|there}}",
        "body_html": "<p onclick='evil()'>Hi {{first_name}}</p><script>alert(1)</script>"
                     "<a href='javascript:alert(1)'>bad</a><a href='https://khutbif.example'>ok</a>",
        "body_text": "Hi {{first_name|there}}"}, headers=H)
    assert r.status_code == 201, r.text
    assert "script" not in r.json()["body_html"] and "onclick" not in r.json()["body_html"]
    assert "javascript:" not in r.json()["body_html"]
    _state["template"] = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/email/templates/preview", json={
        "subject": "Salam {{first_name|there}} {{missing|friend}}",
        "body_html": "<p>{Hello|Assalamu alaikum} {{first_name}}</p>",
        "body_text": "Hi", "contact_business_id": setup()["ahmed"]["id"]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["subject"] == "Salam Ahmed friend"
    assert "Ahmed" in r.json()["body_html"]


def test_domain_dns_check(monkeypatch):
    r = client.post(f"/api/v1/businesses/{kh()}/email/domains",
                    json={"domain": "khutbif.example", "dkim_selector": "mail"}, headers=H)
    assert r.status_code == 201, r.text
    domain = r.json()
    records = {"khutbif.example": ["v=spf1 include:_spf.example ~all"],
               "mail._domainkey.khutbif.example": ["v=DKIM1; k=rsa; p=ABC"],
               "_dmarc.khutbif.example": ["v=DMARC1; p=quarantine"]}
    monkeypatch.setattr(email_router, "_txt_records", lambda name: records.get(name, []))
    r = client.post(f"/api/v1/businesses/{kh()}/email/domains/{domain['id']}/check-dns",
                    headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["spf_status"] == r.json()["dkim_status"] == r.json()["dmarc_status"] == "ok"


def test_campaign_send_tracking_unsubscribe_and_suppression():
    SENT.clear()
    # Suppress Yusuf manually before campaign: audience must exclude him.
    r = client.post(f"/api/v1/businesses/{kh()}/email/suppressions",
                    json={"email": "yusuf7@mosque.example", "reason": "manual"}, headers=H)
    assert r.status_code == 201, r.text
    r = client.post(f"/api/v1/businesses/{kh()}/email/campaigns", json={
        "name": "Launch", "sending_account_id": setup()["acc1"]["id"],
        "subject": "Salam {{first_name}}", "subject_b": "Hello {{first_name}}",
        "ab_split_percent": 100,
        "body_html": "<p>Hi {{first_name}}</p><a href='https://khutbif.example/demo'>Demo</a>",
        "body_text": "Hi {{first_name}}", "audience_type": "all_subscribed"}, headers=H)
    assert r.status_code == 201, r.text
    campaign = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/email/campaigns/audience-count",
                    json={"name": "x", "audience_type": "all_subscribed"}, headers=H)
    assert r.json()["count"] == 2  # Ahmed + customer; Yusuf suppressed, Uma unsubscribed
    r = client.post(f"/api/v1/businesses/{kh()}/email/campaigns/{campaign['id']}/send",
                    headers=H)
    assert r.status_code == 200 and r.json()["queued_recipients"] == 2, r.text
    results = process()
    assert any(x.get("sent") == 2 for x in results), results
    assert {m["to"] for m in SENT} == {"ahmed7@mosque.example", "customer7@mosque.example"}
    assert all(m["subject"].startswith("Hello") for m in SENT)  # A/B variant B at 100%
    ahmed_msg = next(m for m in SENT if m["to"].startswith("ahmed7"))
    assert "/api/v1/public/email/click/" in ahmed_msg["html"]
    assert "/api/v1/public/email/open/" in ahmed_msg["html"]
    # Click tracking redirects and records.
    click_url = re.search(r'href="([^"]*/click/[^"]+)"', ahmed_msg["html"]).group(1)
    path = click_url.split("localhost:8000", 1)[1]
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "https://khutbif.example/demo"
    # Unsubscribe flow (GET page, POST confirm) suppresses per business.
    unsub_url = re.search(r'href="([^"]*/unsubscribe/[^"]+)"', ahmed_msg["html"]).group(1)
    path = unsub_url.split("localhost:8000", 1)[1]
    assert client.get(path).status_code == 200
    assert client.post(path).status_code == 200
    db = SessionLocal()
    assert db.query(Suppression).filter_by(
        business_id=kh(), email="ahmed7@mosque.example", reason="unsubscribe").first()
    send = db.query(EmailSend).filter_by(campaign_id=campaign["id"],
                                         to_email="ahmed7@mosque.example").first()
    assert send.clicked_count == 1 and send.opened_count == 1 and send.variant == "B"
    db.close()
    stats = client.get(f"/api/v1/businesses/{kh()}/email/analytics").json()
    assert stats["totals"]["sent"] >= 2 and stats["totals"]["clicked"] == 1
    assert stats["unsubscribed"] == 1
    _state["campaign"] = campaign


def test_suppression_after_queue_blocks_send():
    SENT.clear()
    r = client.post(f"/api/v1/businesses/{kh()}/contacts", json={
        "first_name": "Late", "email": "late7@mosque.example"}, headers=H)
    late = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/email/campaigns", json={
        "name": "Late suppression", "sending_account_id": setup()["acc1"]["id"],
        "subject": "Hi", "body_html": "<p>Hi</p>", "body_text": "Hi",
        "audience_type": "all_subscribed"}, headers=H)
    campaign = r.json()
    client.post(f"/api/v1/businesses/{kh()}/email/campaigns/{campaign['id']}/send", headers=H)
    # Suppress after queueing, before worker runs.
    client.post(f"/api/v1/businesses/{kh()}/contacts/{late['id']}/email-suppression",
                json={"action": "suppress"}, headers=H)
    process()
    assert all(m["to"] != "late7@mosque.example" for m in SENT)
    db = SessionLocal()
    send = db.query(EmailSend).filter_by(campaign_id=campaign["id"],
                                         to_email="late7@mosque.example").first()
    assert send.status == "skipped_suppressed"
    db.close()


def make_sequence(name, account_ids, steps, cap=None):
    r = client.post(f"/api/v1/businesses/{kh()}/email/sequences", json={
        "name": name, "sending_account_ids": account_ids,
        "window_start_hour": 0, "window_end_hour": 24,
        "window_weekdays": [0, 1, 2, 3, 4, 5, 6], "daily_cap": cap,
        "steps": steps}, headers=H)
    assert r.status_code == 201, r.text
    seq = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/email/sequences/{seq['id']}/status",
                    json={"status": "active"}, headers=H)
    assert r.status_code == 200, r.text
    return seq


def test_sequence_enrollment_steps_ab_and_customer_exclusion():
    SENT.clear()
    seq = make_sequence("Cold outreach", [setup()["acc1"]["id"]], [
        {"delay_days": 0, "subject": "Step1 {{first_name}}", "body_html": "<p>One</p>",
         "body_text": "One", "subject_b": "Step1B {{first_name}}", "ab_split_percent": 100},
        {"delay_days": 0, "subject": "Step2", "body_html": "<p>Two</p>", "body_text": "Two"}])
    # New lead + existing customer (excluded) + Ahmed (unsubscribed in campaign test)
    r = client.post(f"/api/v1/businesses/{kh()}/contacts", json={
        "first_name": "Bilal", "email": "bilal7@mosque.example"}, headers=H)
    bilal = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/email/sequences/{seq['id']}/enroll", json={
        "contact_business_ids": [bilal["id"], setup()["customer"]["id"],
                                 setup()["ahmed"]["id"]]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["enrolled"] == 1 and r.json()["skipped_customers"] == 1
    process()  # step 1
    assert len(SENT) == 1 and SENT[0]["subject"] == "Step1B Bilal"  # A/B B variant
    process()  # step 2 (delay 0)
    assert len(SENT) == 2 and SENT[1]["subject"] == "Step2"
    enrollments = client.get(
        f"/api/v1/businesses/{kh()}/email/sequences/{seq['id']}/enrollments").json()
    assert enrollments[0]["status"] == "completed"
    detail = client.get(f"/api/v1/businesses/{kh()}/email/sequences").json()
    mine = next(s for s in detail if s["id"] == seq["id"])
    assert mine["steps"][0]["variant_b"]["sent"] == 1
    _state["seq"] = seq


def test_sequence_stop_on_unsubscribe():
    SENT.clear()
    seq = make_sequence("Stop test", [setup()["acc1"]["id"]], [
        {"delay_days": 0, "subject": "S1", "body_html": "<p>1</p>", "body_text": "1"},
        {"delay_days": 0, "subject": "S2", "body_html": "<p>2</p>", "body_text": "2"}])
    r = client.post(f"/api/v1/businesses/{kh()}/contacts", json={
        "first_name": "Stop", "email": "stop7@mosque.example"}, headers=H)
    contact = r.json()
    client.post(f"/api/v1/businesses/{kh()}/email/sequences/{seq['id']}/enroll",
                json={"contact_business_ids": [contact["id"]]}, headers=H)
    process()
    assert len(SENT) == 1
    client.post(f"/api/v1/businesses/{kh()}/email/suppressions",
                json={"email": "stop7@mosque.example", "reason": "unsubscribe"}, headers=H)
    process()
    assert len(SENT) == 1  # step 2 never sent
    enrollments = client.get(
        f"/api/v1/businesses/{kh()}/email/sequences/{seq['id']}/enrollments").json()
    assert enrollments[0]["status"] == "unsubscribed"


def test_caps_and_rotation():
    SENT.clear()
    # acc2 cap=1 already unused; acc1 has sends today. New account cap=1 for clean math.
    r = client.post(f"/api/v1/businesses/{kh()}/email/accounts", json={
        "name": "Outreach 3", "host": "mailpit", "port": 1025,
        "from_email": "outreach3@khutbif.example", "daily_limit": 1}, headers=H)
    acc3 = r.json()
    seq = make_sequence("Rotation", [setup()["acc2"]["id"], acc3["id"]], [
        {"delay_days": 0, "subject": "R", "body_html": "<p>R</p>", "body_text": "R"}])
    ids = []
    for i in range(3):
        r = client.post(f"/api/v1/businesses/{kh()}/contacts", json={
            "first_name": f"Rot{i}", "email": f"rot{i}7@mosque.example"}, headers=H)
        ids.append(r.json()["id"])
    client.post(f"/api/v1/businesses/{kh()}/email/sequences/{seq['id']}/enroll",
                json={"contact_business_ids": ids}, headers=H)
    process()
    assert len(SENT) == 2  # one per account (cap 1 each), third deferred
    assert {m["account_id"] for m in SENT} == {setup()["acc2"]["id"], acc3["id"]}
    queue = client.get(f"/api/v1/businesses/{kh()}/email/queue").json()
    assert queue["stats"]["pending"] >= 1


def test_bounce_webhook_suppresses_and_stops():
    setup()
    # Wrong secret rejected.
    r = client.post(f"/api/v1/public/email/webhooks/{kh()}",
                    json={"type": "bounce", "email": "bilal7@mosque.example"},
                    headers={"X-Webhook-Secret": "wrong"})
    assert r.status_code == 401
    r = client.post(f"/api/v1/public/email/webhooks/{kh()}",
                    json={"type": "bounce", "email": "bilal7@mosque.example",
                          "reason": "mailbox not found"},
                    headers={"X-Webhook-Secret": "test-webhook-secret"})
    assert r.status_code == 200, r.text
    db = SessionLocal()
    assert db.query(Suppression).filter_by(business_id=kh(),
                                           email="bilal7@mosque.example",
                                           reason="bounce").first()
    db.close()
    status = client.get(
        f"/api/v1/businesses/{kh()}/contacts/{_state['ahmed']['id']}/email-status").json()
    assert status["suppressed"] is True and status["email_status"] == "unsubscribed"


def test_isolation_and_permissions():
    setup()
    sw = setup()["SW"]
    # Owner of both: Khutbif account not visible under Sellwithmi routes.
    r = client.patch(f"/api/v1/businesses/{sw}/email/accounts/{setup()['acc1']['id']}",
                     json={"name": "Hijack"}, headers=H)
    assert r.status_code == 404
    assert client.get(f"/api/v1/businesses/{sw}/email/campaigns").json() == []
    assert client.get(f"/api/v1/businesses/{sw}/email/suppressions").json() == []
    # Viewer (foundation test user, Khutbif member only in original business)
    # has no email permissions in this business either way -> 404/403, never data.
    c2 = TestClient(app)
    r = c2.post("/api/v1/auth/login",
                json={"email": "viewer2@test.hu", "password": "Password123!"})
    if r.status_code != 200:
        return  # viewer fixture only exists in full-suite run
    assert c2.get(f"/api/v1/businesses/{kh()}/email/accounts").status_code in (403, 404)
    assert c2.post(f"/api/v1/businesses/{kh()}/email/campaigns",
                   json={"name": "Nope"}, headers=H).status_code in (403, 404)
