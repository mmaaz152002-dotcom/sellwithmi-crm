"""Smart Links: CRUD/permissions/isolation, signed click actions, dedupe,
bot + invalid-token handling, stats, send-time substitution."""
import json, os, tempfile, uuid
os.environ.setdefault("DATABASE_URL",
                      "sqlite:///" + tempfile.mktemp(suffix="-smartlinks.db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app import smart_link_service
from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import (Automation, ContactBusiness, ContactListMember,
                        ContactTag, CustomFieldValue, Deal, EmailCampaign,
                        EmailJob, EmailSend, EmailSequence, Membership,
                        Notification, SendingAccount, SequenceEnrollment,
                        SequenceStep, SmartLink, SmartLinkClick, Tag, Task,
                        TimelineEvent, User)
from app.security import hash_password

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
HUMAN_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}
client = TestClient(app)
_state = {}
WEBHOOKS = []


def fake_webhook(url, payload, headers):
    WEBHOOKS.append({"url": url, "payload": payload, "headers": headers})
    return {"status": 200}


smart_link_service.WEBHOOK_SENDER = fake_webhook


def setup():
    if _state:
        return _state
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

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("SmartLink Khutbif"), biz("SmartLink Sellwithmi")

    def contact(business, first, email):
        r = client.post(f"/api/v1/businesses/{business}/contacts", json={
            "first_name": first, "last_name": "Smart", "email": email},
            headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    _state["ahmed"] = contact(_state["KH"], "Ahmed", "ahmed@smartlink.example")
    _state["yusuf"] = contact(_state["KH"], "Yusuf", "yusuf@smartlink.example")
    _state["other"] = contact(_state["SW"], "Other", "other@smartlink.example")

    r = client.post(f"/api/v1/businesses/{_state['KH']}/pipelines", json={
        "name": "Smart Pipeline", "is_default": True, "stages": [
            {"name": "New Lead", "probability": 10},
            {"name": "Contacted", "probability": 20},
            {"name": "Trial", "probability": 80},
            {"name": "Won", "probability": 100, "is_won": True},
            {"name": "Lost", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    _state["pipeline"] = r.json()
    _state["stages"] = {s["name"]: s for s in r.json()["stages"]}

    r = client.post(f"/api/v1/businesses/{_state['KH']}/lists",
                    json={"name": "Demo List"}, headers=H)
    assert r.status_code in (200, 201), r.text
    _state["list"] = r.json()
    r = client.post(f"/api/v1/businesses/{_state['KH']}/custom-fields", json={
        "key": "interest", "label": "Interest", "field_type": "text"},
        headers=H)
    assert r.status_code == 201, r.text
    _state["field"] = r.json()

    db = SessionLocal()
    owner = db.query(User).filter_by(email="owner@test.hu").first()
    _state["owner_id"] = owner.id
    for key in ("ahmed", "yusuf"):
        cb = db.get(ContactBusiness, _state[key]["id"])
        cb.owner_user_id = owner.id
    automation = Automation(
        business_id=_state["KH"], name="Smart Welcome", status="active",
        trigger_type="manual", trigger_config="{}", conditions="{}",
        steps=json.dumps([{"type": "add_tag",
                           "config": {"tag_name": "AutoTagged"}}]),
        created_by_user_id=owner.id)
    seq = EmailSequence(business_id=_state["KH"], name="Smart Sequence",
                        status="active", created_by_user_id=owner.id)
    db.add_all([automation, seq])
    db.flush()
    db.add(SequenceStep(business_id=_state["KH"], sequence_id=seq.id,
                        sort_order=0, subject="Hi", body_html="<p>Hi</p>",
                        body_text="Hi"))
    _state["automation_id"], _state["sequence_id"] = automation.id, seq.id
    db.commit()
    db.close()
    return _state


def kh():
    return setup()["KH"]


def sw():
    return setup()["SW"]


def create_link(business, slug, actions, destination="https://khutbif.example/demo",
                name=None):
    r = client.post(f"/api/v1/businesses/{business}/smart-links", json={
        "name": name or slug, "slug": slug, "destination_url": destination,
        "actions": actions}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def mint(business, link_id, cb_id, source_type="campaign", source_id=None):
    r = client.post(
        f"/api/v1/businesses/{business}/smart-links/{link_id}/signed-url",
        json={"contact_business_id": cb_id, "source_type": source_type,
              "source_id": source_id}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()["url"]


def click(url, headers=None):
    path = url.split("localhost:8000", 1)[-1] if "localhost:8000" in url else url
    return client.get(path, headers=headers or HUMAN_UA,
                      follow_redirects=False)


def main_link():
    if "main" not in _state:
        s = setup()
        _state["main"] = create_link(kh(), "book-demo", [
            {"type": "add_tag", "config": {"tag_name": "Interested"}},
            {"type": "add_list", "config": {"list_id": s["list"]["id"]}},
            {"type": "set_lifecycle", "config": {"lifecycle_stage": "mql"}},
            {"type": "set_custom_field",
             "config": {"key": "interest", "value": "demo"}},
            {"type": "create_deal", "config": {
                "pipeline_id": s["pipeline"]["id"],
                "stage_id": s["stages"]["Contacted"]["id"],
                "title": "Demo deal"}},
            {"type": "create_task", "config": {"title": "Call about demo",
                                               "due_in_days": 2}},
            {"type": "notify_owner", "config": {}},
            {"type": "webhook",
             "config": {"url": "https://hooks.example.com/smart", "secret": "hook-secret"}},
        ], name="Book a demo")
    return _state["main"]


def test_crud_validation_and_slug_rules():
    setup()
    link = main_link()
    assert link["placeholder"] == "{{smart_link:book-demo}}"
    assert link["public_url"].endswith("/s/book-demo")
    assert link["stats"]["total_clicks"] == 0
    webhook_cfg = [a for a in link["actions"]
                   if a["type"] == "webhook"][0]["config"]
    assert webhook_cfg["secret"] == "***" and webhook_cfg["has_secret"]
    assert "hook-secret" not in str(link)
    listed = client.get(f"/api/v1/businesses/{kh()}/smart-links").json()
    assert listed["total"] >= 1
    assert any(i["id"] == link["id"] for i in listed["items"])

    def bad(body, status=422):
        r = client.post(f"/api/v1/businesses/{kh()}/smart-links",
                        json=body, headers=H)
        assert r.status_code == status, r.text
        return r

    base = {"name": "X", "slug": "valid-slug",
            "destination_url": "https://example.com", "actions": []}
    bad({**base, "slug": "Bad Slug!"})
    bad({**base, "slug": "ab"})
    bad({**base, "slug": "admin"})  # reserved
    bad({**base, "slug": "book-demo"}, status=409)  # taken in this business
    bad({**base, "destination_url": "javascript:alert(1)"})
    bad({**base, "destination_url": "ftp://example.com"})
    bad({**base, "destination_url": "https://user:pass@example.com"})
    bad({**base, "actions": [{"type": "explode", "config": {}}]})
    bad({**base, "actions": [{"type": "add_tag", "config": {}}]})
    bad({**base, "actions": [{"type": "set_lifecycle",
                              "config": {"lifecycle_stage": "nope"}}]})
    # reference from another business must not validate
    r = client.post(f"/api/v1/businesses/{sw()}/tags",
                    json={"name": "SW Only Tag"}, headers=H)
    assert r.status_code in (200, 201), r.text
    bad({**base, "actions": [{"type": "add_tag",
                              "config": {"tag_id": r.json()["id"]}}]})
    # patch + flat action form normalization
    r = client.patch(f"/api/v1/businesses/{kh()}/smart-links/{link['id']}",
                     json={"name": "Book a demo!",
                           "actions": link["actions"]}, headers=H)
    assert r.status_code == 200 and r.json()["name"] == "Book a demo!"
    # masked-secret round-trip preserved the real secret (proven by the
    # webhook signature in the click test below)


def test_permissions_and_isolation():
    setup()
    link = main_link()
    # other business: same link id is a 404, same slug is allowed there
    assert client.get(
        f"/api/v1/businesses/{sw()}/smart-links/{link['id']}").status_code == 404
    assert client.get(
        f"/api/v1/businesses/{sw()}/smart-links/{link['id']}/stats"
    ).status_code == 404
    other_link = create_link(sw(), "book-demo", [],
                             destination="https://sellwithmi.example/demo")
    _state["other_link"] = other_link
    # signed-url cannot mint for a contact from another business
    r = client.post(
        f"/api/v1/businesses/{kh()}/smart-links/{link['id']}/signed-url",
        json={"contact_business_id": setup()["other"]["id"]}, headers=H)
    assert r.status_code == 404
    # viewer role has no email.view/email.edit
    db = SessionLocal()
    if not db.query(User).filter_by(email="viewer@smartlink.example").first():
        viewer = User(email="viewer@smartlink.example", name="Viewer",
                      password_hash=hash_password("ViewerPass123!"))
        db.add(viewer)
        db.flush()
        db.add(Membership(user_id=viewer.id, business_id=kh(), role="viewer"))
        db.commit()
    db.close()
    vc = TestClient(app)
    r = vc.post("/api/v1/auth/login", json={
        "email": "viewer@smartlink.example", "password": "ViewerPass123!"})
    assert r.status_code == 200, r.text
    assert vc.get(f"/api/v1/businesses/{kh()}/smart-links").status_code == 403
    assert vc.post(f"/api/v1/businesses/{kh()}/smart-links", json={
        "name": "Nope", "slug": "nope-link",
        "destination_url": "https://example.com", "actions": []},
        headers=H).status_code == 403
    anon = TestClient(app)
    assert anon.get(f"/api/v1/businesses/{kh()}/smart-links").status_code == 401


def test_human_click_executes_actions_and_repeat_dedupes():
    s = setup()
    link = main_link()
    campaign_id = str(uuid.uuid4())
    url = mint(kh(), link["id"], s["ahmed"]["id"], source_id=campaign_id)
    get_settings().automation_allow_private_webhooks = True
    try:
        r = click(url + "&url=https://evil.example/phish")
        assert r.status_code == 302, r.text
        assert r.headers["location"] == "https://khutbif.example/demo"
        r2 = click(url)  # repeat: once-actions must not re-run
        assert r2.status_code == 302
    finally:
        get_settings().automation_allow_private_webhooks = False
    db = SessionLocal()
    cb = db.get(ContactBusiness, s["ahmed"]["id"])
    assert cb.lifecycle_stage == "mql"
    tag = db.query(Tag).filter_by(business_id=kh(), name="Interested").first()
    assert tag and db.query(ContactTag).filter_by(
        contact_business_id=cb.id, tag_id=tag.id).count() == 1
    assert db.query(ContactListMember).filter_by(
        contact_business_id=cb.id, list_id=s["list"]["id"]).count() == 1
    value = db.query(CustomFieldValue).filter_by(
        contact_business_id=cb.id,
        custom_field_id=s["field"]["id"]).first()
    assert json.loads(value.value) == "demo"
    deals = db.query(Deal).filter_by(
        business_id=kh(), contact_business_id=cb.id,
        source=f"smart_link:{link['id']}").all()
    assert len(deals) == 1 and deals[0].title == "Demo deal"
    assert deals[0].stage_id == s["stages"]["Contacted"]["id"]
    _state["deal_id"] = deals[0].id
    assert db.query(Task).filter_by(
        business_id=kh(), contact_business_id=cb.id,
        source=f"smart_link:{link['id']}").count() == 1
    assert db.query(Notification).filter_by(
        business_id=kh(), user_id=s["owner_id"],
        notification_type="smart_link_click").count() == 1
    assert len(WEBHOOKS) == 1
    assert WEBHOOKS[0]["payload"]["contact_email"] == "ahmed@smartlink.example"
    assert WEBHOOKS[0]["headers"]["X-CRM-Event"] == "smart_link.clicked"
    import hashlib, hmac as _hmac
    expected = "sha256=" + _hmac.new(
        b"hook-secret",
        json.dumps(WEBHOOKS[0]["payload"], sort_keys=True).encode(),
        hashlib.sha256).hexdigest()
    assert WEBHOOKS[0]["headers"]["X-CRM-Signature"] == expected
    clicks = (db.query(SmartLinkClick)
              .filter_by(smart_link_id=link["id"], token_valid=True)
              .order_by(SmartLinkClick.clicked_at).all())
    assert len(clicks) == 2
    first = json.loads(clicks[0].actions_executed)
    assert all(e["status"] == "executed" for e in first), first
    assert clicks[0].source_type == "campaign"
    assert clicks[0].source_id == campaign_id
    assert clicks[0].device == "desktop" and clicks[0].ip_hash
    second = json.loads(clicks[1].actions_executed)
    assert clicks[1].deduped is True
    by_type = {e["type"]: e["status"] for e in second}
    assert by_type["create_deal"] == "deduped"
    assert by_type["webhook"] == "deduped"
    assert by_type["add_tag"] == "executed"  # idempotent actions re-apply
    assert db.query(TimelineEvent).filter_by(
        business_id=kh(), contact_business_id=cb.id,
        event_type="smart_link").count() == 2
    db.close()


def test_bot_and_invalid_token_redirect_without_actions():
    s = setup()
    link = main_link()
    url = mint(kh(), link["id"], s["yusuf"]["id"])
    r = click(url, headers={"User-Agent": "Proofpoint URL Defense scanner"})
    assert r.status_code == 302
    assert r.headers["location"] == "https://khutbif.example/demo"
    r = click(url, headers={**HUMAN_UA, "Purpose": "prefetch"})
    assert r.status_code == 302
    path = url.split("localhost:8000", 1)[-1]
    r = client.head(path, headers=HUMAN_UA, follow_redirects=False)
    assert r.status_code == 302  # HEAD probe: redirect, no actions
    tampered = url[:-1] + ("0" if url[-1] != "0" else "1")
    r = click(tampered)
    # slug exists in two businesses: without a valid token it is ambiguous
    assert r.status_code == 404
    db = SessionLocal()
    cb = db.get(ContactBusiness, s["yusuf"]["id"])
    assert cb.lifecycle_stage == "lead"  # no actions ran for Yusuf
    tag = db.query(Tag).filter_by(business_id=kh(), name="Interested").first()
    assert db.query(ContactTag).filter_by(
        contact_business_id=cb.id, tag_id=tag.id).count() == 0
    bots = db.query(SmartLinkClick).filter_by(
        smart_link_id=link["id"], is_bot=True).all()
    assert len(bots) == 3 and all(b.actions_executed == "[]" for b in bots)
    db.close()
    # tokenless + ambiguous slug (exists in two businesses) -> 404, and
    # unknown slug -> 404
    assert click("/s/book-demo").status_code == 404
    assert click("/s/does-not-exist").status_code == 404


def test_invalid_token_unique_slug_still_redirects():
    s = setup()
    link = create_link(kh(), "pricing-page", [
        {"type": "add_tag", "config": {"tag_name": "Pricing Viewed"}}],
        destination="https://khutbif.example/pricing")
    _state["pricing"] = link
    url = mint(kh(), link["id"], s["yusuf"]["id"], source_type="manual")
    tampered = url[:-2] + "zz"
    r = click(tampered)
    assert r.status_code == 302
    assert r.headers["location"] == "https://khutbif.example/pricing"
    r = click("/s/pricing-page")  # no token at all
    assert r.status_code == 302
    # expired token behaves like an invalid one
    db = SessionLocal()
    row = db.get(SmartLink, link["id"])
    cb = db.get(ContactBusiness, s["yusuf"]["id"])
    expired = smart_link_service.signed_url(
        row, cb, source_type="manual", expires_days=-1)
    assert smart_link_service.parse_token(expired.split("t=")[1]) is None
    db.close()
    assert click(expired).status_code == 302
    db = SessionLocal()
    clicks = db.query(SmartLinkClick).filter_by(
        smart_link_id=link["id"]).all()
    assert len(clicks) == 3
    assert all(not c.token_valid and c.contact_business_id is None
               and c.actions_executed == "[]" for c in clicks)
    assert not db.query(Tag).filter_by(
        business_id=kh(), name="Pricing Viewed").first()
    db.close()
    # inactive link 404s even with a valid token
    client.patch(f"/api/v1/businesses/{kh()}/smart-links/{link['id']}",
                 json={"is_active": False}, headers=H)
    assert click(url).status_code == 404
    client.patch(f"/api/v1/businesses/{kh()}/smart-links/{link['id']}",
                 json={"is_active": True}, headers=H)


def test_move_deal_start_stop_automation_and_sequence():
    s = setup()
    engage = create_link(kh(), "engage-now", [
        {"type": "move_deal_stage",
         "config": {"stage_id": s["stages"]["Trial"]["id"]}},
        {"type": "start_sequence",
         "config": {"sequence_id": s["sequence_id"]}},
        {"type": "start_automation",
         "config": {"automation_id": s["automation_id"]}},
    ], destination="https://khutbif.example/engage")
    url = mint(kh(), engage["id"], s["ahmed"]["id"], source_type="sequence",
               source_id=s["sequence_id"])
    assert click(url).status_code == 302
    assert click(url).status_code == 302  # window dedupe
    db = SessionLocal()
    deal = db.get(Deal, _state["deal_id"])
    assert deal.stage_id == s["stages"]["Trial"]["id"]
    enrollment = db.query(SequenceEnrollment).filter_by(
        sequence_id=s["sequence_id"],
        contact_business_id=s["ahmed"]["id"]).first()
    assert enrollment and enrollment.status == "active"
    assert db.query(EmailJob).filter_by(
        business_id=kh(), job_type="sequence_step").count() >= 1
    auto_tag = db.query(Tag).filter_by(
        business_id=kh(), name="AutoTagged").first()
    assert auto_tag and db.query(ContactTag).filter_by(
        contact_business_id=s["ahmed"]["id"], tag_id=auto_tag.id).count() == 1
    clicks = (db.query(SmartLinkClick).filter_by(smart_link_id=engage["id"])
              .order_by(SmartLinkClick.clicked_at).all())
    assert json.loads(clicks[1].actions_executed)[0]["status"] == "deduped"
    db.close()

    stop = create_link(kh(), "stop-now", [
        {"type": "stop_sequence", "config": {"sequence_id": s["sequence_id"]}},
        {"type": "stop_automation",
         "config": {"automation_id": s["automation_id"]}},
        {"type": "remove_tag", "config": {"tag_name": "Interested"}},
        {"type": "remove_list", "config": {"list_id": s["list"]["id"]}},
    ], destination="https://khutbif.example/stop")
    url = mint(kh(), stop["id"], s["ahmed"]["id"], source_type="manual")
    assert click(url).status_code == 302
    db = SessionLocal()
    enrollment = db.query(SequenceEnrollment).filter_by(
        sequence_id=s["sequence_id"],
        contact_business_id=s["ahmed"]["id"]).first()
    assert enrollment.status == "stopped"
    tag = db.query(Tag).filter_by(business_id=kh(), name="Interested").first()
    assert db.query(ContactTag).filter_by(
        contact_business_id=s["ahmed"]["id"], tag_id=tag.id).count() == 0
    assert db.query(ContactListMember).filter_by(
        contact_business_id=s["ahmed"]["id"],
        list_id=s["list"]["id"]).count() == 0
    db.close()


def test_webhook_ssrf_guard_blocks_private():
    s = setup()
    link = create_link(kh(), "ssrf-check", [
        {"type": "webhook", "config": {"url": "http://127.0.0.1:9999/hook"}},
        {"type": "add_tag", "config": {"tag_name": "After Webhook"}},
    ], destination="https://khutbif.example/ssrf")
    before = len(WEBHOOKS)
    url = mint(kh(), link["id"], s["yusuf"]["id"], source_type="manual")
    r = click(url)  # guard on (allow_private reset to False earlier)
    assert r.status_code == 302
    assert len(WEBHOOKS) == before  # never delivered
    db = SessionLocal()
    click_row = db.query(SmartLinkClick).filter_by(
        smart_link_id=link["id"]).first()
    log = json.loads(click_row.actions_executed)
    assert log[0]["status"] == "error" and "SSRF" in log[0]["error"]
    assert log[1]["status"] == "executed"  # later actions still run
    db.close()


def test_stats_counts():
    setup()
    link = main_link()
    r = client.get(f"/api/v1/businesses/{kh()}/smart-links/{link['id']}/stats")
    assert r.status_code == 200, r.text
    stats = r.json()
    # ahmed x2 human, yusuf bot x3 (tampered ambiguous click 404'd, unrecorded)
    assert stats["total_clicks"] == 5, stats
    assert stats["human_clicks"] == 2
    assert stats["bot_clicks"] == 3
    assert stats["unique_clicks"] == 1
    assert stats["last_clicked_at"]
    sources = {(x["source_type"]): x for x in stats["by_source"]}
    assert sources["campaign"]["human_clicks"] == 2
    assert sources["campaign"]["unique_clicks"] == 1
    assert stats["by_device"] and stats["by_device"][0]["device"] == "desktop"
    recent = stats["recent_clicks"]
    assert recent and recent[0]["is_bot"] is True
    human_recent = [c for c in recent if not c["is_bot"]]
    assert human_recent[0]["contact_email"] == "ahmed@smartlink.example"
    assert human_recent[0]["actions_executed"]


def test_send_time_substitution_in_deliver():
    s = setup()
    from app.email_service import _deliver
    db = SessionLocal()
    campaign = EmailCampaign(business_id=kh(), name="Smart Campaign",
                             subject="Hi", body_html="", body_text="")
    account = SendingAccount(business_id=kh(), name="Smart SMTP",
                             host="mailpit", port=1025,
                             from_email="smart@khutbif.example",
                             from_name="Khutbif")
    db.add_all([campaign, account])
    db.flush()
    send = EmailSend(business_id=kh(), campaign_id=campaign.id,
                     contact_business_id=s["ahmed"]["id"],
                     to_email="ahmed@smartlink.example",
                     dedupe_key=f"smart-test:{uuid.uuid4()}")
    db.add(send)
    db.flush()
    captured = {}

    def fake_sender(acc, msg):
        captured["html"] = msg.get_body(("html",)).get_content()
        captured["text"] = msg.get_body(("plain",)).get_content()
        return msg["Message-ID"]

    body_html = ('<p>Hi {{first_name}}</p>'
                 '<p><a href="smartlink:book-demo">Book</a> '
                 '<a href="{{smart_link:pricing-page}}">Pricing</a> '
                 '<a href="{{smart_link:no-such-link}}">Broken</a></p>')
    body_text = "Book: {{smart_link:book-demo}}"
    ok = _deliver(db, send, account, "Hi", body_html, body_text,
                  True, True, fake_sender, user_id=s["owner_id"])
    db.commit()
    assert ok
    html_out, text_out = captured["html"], captured["text"]
    assert "/s/book-demo?t=" in html_out and "/s/pricing-page?t=" in html_out
    assert "smartlink:" not in html_out and "{{smart_link" not in html_out
    assert 'href="#"' in html_out  # unknown slug neutralized
    assert "/s/book-demo?t=" in text_out
    # smart links are not double-wrapped by click tracking
    assert "/api/v1/public/email/click/" not in html_out.split("/s/book-demo")[0][-200:]
    # token carries campaign attribution + send id
    token = html_out.split("/s/book-demo?t=")[1].split('"')[0].split("&")[0]
    payload = smart_link_service.parse_token(token)
    assert payload["st"] == "campaign" and payload["si"] == campaign.id
    assert payload["send"] == send.id and payload["cb"] == s["ahmed"]["id"]
    db.close()
    # clicking it records email-click attribution on the send
    get_settings().automation_allow_private_webhooks = True
    try:
        assert click(f"/s/book-demo?t={token}").status_code == 302
    finally:
        get_settings().automation_allow_private_webhooks = False
    db = SessionLocal()
    send = db.get(EmailSend, send.id)
    assert send.clicked_count == 1 and send.first_clicked_at
    db.close()


def test_delete_soft_and_slug_stays_reserved():
    setup()
    link = create_link(kh(), "temp-link", [],
                       destination="https://khutbif.example/temp")
    assert click("/s/temp-link").status_code == 302
    r = client.delete(f"/api/v1/businesses/{kh()}/smart-links/{link['id']}",
                      headers=H)
    assert r.status_code == 200 and r.json()["deleted"] is True
    assert client.get(
        f"/api/v1/businesses/{kh()}/smart-links/{link['id']}").status_code == 404
    assert click("/s/temp-link").status_code == 404
    r = client.post(f"/api/v1/businesses/{kh()}/smart-links", json={
        "name": "Reuse", "slug": "temp-link",
        "destination_url": "https://example.com", "actions": []}, headers=H)
    assert r.status_code == 409
