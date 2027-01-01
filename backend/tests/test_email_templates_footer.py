"""Email templates (private/shared per user+business), business footer,
user signature, recipient preview, appended-once sending, migration 0015."""

# NOTE: app imports deferred to setup() — this module is collected before
# test_foundation, and importing app.db here would bind the engine before
# foundation sets DATABASE_URL for the suite (same pattern as finance).
H = {"X-Requested-With": "XMLHttpRequest"}
client = None
_state = {}
SENT = []
Base = SessionLocal = engine = app = None
Company = ContactBusiness = Conversation = CustomField = CustomFieldValue = None
Membership = SendingAccount = User = None
hash_password = process_due_jobs = None

FOOTER_TEXT = "TF Alpha footer line"
SIG_TEXT = "Sales One signature"
IDENTITY_SIG = "Identity signature"


def fake_sender(account, msg):
    SENT.append({"account_id": getattr(account, "id", None), "to": msg["To"],
                 "subject": msg["Subject"],
                 "html": msg.get_body(("html",)).get_content()
                 if msg.get_body(("html",)) else "",
                 "text": msg.get_body(("plain",)).get_content()
                 if msg.get_body(("plain",)) else ""})
    return msg["Message-ID"]


def setup():
    if _state:
        return _state
    global client, Base, SessionLocal, engine, app
    global Company, ContactBusiness, Conversation, CustomField, CustomFieldValue
    global Membership, SendingAccount, User, hash_password, process_due_jobs
    from fastapi.testclient import TestClient
    from app.db import Base as _Base, SessionLocal as _SL, engine as _engine
    from app.email_service import process_due_jobs as _pdj
    from app.main import app as _app
    from app.models import (Company as _Co, ContactBusiness as _CB,
                            Conversation as _Conv, CustomField as _CF,
                            CustomFieldValue as _CFV, Membership as _Mem,
                            SendingAccount as _SA, User as _User)
    from app.security import hash_password as _hp
    Base, SessionLocal, engine, app = _Base, _SL, _engine, _app
    Company, ContactBusiness, Conversation = _Co, _CB, _Conv
    CustomField, CustomFieldValue = _CF, _CFV
    Membership, SendingAccount, User = _Mem, _SA, _User
    hash_password, process_due_jobs = _hp, _pdj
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
    _state["owner_id"] = r.json()["user"]["id"]

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["A"], _state["B"] = biz("TF Alpha"), biz("TF Beta")
    db = SessionLocal()
    users = {}
    for key, email, role, business in [
            ("sales1", "sales1-tf@test.hu", "sales", _state["A"]),
            ("sales2", "sales2-tf@test.hu", "sales", _state["A"]),
            ("manager", "manager-tf@test.hu", "manager", _state["A"]),
            ("viewer", "viewer-tf@test.hu", "viewer", _state["A"]),
            ("sales_b", "salesb-tf@test.hu", "sales", _state["B"])]:
        user = db.query(User).filter_by(email=email).first()
        if not user:
            user = User(name=key.replace("_", " ").title(), email=email,
                        password_hash=hash_password("Password123!"))
            db.add(user); db.flush()
        if not db.query(Membership).filter_by(
                user_id=user.id, business_id=business).first():
            db.add(Membership(user_id=user.id, business_id=business, role=role))
        users[key] = user.id
    db.commit(); db.close()
    _state["users"] = users

    r = client.post(f"/api/v1/businesses/{_state['A']}/email/accounts", json={
        "name": "TF Outreach", "host": "mailpit", "port": 1025,
        "from_name": "Alpha Team", "from_email": "hello@tf.example",
        "daily_limit": 100}, headers=H)
    assert r.status_code == 201, r.text
    _state["account"] = r.json()["id"]
    db = SessionLocal()
    acc = db.get(SendingAccount, _state["account"])
    acc.signature = IDENTITY_SIG
    db.commit(); db.close()

    r = client.post(f"/api/v1/businesses/{_state['A']}/contacts", json={
        "first_name": "Ahmed", "last_name": "Test",
        "email": "ahmed-tf@mosque.example", "email_status": "subscribed"},
        headers=H)
    assert r.status_code == 201, r.text
    _state["contact"] = r.json()["id"]
    db = SessionLocal()
    company = Company(business_id=_state["A"], name="Al-Noor Mosque")
    db.add(company); db.flush()
    cb = db.get(ContactBusiness, _state["contact"])
    cb.company_id = company.id
    field = CustomField(business_id=_state["A"], key="mosque_size",
                        label="Mosque size", field_type="text")
    db.add(field); db.flush()
    db.add(CustomFieldValue(business_id=_state["A"],
                            contact_business_id=cb.id,
                            custom_field_id=field.id, value='"large"'))
    conv = Conversation(business_id=_state["A"], contact_business_id=cb.id,
                        subject="Demo question",
                        normalized_subject="demo question",
                        participant_email="ahmed-tf@mosque.example",
                        participant_name="Ahmed Test")
    db.add(conv); db.commit()
    _state["conversation"] = conv.id
    db.close()
    return _state


def login(email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    r = c.post("/api/v1/auth/login",
               json={"email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    return c


def ensure_footer_and_signature():
    setup()
    manager = login("manager-tf@test.hu")
    r = manager.put(f"/api/v1/businesses/{_state['A']}/email/footer", json={
        "enabled": True, "body_html": f"<p>{FOOTER_TEXT}</p>",
        "body_text": FOOTER_TEXT, "logo_url": "https://tf.example/logo.png",
        "address": "1 Alpha Street", "legal_text": "TF Alpha Kft legal",
        "links": "Website | https://tf.example"}, headers=H)
    assert r.status_code == 200, r.text
    sales1 = login("sales1-tf@test.hu")
    r = sales1.put(f"/api/v1/businesses/{_state['A']}/email/my-signature", json={
        "enabled": True, "body_html": f"<p>{SIG_TEXT}</p>",
        "body_text": SIG_TEXT}, headers=H)
    assert r.status_code == 200, r.text
    return sales1


def test_private_isolation_shared_visibility_and_edit_rights():
    setup()
    sales1, sales2 = login("sales1-tf@test.hu"), login("sales2-tf@test.hu")
    manager, viewer = login("manager-tf@test.hu"), login("viewer-tf@test.hu")
    sales_b = login("salesb-tf@test.hu")
    A, B = _state["A"], _state["B"]

    r = sales1.post(f"/api/v1/businesses/{A}/email/templates", json={
        "name": "My reply", "subject": "Re: {{first_name}}",
        "body_html": "<p>Thanks {{first_name}}</p>", "purpose": "reply",
        "visibility": "private"}, headers=H)
    assert r.status_code == 201, r.text
    private = r.json()
    assert private["is_mine"] is True and private["can_edit"] is True
    assert private["category"] == "reply" and private["variables"] == ["first_name"]
    assert private["created_by_name"] == "Sales1"
    assert private["body_text"] == "Thanks {{first_name}}"  # text fallback

    r = sales1.post(f"/api/v1/businesses/{A}/email/templates", json={
        "name": "Team cold", "subject": "Salam", "body_text": "Hello team",
        "category": "cold_outreach", "visibility": "shared"}, headers=H)
    assert r.status_code == 201, r.text
    shared = r.json()
    assert shared["purpose"] == "campaign"  # mapped from category
    assert shared["body_html"] == "<p>Hello team</p>"  # html fallback

    # Private: invisible + 404 to other sales, manager and owner alike.
    for other in (sales2, manager, client):
        listed = other.get(f"/api/v1/businesses/{A}/email/templates").json()
        assert private["id"] not in {t["id"] for t in listed}
        assert other.get(
            f"/api/v1/businesses/{A}/email/templates/{private['id']}").status_code == 404
        assert other.patch(
            f"/api/v1/businesses/{A}/email/templates/{private['id']}",
            json={"name": "Hijack"}, headers=H).status_code == 404
        assert other.delete(
            f"/api/v1/businesses/{A}/email/templates/{private['id']}",
            headers=H).status_code == 404
    # Shared: visible in-business only, creator + manager edit, others don't.
    listed = sales2.get(f"/api/v1/businesses/{A}/email/templates").json()
    row = next(t for t in listed if t["id"] == shared["id"])
    assert row["is_mine"] is False and row["can_edit"] is False
    assert sales2.patch(f"/api/v1/businesses/{A}/email/templates/{shared['id']}",
                        json={"name": "Nope"}, headers=H).status_code == 403
    assert sales_b.get(f"/api/v1/businesses/{B}/email/templates").json() == [] or \
        shared["id"] not in {t["id"] for t in
                             sales_b.get(f"/api/v1/businesses/{B}/email/templates").json()}
    assert sales_b.get(
        f"/api/v1/businesses/{A}/email/templates/{shared['id']}").status_code == 404
    r = manager.patch(f"/api/v1/businesses/{A}/email/templates/{shared['id']}",
                      json={"subject": "Salam alaikum"}, headers=H)
    assert r.status_code == 200 and r.json()["can_edit"] is True
    # Only the creator changes visibility.
    assert manager.patch(f"/api/v1/businesses/{A}/email/templates/{shared['id']}",
                         json={"visibility": "private"}, headers=H).status_code == 422
    r = sales1.patch(f"/api/v1/businesses/{A}/email/templates/{private['id']}",
                     json={"visibility": "shared"}, headers=H)
    assert r.status_code == 200 and r.json()["visibility"] == "shared"
    # Filters + viewer (no email/inbox permission) cannot list or create.
    rows = sales1.get(f"/api/v1/businesses/{A}/email/templates?purpose=reply").json()
    assert {t["id"] for t in rows} == {private["id"]}
    assert viewer.get(f"/api/v1/businesses/{A}/email/templates").status_code == 403
    assert viewer.post(f"/api/v1/businesses/{A}/email/templates",
                       json={"name": "X"}, headers=H).status_code == 403
    assert sales1.post(f"/api/v1/businesses/{A}/email/templates", json={
        "name": "Bad", "visibility": "everyone"}, headers=H).status_code == 422


def test_footer_permission_and_own_signature():
    setup()
    sales1, sales2 = login("sales1-tf@test.hu"), login("sales2-tf@test.hu")
    viewer = login("viewer-tf@test.hu")
    A = _state["A"]
    assert sales1.put(f"/api/v1/businesses/{A}/email/footer",
                      json={"enabled": True, "body_text": "Nope"},
                      headers=H).status_code == 403
    assert viewer.get(f"/api/v1/businesses/{A}/email/footer").status_code == 403
    ensure_footer_and_signature()
    r = sales1.get(f"/api/v1/businesses/{A}/email/footer")
    assert r.status_code == 200
    footer = r.json()
    assert footer["enabled"] is True and footer["can_edit"] is False
    assert footer["links"] == [{"label": "Website", "url": "https://tf.example"}]
    assert footer["logo_url"].endswith("logo.png")
    manager = login("manager-tf@test.hu")
    assert manager.put(f"/api/v1/businesses/{A}/email/footer", json={
        "enabled": True, "logo_url": "javascript:alert(1)"},
        headers=H).status_code == 422
    assert manager.put(f"/api/v1/businesses/{A}/email/footer", json={
        "enabled": True, "links": [{"label": "Bad", "url": "javascript:x"}]},
        headers=H).status_code == 422
    # Signature is own-only: sales2 sees their own (empty), never sales1's.
    assert sales1.get(f"/api/v1/businesses/{A}/email/my-signature").json()["body_text"] == SIG_TEXT
    assert sales2.get(f"/api/v1/businesses/{A}/email/my-signature").json()["body_text"] == ""
    assert viewer.put(f"/api/v1/businesses/{A}/email/my-signature",
                      json={"body_text": "x"}, headers=H).status_code == 403
    # A disabled user signature governs: no identity-signature fallback.
    sales2.put(f"/api/v1/businesses/{A}/email/my-signature", json={
        "enabled": False, "body_text": "Hidden sig"}, headers=H)
    preview = sales2.post(f"/api/v1/businesses/{A}/email/preview", json={
        "subject": "Hi", "body_text": "Body", "purpose": "reply",
        "sending_account_id": _state["account"]}, headers=H).json()
    assert "Hidden sig" not in preview["text"]
    assert IDENTITY_SIG not in preview["text"]
    assert FOOTER_TEXT in preview["text"]


def test_preview_variables_conversation_sanitize_and_once():
    sales1 = ensure_footer_and_signature()
    A = _state["A"]
    body = {"subject": "Salam {{first_name}} from {{business_name}}",
            "body_html": "<p onclick='x()'>Hi {{full_name}} at {{company}} "
                         "({{mosque_size}}), {{sender_name}} &lt;{{sender_email}}&gt;</p>"
                         "<script>alert(1)</script>",
            "body_text": "", "conversation_id": _state["conversation"],
            "sending_account_id": _state["account"], "purpose": "reply"}
    r = sales1.post(f"/api/v1/businesses/{A}/email/preview", json=body, headers=H)
    assert r.status_code == 200, r.text
    preview = r.json()
    assert preview["from_name"] == "Alpha Team"
    assert preview["from_email"] == "hello@tf.example"
    assert preview["subject"] == "Salam Ahmed from TF Alpha"
    assert "Ahmed Test at Al-Noor Mosque (large)" in preview["html"]
    assert "script" not in preview["html"] and "onclick" not in preview["html"]
    assert preview["variables"]["contact_email"] == "ahmed-tf@mosque.example"
    assert preview["variables"]["sender_email"] == "hello@tf.example"
    # Signature then footer, exactly once, in both formats; identity
    # signature is not added on top of the user signature.
    assert preview["html"].count('data-crm-signature="1"') == 1
    assert preview["html"].count('data-crm-footer="1"') == 1
    assert preview["html"].index(SIG_TEXT) < preview["html"].index(FOOTER_TEXT)
    assert preview["text"].count(SIG_TEXT) == 1
    assert preview["text"].count(FOOTER_TEXT) == 1
    assert IDENTITY_SIG not in preview["html"] and IDENTITY_SIG not in preview["text"]
    assert "logo.png" in preview["html"] and "TF Alpha Kft legal" in preview["text"]
    # Pasting the preview back in does not duplicate signature/footer.
    r = sales1.post(f"/api/v1/businesses/{A}/email/preview", json={
        "subject": preview["subject"], "body_html": preview["html"],
        "body_text": preview["text"], "conversation_id": _state["conversation"],
        "sending_account_id": _state["account"], "purpose": "reply"}, headers=H)
    again = r.json()
    assert again["html"].count('data-crm-footer="1"') == 1
    assert again["text"].count(FOOTER_TEXT) == 1
    assert again["text"].count(SIG_TEXT) == 1
    # Campaign preview: unsubscribe placeholder after the footer, once.
    r = sales1.post(f"/api/v1/businesses/{A}/email/preview", json={
        "subject": "Hi {{first_name}}", "body_text": "Campaign body",
        "contact_business_id": _state["contact"], "purpose": "campaign"},
        headers=H)
    camp = r.json()
    assert camp["html"].count('data-crm-unsubscribe="preview"') == 1
    assert camp["html"].index(FOOTER_TEXT) < camp["html"].index("Unsubscribe")
    assert camp["text"].count("Unsubscribe: (link added when sending)") == 1
    # Legacy template preview endpoint keeps its keys and renderer.
    r = sales1.post(f"/api/v1/businesses/{A}/email/templates/preview", json={
        "subject": "Salam {{first_name|there}}", "body_html": "<p>Hi</p>",
        "body_text": "Hi", "contact_business_id": _state["contact"]}, headers=H)
    assert r.status_code == 200 and r.json()["subject"] == "Salam Ahmed"
    assert "body_html" in r.json() and "variables" in r.json()


def test_inbox_reply_matches_preview_and_appends_once(monkeypatch):
    sales1 = ensure_footer_and_signature()
    import app.routers.inbox as inbox_router
    monkeypatch.setattr(inbox_router, "send_smtp", fake_sender)
    A = _state["A"]
    draft = {"subject": "Re: Demo question",
             "body_html": "<p>Hi {{first_name}}, demo works.</p>",
             "body_text": "Hi {{first_name}}, demo works."}
    preview = sales1.post(f"/api/v1/businesses/{A}/email/preview", json={
        **draft, "conversation_id": _state["conversation"],
        "sending_account_id": _state["account"], "purpose": "reply"},
        headers=H).json()
    SENT.clear()
    r = sales1.post(
        f"/api/v1/businesses/{A}/inbox/conversations/{_state['conversation']}/reply",
        json={**draft, "sending_account_id": _state["account"]}, headers=H)
    assert r.status_code == 201, r.text
    assert SENT and SENT[-1]["to"] == "ahmed-tf@mosque.example"
    assert "Hi Ahmed, demo works." in SENT[-1]["html"]
    assert SENT[-1]["html"].count('data-crm-footer="1"') == 1
    assert SENT[-1]["html"].count('data-crm-signature="1"') == 1
    assert SENT[-1]["text"].count(FOOTER_TEXT) == 1
    assert SENT[-1]["html"].strip() == preview["html"].strip()
    # Replying with the already-rendered preview body stays exactly once.
    r = sales1.post(
        f"/api/v1/businesses/{A}/inbox/conversations/{_state['conversation']}/reply",
        json={"body_html": preview["html"], "body_text": preview["text"],
              "sending_account_id": _state["account"]}, headers=H)
    assert r.status_code == 201, r.text
    assert SENT[-1]["html"].count('data-crm-footer="1"') == 1
    assert SENT[-1]["text"].count(FOOTER_TEXT) == 1
    assert SENT[-1]["text"].count(SIG_TEXT) == 1
    # Compose goes through the same renderer.
    r = sales1.post(f"/api/v1/businesses/{A}/inbox/compose", json={
        "contact_business_id": _state["contact"], "subject": "Hello {{first_name}}",
        "body_text": "Compose body", "sending_account_id": _state["account"]},
        headers=H)
    assert r.status_code == 201, r.text
    assert SENT[-1]["subject"] == "Hello Ahmed"
    assert SENT[-1]["text"].count(FOOTER_TEXT) == 1


def _send_campaign(c, subject, body_html, body_text):
    A = _state["A"]
    r = c.post(f"/api/v1/businesses/{A}/email/campaigns", json={
        "name": subject, "sending_account_id": _state["account"],
        "subject": subject, "body_html": body_html, "body_text": body_text,
        "audience_type": "all_subscribed"}, headers=H)
    assert r.status_code == 201, r.text
    campaign = r.json()
    r = c.post(f"/api/v1/businesses/{A}/email/campaigns/{campaign['id']}/send",
               json={}, headers=H)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    process_due_jobs(db, limit=100, sender=fake_sender)
    db.close()
    return [m for m in SENT if m["subject"] == subject]


def test_campaign_and_sequence_footer_before_unsubscribe_once():
    sales1 = ensure_footer_and_signature()
    A = _state["A"]
    SENT.clear()
    # Owner has no user signature row -> identity signature fallback.
    msgs = _send_campaign(client, "Owner campaign TF",
                          "<p>Hi {{first_name}}</p>", "Hi {{first_name}}")
    assert msgs, SENT
    msg = msgs[-1]
    assert msg["html"].count('data-crm-footer="1"') == 1
    assert msg["html"].count("/unsubscribe/") == 1
    assert msg["html"].index(IDENTITY_SIG) < msg["html"].index(FOOTER_TEXT) \
        < msg["html"].index("/unsubscribe/")
    assert msg["text"].count(FOOTER_TEXT) == 1
    assert msg["text"].count("Unsubscribe: http") == 1
    # Creator with a user signature: user signature wins, identity absent.
    msgs = _send_campaign(sales1, "Sales campaign TF",
                          "<p>Hello</p>", "Hello")
    msg = msgs[-1]
    assert SIG_TEXT in msg["text"] and IDENTITY_SIG not in msg["text"]
    assert msg["html"].count('data-crm-footer="1"') == 1
    assert msg["html"].count("/unsubscribe/") == 1
    # Body already containing footer + preview placeholder: footer stays
    # once and the placeholder becomes the real unsubscribe link once.
    preview = sales1.post(f"/api/v1/businesses/{A}/email/preview", json={
        "subject": "Pasted TF", "body_text": "Pasted body",
        "contact_business_id": _state["contact"], "purpose": "campaign"},
        headers=H).json()
    msgs = _send_campaign(sales1, "Pasted TF", preview["html"], preview["text"])
    msg = msgs[-1]
    assert msg["html"].count('data-crm-footer="1"') == 1
    assert msg["html"].count("/unsubscribe/") == 1
    assert "link added when sending" not in msg["html"]
    assert "link added when sending" not in msg["text"]
    assert msg["text"].count(FOOTER_TEXT) == 1
    assert msg["text"].count("Unsubscribe: http") == 1

    # Sequence step: same shared delivery path.
    r = client.post(f"/api/v1/businesses/{A}/email/sequences", json={
        "name": "TF sequence", "sending_account_ids": [_state["account"]],
        "window_start_hour": 0, "window_end_hour": 24,
        "window_weekdays": [0, 1, 2, 3, 4, 5, 6],
        "steps": [{"delay_days": 0, "subject": "Sequence TF",
                   "body_html": "<p>Seq hi {{first_name}}</p>",
                   "body_text": "Seq hi {{first_name}}"}]}, headers=H)
    assert r.status_code == 201, r.text
    seq = r.json()
    client.post(f"/api/v1/businesses/{A}/email/sequences/{seq['id']}/status",
                json={"status": "active"}, headers=H)
    r = client.post(f"/api/v1/businesses/{A}/email/sequences/{seq['id']}/enroll",
                    json={"contact_business_ids": [_state["contact"]]}, headers=H)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    process_due_jobs(db, limit=100, sender=fake_sender)
    db.close()
    msgs = [m for m in SENT if m["subject"] == "Sequence TF"]
    assert msgs, SENT
    assert msgs[-1]["html"].count('data-crm-footer="1"') == 1
    assert msgs[-1]["html"].index(FOOTER_TEXT) < msgs[-1]["html"].index("/unsubscribe/")


def test_template_sanitization_and_text_fallback():
    setup()
    sales1 = login("sales1-tf@test.hu")
    A = _state["A"]
    r = sales1.post(f"/api/v1/businesses/{A}/email/templates", json={
        "name": "Dirty", "subject": "x",
        "body_html": "<p onclick='evil()'>Clean</p><script>alert(1)</script>"
                     "<a href='javascript:alert(1)'>bad</a>",
        "visibility": "private", "purpose": "general"}, headers=H)
    assert r.status_code == 201, r.text
    assert "script" not in r.json()["body_html"]
    assert "onclick" not in r.json()["body_html"]
    assert "javascript:" not in r.json()["body_html"]
    assert "Clean" in r.json()["body_text"]


def test_migration_0015_up_down_up(tmp_path):
    import os
    import sqlite3
    import subprocess
    import sys
    backend = os.path.join(os.path.dirname(__file__), "..")
    db_path = str(tmp_path / "mig0015.db")
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_path}",
           "SECRET_KEY": "test-secret-key-at-least-32-characters-long"}

    def alembic(*args):
        r = subprocess.run([sys.executable, "-m", "alembic", *args],
                           cwd=backend, env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr

    alembic("upgrade", "0014")
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO businesses (id, name, slug) VALUES ('b1', 'B', 'b')")
    conn.execute(
        "INSERT INTO email_templates (id, business_id, name, subject, body_html,"
        " body_text, category, created_at, updated_at) VALUES ('t1', 'b1', 'Old',"
        " 'Hi {{first_name}}', '<p>{{company}}</p>', '', 'cold_outreach',"
        " '2027-01-01', '2027-01-01')")
    conn.commit(); conn.close()

    alembic("upgrade", "head")
    conn = sqlite3.connect(db_path)
    row = conn.execute("SELECT visibility, purpose, variables FROM email_templates"
                       " WHERE id='t1'").fetchone()
    assert row[0] == "shared" and row[1] == "campaign"
    assert "first_name" in row[2] and "company" in row[2]
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"business_email_footers", "user_business_signatures"} <= tables
    conn.close()

    alembic("downgrade", "0014")
    conn = sqlite3.connect(db_path)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "business_email_footers" not in tables
    assert "user_business_signatures" not in tables
    cols = {r[1] for r in conn.execute("PRAGMA table_info(email_templates)")}
    assert "visibility" not in cols and "purpose" not in cols
    assert conn.execute("SELECT name FROM email_templates WHERE id='t1'").fetchone()
    conn.close()

    alembic("upgrade", "head")
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT visibility FROM email_templates"
                        " WHERE id='t1'").fetchone()[0] == "shared"
    conn.close()
