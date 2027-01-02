"""Email connections: Connection -> Identity -> Assignments, shadows,
system identity, SES SMTP/API, DNS check, SES webhook, isolation."""
import base64, json

# NOTE: app imports deferred to setup() — this module is collected before
# test_foundation, and importing app.db here would bind the engine before
# foundation sets DATABASE_URL for the suite (same pattern as finance).
H = {"X-Requested-With": "XMLHttpRequest"}
client = None
_state = {}
SENT = []
ecs = email_service = None
Base = SessionLocal = engine = app = None
AuditLog = Conversation = EmailIdentity = Mailbox = Membership = None
SendingAccount = Suppression = User = None
decrypt_secret = process_due_jobs = validate_email_host = hash_password = None
get_settings = None


def fake_sender(account, msg):
    SENT.append({"from": msg["From"], "to": msg["To"], "subject": msg["Subject"],
                 "account_id": getattr(account, "id", None),
                 "text": msg.get_body(("plain",)).get_content()
                 if msg.get_body(("plain",)) else ""})
    return msg["Message-ID"]


def setup():
    if _state:
        return _state
    global client, ecs, email_service, Base, SessionLocal, engine, app
    global AuditLog, Conversation, EmailIdentity, Mailbox, Membership
    global SendingAccount, Suppression, User
    global decrypt_secret, process_due_jobs, validate_email_host, hash_password
    global get_settings
    from fastapi.testclient import TestClient
    from app.config import get_settings as _get_settings
    from app.db import Base as _Base, SessionLocal as _SL, engine as _engine
    import app.email_connections_service as _ecs
    import app.email_service as _es
    from app.email_service import (decrypt_secret as _dec, process_due_jobs as _pdj,
                                   validate_email_host as _vhost)
    from app.main import app as _app
    from app.models import (AuditLog as _AL, Conversation as _Conv,
                            EmailIdentity as _EI, Mailbox as _MB,
                            Membership as _Mem, SendingAccount as _SA,
                            Suppression as _Sup, User as _User)
    from app.security import hash_password as _hp
    ecs, email_service = _ecs, _es
    Base, SessionLocal, engine, app = _Base, _SL, _engine, _app
    AuditLog, Conversation, EmailIdentity = _AL, _Conv, _EI
    Mailbox, Membership, SendingAccount = _MB, _Mem, _SA
    Suppression, User = _Sup, _User
    decrypt_secret, process_due_jobs = _dec, _pdj
    validate_email_host, hash_password = _vhost, _hp
    get_settings = _get_settings
    Base.metadata.create_all(engine)
    client = TestClient(app)
    get_settings().email_webhook_secret = "test-webhook-secret"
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

    _state["A"] = biz("EC Alpha")
    _state["B"] = biz("EC Beta")

    db = SessionLocal()
    users = {}
    for key, email, role, business in [
            ("sales", "sales-ec@test.hu", "sales", _state["A"]),
            ("sales2", "sales2-ec@test.hu", "sales", _state["A"]),
            ("admin_b", "adminb-ec@test.hu", "admin", _state["B"]),
            ("viewer", "viewer-ec@test.hu", "viewer", _state["A"])]:
        user = db.query(User).filter_by(email=email).first()
        if not user:
            user = User(name=key, email=email, password_hash=hash_password("Password123!"))
            db.add(user); db.flush()
        if not db.query(Membership).filter_by(user_id=user.id, business_id=business).first():
            db.add(Membership(user_id=user.id, business_id=business, role=role))
        users[key] = user.id
    db.commit(); db.close()
    _state["users"] = users
    return _state


def login(email):
    from fastapi.testclient import TestClient
    c = TestClient(app)
    r = c.post("/api/v1/auth/login", json={"email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    return c


def make_connection(c=None, **overrides):
    body = {"name": "Main SMTP", "provider": "smtp", "host": "smtp.example.com",
            "port": 587, "username": "smtp-user", "password": "conn-secret-pw",
            "use_tls": True, "imap_host": "imap.example.com", "imap_port": 993,
            "imap_username": "imap-user", "imap_password": "imap-secret-pw"}
    body.update(overrides)
    r = (c or client).post("/api/v1/email-connections", json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def make_identity(connection_id, email="hello@alpha.example", **overrides):
    body = {"connection_id": connection_id, "name": "Alpha Hello",
            "from_name": "Alpha", "from_email": email, "signature": "Team Alpha",
            "daily_limit": 100}
    body.update(overrides)
    r = client.post("/api/v1/email-connections/identities", json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def assign(identity_id, rows):
    r = client.put(f"/api/v1/email-connections/identities/{identity_id}/assignments",
                   json={"assignments": rows}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_admin_only_and_get_contract():
    setup()
    viewer = login("viewer-ec@test.hu")
    assert viewer.get("/api/v1/email-connections").status_code == 403
    sales = login("sales-ec@test.hu")
    assert sales.get("/api/v1/email-connections").status_code == 403
    data = client.get("/api/v1/email-connections").json()
    for key in ("connections", "identities", "assignments", "businesses",
                "users", "system_identity_id"):
        assert key in data
    assert {b["id"] for b in data["businesses"]} >= {_state["A"], _state["B"]}
    assert any(u["email"] == "sales-ec@test.hu" for u in data["users"])


def test_connection_secrets_write_only_and_patch_keeps():
    setup()
    conn = make_connection()
    assert conn["has_password"] and conn["has_imap_password"]
    assert "conn-secret" not in str(conn) and "password" not in conn
    assert "conn-secret" not in str(client.get("/api/v1/email-connections").json())
    r = client.patch(f"/api/v1/email-connections/{conn['id']}",
                     json={"name": "Main SMTP 2", "password": ""}, headers=H)
    assert r.status_code == 200 and r.json()["has_password"], r.text
    db = SessionLocal()
    from app.models import EmailConnection
    row = db.get(EmailConnection, conn["id"])
    assert decrypt_secret(row.password_encrypted) == "conn-secret-pw"
    db.close()
    _state["conn"] = conn


def test_host_validation_blocks_ssrf():
    setup()
    for bad in ("https://smtp.example.com", "smtp example.com", "10.0.0.5",
                "169.254.169.254", "metadata.google.internal", "user@smtp.example.com",
                "smtp.example.com:587", "192.168.1.10"):
        r = client.post("/api/v1/email-connections", json={
            "name": "Bad", "provider": "smtp", "host": bad, "port": 587}, headers=H)
        assert r.status_code == 422, (bad, r.text)
    assert validate_email_host("localhost") == "localhost"  # non-prod dev
    assert validate_email_host("mailpit") == "mailpit"


def test_ses_smtp_host_autofill():
    setup()
    conn = make_connection(name="SES SMTP", provider="ses_smtp", host=None,
                           region="eu-west-1", username="ses-user",
                           password="ses-smtp-pw", imap_host=None)
    assert conn["host"] == "email-smtp.eu-west-1.amazonaws.com"
    assert conn["port"] == 587 and conn["use_tls"] is True
    r = client.post("/api/v1/email-connections", json={
        "name": "SES no region", "provider": "ses_smtp"}, headers=H)
    assert r.status_code == 422


def test_identity_assignments_shadows_and_available():
    setup()
    conn = _state["conn"]
    ident = make_identity(conn["id"])
    _state["ident"] = ident
    result = assign(ident["id"], [
        {"business_id": _state["A"], "user_id": None, "can_campaign": True,
         "can_transactional": True, "is_default_campaign": True,
         "is_default_transactional": True},
        {"business_id": _state["A"], "user_id": _state["users"]["sales"],
         "can_inbox": True, "is_default_inbox": True},
        {"business_id": _state["B"], "user_id": None, "can_campaign": True}])
    assert len(result["assignments"]) == 3
    db = SessionLocal()
    shadows = db.query(SendingAccount).filter_by(email_identity_id=ident["id"]).all()
    assert {s.business_id for s in shadows} == {_state["A"], _state["B"]}
    shadow_a = next(s for s in shadows if s.business_id == _state["A"])
    assert shadow_a.host == "smtp.example.com" and shadow_a.signature == "Team Alpha"
    assert decrypt_secret(shadow_a.password_encrypted) == "conn-secret-pw"
    boxes = db.query(Mailbox).filter_by(email_identity_id=ident["id"]).all()
    assert len(boxes) == 1 and boxes[0].assignment_user_id is None  # shared omni mailbox
    assert boxes[0].imap_host == "imap.example.com"
    assert decrypt_secret(boxes[0].password_encrypted) == "imap-secret-pw"
    _state["shadow_a"] = shadow_a.id
    _state["box"] = boxes[0].id
    db.close()
    # available: campaign for sales (business-wide), inbox only assigned user
    sales = login("sales-ec@test.hu")
    items = sales.get("/api/v1/email-identities/available",
                      params={"business_id": _state["A"], "purpose": "campaign"}).json()["items"]
    mine = [i for i in items if i["identity_id"] == ident["id"]]
    assert mine and mine[0]["is_default"] and mine[0]["sending_account_id"]
    inbox_items = sales.get("/api/v1/email-identities/available",
                            params={"business_id": _state["A"], "purpose": "inbox"}).json()["items"]
    assert any(i["mailbox_id"] == _state["box"] for i in inbox_items)
    sales2 = login("sales2-ec@test.hu")
    inbox2 = sales2.get("/api/v1/email-identities/available",
                        params={"business_id": _state["A"], "purpose": "inbox"}).json()["items"]
    assert not any(i["identity_id"] == ident["id"] for i in inbox2)


def test_assignment_validation():
    setup()
    ident = _state["ident"]
    base = f"/api/v1/email-connections/identities/{ident['id']}/assignments"
    # inbox without user
    r = client.put(base, json={"assignments": [
        {"business_id": _state["A"], "user_id": None, "can_inbox": True}]}, headers=H)
    assert r.status_code == 422
    # user not member of business B
    r = client.put(base, json={"assignments": [
        {"business_id": _state["B"], "user_id": _state["users"]["sales"],
         "can_inbox": True}]}, headers=H)
    assert r.status_code == 422
    # duplicate defaults
    r = client.put(base, json={"assignments": [
        {"business_id": _state["A"], "user_id": None, "can_campaign": True,
         "is_default_campaign": True},
        {"business_id": _state["A"], "user_id": _state["users"]["sales"],
         "can_campaign": True, "is_default_campaign": True}]}, headers=H)
    assert r.status_code == 422


def test_credential_update_propagates_to_shadows():
    setup()
    conn = _state["conn"]
    r = client.patch(f"/api/v1/email-connections/{conn['id']}",
                     json={"password": "rotated-pw", "host": "smtp2.example.com"},
                     headers=H)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    shadow = db.get(SendingAccount, _state["shadow_a"])
    assert shadow.host == "smtp2.example.com"
    assert decrypt_secret(shadow.password_encrypted) == "rotated-pw"
    db.close()


def test_unassign_deactivates_shadow():
    setup()
    conn = make_connection(name="Temp", host="smtp.example.com", imap_host=None)
    ident = make_identity(conn["id"], email="temp@alpha.example", name="Temp")
    assign(ident["id"], [{"business_id": _state["A"], "user_id": None,
                          "can_campaign": True}])
    db = SessionLocal()
    shadow = db.query(SendingAccount).filter_by(email_identity_id=ident["id"]).first()
    assert shadow.is_active
    shadow_id = shadow.id
    db.close()
    assign(ident["id"], [])
    db = SessionLocal()
    assert db.get(SendingAccount, shadow_id).is_active is False
    db.close()


def test_test_connection_and_test_send(monkeypatch):
    setup()
    monkeypatch.setattr(ecs, "test_smtp_connection", lambda acc: None)
    monkeypatch.setattr(ecs, "_test_imap_connection", lambda conn: None)
    monkeypatch.setattr(ecs, "send_smtp", fake_sender)
    conn, ident = _state["conn"], _state["ident"]
    r = client.post(f"/api/v1/email-connections/{conn['id']}/test-connection",
                    json={"identity_id": ident["id"]}, headers=H)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["health_status"] == "ok"
    r = client.post(f"/api/v1/email-connections/{conn['id']}/test-send",
                    json={"identity_id": ident["id"], "to_email": "me@test.hu"},
                    headers=H)
    assert r.status_code == 200 and r.json()["ok"] is True
    assert SENT[-1]["to"] == "me@test.hu" and "Team Alpha" in SENT[-1]["text"]


def test_system_identity_blocks_campaigns_and_sends_reset(monkeypatch):
    setup()
    conn = make_connection(name="System", host="smtp.example.com", imap_host=None)
    ident = make_identity(conn["id"], email="no-reply@alpha.example",
                          name="System", is_system=True)
    _state["system_ident"] = ident
    data = client.get("/api/v1/email-connections").json()
    assert data["system_identity_id"] == ident["id"]
    # campaign assignment rejected
    r = client.put(f"/api/v1/email-connections/identities/{ident['id']}/assignments",
                   json={"assignments": [{"business_id": _state["A"], "user_id": None,
                                          "can_campaign": True}]}, headers=H)
    assert r.status_code == 422
    # campaign creation with a system shadow (forced) is rejected
    db = SessionLocal()
    shadow = SendingAccount(business_id=_state["A"], name="sys-shadow",
                            host="smtp.example.com", from_email="no-reply@alpha.example",
                            email_identity_id=ident["id"], email_connection_id=conn["id"],
                            source="email_connection")
    db.add(shadow); db.commit()
    shadow_id = shadow.id
    db.close()
    r = client.post(f"/api/v1/businesses/{_state['A']}/email/campaigns", json={
        "name": "Bad campaign", "sending_account_id": shadow_id,
        "subject": "Hi", "body_text": "Hi"}, headers=H)
    assert r.status_code == 422, r.text
    # password reset goes through system identity (fake transport)
    monkeypatch.setattr(ecs, "send_smtp", fake_sender)
    before = len(SENT)
    r = client.post("/api/v1/auth/password-reset/request",
                    json={"email": "owner@test.hu"})
    assert r.status_code == 200
    assert len(SENT) == before + 1
    assert "no-reply@alpha.example" in SENT[-1]["from"]
    # invite too
    r = client.post(f"/api/v1/businesses/{_state['A']}/invites",
                    json={"email": "newbie-ec@test.hu", "role": "viewer"}, headers=H)
    assert r.status_code == 201, r.text
    assert SENT[-1]["to"] == "newbie-ec@test.hu"
    # clean up: unset system so later suites use env fallback
    r = client.patch(f"/api/v1/email-connections/identities/{ident['id']}",
                     json={"is_system": False}, headers=H)
    assert r.status_code == 200


def test_campaign_default_routing_and_signature():
    setup()
    # contact + campaign without account -> default campaign identity shadow
    r = client.post(f"/api/v1/businesses/{_state['A']}/contacts", json={
        "first_name": "Camp", "last_name": "Test", "email": "camp-ec@mosque.example",
        "lifecycle_stage": "lead", "email_status": "subscribed"}, headers=H)
    assert r.status_code == 201, r.text
    r = client.post(f"/api/v1/businesses/{_state['A']}/email/campaigns", json={
        "name": "Default routed", "subject": "Salam", "body_text": "Hello",
        "body_html": "<p>Hello</p>"}, headers=H)
    assert r.status_code == 201, r.text
    campaign = r.json()
    assert campaign["sending_account_id"] == _state["shadow_a"]
    assert campaign["email_identity_id"] == _state["ident"]["id"]
    r = client.post(
        f"/api/v1/businesses/{_state['A']}/email/campaigns/{campaign['id']}/send",
        json={}, headers=H)
    assert r.status_code == 200, r.text
    db = SessionLocal()
    results = process_due_jobs(db, limit=100, sender=fake_sender)
    db.close()
    assert any(x.get("sent") for x in results)
    assert "Team Alpha" in SENT[-1]["text"]


def test_campaign_user_specific_assignment_enforced():
    setup()
    conn = make_connection(name="Sales only", host="smtp.example.com", imap_host=None)
    ident = make_identity(conn["id"], email="salesonly@alpha.example", name="SalesOnly")
    assign(ident["id"], [{"business_id": _state["A"],
                          "user_id": _state["users"]["sales"], "can_campaign": True}])
    db = SessionLocal()
    shadow = db.query(SendingAccount).filter_by(email_identity_id=ident["id"]).first()
    shadow_id = shadow.id
    db.close()
    # owner is not the eligible user -> blocked
    r = client.post(f"/api/v1/businesses/{_state['A']}/email/campaigns", json={
        "name": "Owner tries", "sending_account_id": shadow_id,
        "subject": "Hi", "body_text": "Hi"}, headers=H)
    assert r.status_code == 422
    sales = login("sales-ec@test.hu")
    r = sales.post(f"/api/v1/businesses/{_state['A']}/email/campaigns", json={
        "name": "Sales ok", "sending_account_id": shadow_id,
        "subject": "Hi", "body_text": "Hi"}, headers=H)
    assert r.status_code == 201, r.text


def test_inbox_isolation_dedicated_mailbox(monkeypatch):
    setup()
    import app.routers.inbox as inbox_router
    monkeypatch.setattr(inbox_router, "send_smtp", fake_sender)
    db = SessionLocal()
    conv = Conversation(business_id=_state["A"], mailbox_id=_state["box"],
                        subject="Private thread", normalized_subject="private thread",
                        participant_email="lead@mosque.example")
    db.add(conv); db.commit()
    conv_id = conv.id
    db.close()
    sales = login("sales-ec@test.hu")
    sales2 = login("sales2-ec@test.hu")
    # assigned user sees mailbox + conversation; other sales does not
    boxes = sales.get(f"/api/v1/businesses/{_state['A']}/inbox/mailboxes").json()
    assert any(b["id"] == _state["box"] for b in boxes)
    boxes2 = sales2.get(f"/api/v1/businesses/{_state['A']}/inbox/mailboxes").json()
    assert not any(b["id"] == _state["box"] for b in boxes2)
    assert sales.get(
        f"/api/v1/businesses/{_state['A']}/inbox/conversations/{conv_id}").status_code == 200
    assert sales2.get(
        f"/api/v1/businesses/{_state['A']}/inbox/conversations/{conv_id}").status_code == 404
    listed = sales2.get(f"/api/v1/businesses/{_state['A']}/inbox/conversations").json()
    assert not any(c["id"] == conv_id for c in listed["conversations"])
    # compose from dedicated identity blocked for other user, ok for assignee
    r = sales2.post(f"/api/v1/businesses/{_state['A']}/inbox/compose", json={
        "to_email": "lead@mosque.example", "subject": "Hi", "body_text": "Hi",
        "sending_account_id": _state["shadow_a"]}, headers=H)
    assert r.status_code == 422, r.text
    r = sales.post(f"/api/v1/businesses/{_state['A']}/inbox/compose", json={
        "to_email": "lead@mosque.example", "subject": "Hi", "body_text": "Hi",
        "sending_account_id": _state["shadow_a"]}, headers=H)
    assert r.status_code == 201, r.text
    # admin exception
    assert client.get(
        f"/api/v1/businesses/{_state['A']}/inbox/conversations/{conv_id}").status_code == 200


def test_ses_api_signed_send_and_test(monkeypatch):
    setup()
    calls = []

    def fake_transport(method, url, headers, body):
        calls.append({"method": method, "url": url, "headers": headers,
                      "body": json.loads(body) if body else None})
        if method == "GET":
            return 200, {"SendingEnabled": True}
        return 200, {"MessageId": "ses-msg-1"}

    monkeypatch.setattr(email_service, "SES_TRANSPORT", fake_transport)
    conn = make_connection(name="SES API", provider="ses_api", host=None,
                           region="eu-central-1", username=None, password=None,
                           access_key_id="AKIAEXAMPLE", secret_access_key="ses-secret",
                           configuration_set="crm-set", imap_host=None)
    assert conn["host"] == "email.eu-central-1.amazonaws.com"
    assert conn["has_access_key"] and conn["has_secret_key"]
    assert "ses-secret" not in str(conn) and "AKIAEXAMPLE" not in str(conn)
    ident = make_identity(conn["id"], email="ses@alpha.example", name="SES")
    assign(ident["id"], [{"business_id": _state["A"], "user_id": None,
                          "can_campaign": True, "can_transactional": True}])
    r = client.post(f"/api/v1/email-connections/{conn['id']}/test-connection",
                    json={"identity_id": ident["id"]}, headers=H)
    assert r.json()["ok"] is True, r.text
    assert calls[-1]["method"] == "GET"
    assert calls[-1]["headers"]["Authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE/")
    r = client.post(f"/api/v1/email-connections/{conn['id']}/test-send",
                    json={"identity_id": ident["id"], "to_email": "me@test.hu"},
                    headers=H)
    assert r.json()["ok"] is True, r.text
    payload = calls[-1]["body"]
    assert payload["ConfigurationSetName"] == "crm-set"
    raw = base64.b64decode(payload["Content"]["Raw"]["Data"]).decode()
    assert "ses@alpha.example" in raw


def test_dns_check(monkeypatch):
    setup()
    records = {
        "alpha.example": ["v=spf1 include:_spf.google.com -all"],
        "default._domainkey.alpha.example": ["v=DKIM1; k=rsa; p=MIGfMA0"],
        "_dmarc.alpha.example": ["v=DMARC1; p=quarantine; rua=mailto:dmarc@alpha.example"],
    }
    monkeypatch.setattr(ecs, "DNS_RESOLVER",
                        lambda name, rdtype: records.get(name, []) if rdtype == "TXT" else [])
    ident = _state["ident"]
    r = client.post(f"/api/v1/email-connections/identities/{ident['id']}/dns-check",
                    json={}, headers=H)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["domain"] == "alpha.example"
    assert data["spf"]["status"] == "ok"
    assert data["dkim"]["status"] == "ok" and data["dkim"]["selector"] == "default"
    assert data["dmarc"]["status"] == "ok" and data["checked_at"]


def test_ses_webhook_bounce_complaint_suppression():
    setup()
    ident = _state["ident"]  # assigned to A and B
    bounce = {"Type": "Notification", "MessageId": "m1", "TopicArn": "arn:aws:sns:x",
              "Message": json.dumps({
                  "notificationType": "Bounce",
                  "bounce": {"bounceType": "Permanent",
                             "bouncedRecipients": [{"emailAddress": "gone@mosque.example"}]},
                  "mail": {"source": "hello@alpha.example", "messageId": "ses-1",
                           "tags": {"identity_id": [ident["id"]]}}})}
    # unsigned + no secret -> rejected
    r = client.post("/api/v1/public/email/ses-webhook", json=bounce)
    assert r.status_code == 401
    r = client.post("/api/v1/public/email/ses-webhook", json=bounce,
                    headers={"X-Webhook-Secret": "test-webhook-secret"})
    assert r.status_code == 200, r.text
    assert r.json()["suppressed"] == 2  # both assigned businesses
    db = SessionLocal()
    rows = db.query(Suppression).filter_by(email="gone@mosque.example").all()
    assert {row.business_id for row in rows} == {_state["A"], _state["B"]}
    assert all(row.reason == "bounce" for row in rows)
    db.close()
    complaint = {"Type": "Notification", "MessageId": "m2", "TopicArn": "arn:aws:sns:x",
                 "Message": json.dumps({
                     "notificationType": "Complaint",
                     "complaint": {"complainedRecipients": [
                         {"emailAddress": "angry@mosque.example"}]},
                     "mail": {"source": "hello@alpha.example",
                              "tags": {"business_id": [_state["A"]]}}})}
    r = client.post("/api/v1/public/email/ses-webhook", json=complaint,
                    headers={"X-Webhook-Secret": "test-webhook-secret"})
    assert r.json()["suppressed"] == 1


def test_sns_signature_validation(monkeypatch):
    setup()
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    from cryptography.x509.oid import NameOID
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sns test")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.now(timezone.utc) - timedelta(days=1))
            .not_valid_after(datetime.now(timezone.utc) + timedelta(days=1))
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    monkeypatch.setattr(ecs, "SNS_CERT_FETCHER", lambda url: pem)
    body = {"Type": "Notification", "MessageId": "m3", "TopicArn": "arn:aws:sns:x",
            "Timestamp": "2027-01-01T00:00:00.000Z",
            "Message": json.dumps({"notificationType": "Delivery",
                                   "delivery": {"recipients": []},
                                   "mail": {"source": "hello@alpha.example"}}),
            "SigningCertURL": "https://sns.eu-west-1.amazonaws.com/cert.pem",
            "SignatureVersion": "2"}
    canonical = ecs._sns_canonical(body)
    body["Signature"] = base64.b64encode(
        key.sign(canonical, padding.PKCS1v15(), hashes.SHA256())).decode()
    r = client.post("/api/v1/public/email/ses-webhook", json=body)
    assert r.status_code == 200, r.text
    body["Message"] = json.dumps({"notificationType": "Bounce", "bounce": {},
                                  "mail": {}})
    r = client.post("/api/v1/public/email/ses-webhook", json=body)
    assert r.status_code == 401  # tampered


def test_admin_scope_isolation():
    setup()
    admin_b = login("adminb-ec@test.hu")  # admin of B only
    data = admin_b.get("/api/v1/email-connections").json()
    assert [b["id"] for b in data["businesses"]] == [_state["B"]]
    assert all(a["business_id"] == _state["B"] for a in data["assignments"])
    assert not any(u["email"] == "sales-ec@test.hu" for u in data["users"])
    # identity assigned to A+B is visible but locked for B-only admin
    ident = _state["ident"]
    assert any(i["id"] == ident["id"] for i in data["identities"])
    r = admin_b.patch(f"/api/v1/email-connections/identities/{ident['id']}",
                      json={"name": "Hijack"}, headers=H)
    assert r.status_code == 403
    r = admin_b.patch(f"/api/v1/email-connections/{_state['conn']['id']}",
                      json={"password": "hijack"}, headers=H)
    assert r.status_code == 403
    # cannot assign business A
    own = make_connection(admin_b, name="B conn", host="smtp.example.com",
                          imap_host=None)
    r = admin_b.post("/api/v1/email-connections/identities", json={
        "connection_id": own["id"], "name": "B ident",
        "from_email": "b@beta.example"}, headers=H)
    assert r.status_code == 201, r.text
    b_ident = r.json()
    r = admin_b.put(f"/api/v1/email-connections/identities/{b_ident['id']}/assignments",
                    json={"assignments": [{"business_id": _state["A"], "user_id": None,
                                           "can_campaign": True}]}, headers=H)
    assert r.status_code == 403
    r = admin_b.put(f"/api/v1/email-connections/identities/{b_ident['id']}/assignments",
                    json={"assignments": [{"business_id": _state["B"], "user_id": None,
                                           "can_campaign": True}]}, headers=H)
    assert r.status_code == 200


def test_legacy_account_and_mailbox_auto_link():
    setup()
    r = client.post(f"/api/v1/businesses/{_state['A']}/email/accounts", json={
        "name": "Legacy", "host": "mailpit", "port": 1025, "username": "u",
        "password": "legacy-pw", "from_name": "Legacy",
        "from_email": "legacy@alpha.example", "daily_limit": 10}, headers=H)
    assert r.status_code == 201, r.text
    account = r.json()
    assert account["email_identity_id"] and account["email_connection_id"]
    r = client.post(f"/api/v1/businesses/{_state['A']}/inbox/mailboxes", json={
        "name": "Legacy box", "email_address": "legacy@alpha.example",
        "imap_host": "imap.example.com", "imap_username": "u",
        "password": "legacy-imap", "sending_account_id": account["id"]}, headers=H)
    assert r.status_code == 201, r.text
    mailbox = r.json()
    assert mailbox["email_identity_id"] == account["email_identity_id"]
    # legacy inbox assignment: sales members keep access
    sales = login("sales-ec@test.hu")
    boxes = sales.get(f"/api/v1/businesses/{_state['A']}/inbox/mailboxes").json()
    assert any(b["id"] == mailbox["id"] for b in boxes)
    # backfill idempotent
    db = SessionLocal()
    assert ecs.backfill_legacy_email(db) == {"accounts": 0, "mailboxes": 0}
    db.close()


def test_audit_without_secrets():
    setup()
    db = SessionLocal()
    rows = db.query(AuditLog).filter(
        AuditLog.action.like("email.connection%")).all()
    assert rows
    assert "conn-secret" not in str([r.details for r in rows])
    assert "rotated-pw" not in str([r.details for r in rows])
    actions = {r.action for r in db.query(AuditLog).all()}
    assert "email.identity_assignments_updated" in actions
    assert "email.system_identity_set" in actions
    db.close()


def test_delete_connection_deactivates_shadows():
    setup()
    conn = make_connection(name="Delete me", host="smtp.example.com", imap_host=None)
    ident = make_identity(conn["id"], email="del@alpha.example", name="Del")
    assign(ident["id"], [{"business_id": _state["A"], "user_id": None,
                          "can_campaign": True}])
    db = SessionLocal()
    shadow_id = db.query(SendingAccount).filter_by(
        email_identity_id=ident["id"]).first().id
    db.close()
    r = client.delete(f"/api/v1/email-connections/{conn['id']}", headers=H)
    assert r.status_code == 200
    db = SessionLocal()
    assert db.get(SendingAccount, shadow_id).is_active is False
    assert db.get(EmailIdentity, ident["id"]).is_active is False
    db.close()
    data = client.get("/api/v1/email-connections").json()
    assert not any(c["id"] == conn["id"] for c in data["connections"])
