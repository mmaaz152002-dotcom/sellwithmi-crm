"""Phase 12 tests: per-business API keys, contact sync, outgoing webhooks."""
import hashlib, hmac, json, os, tempfile
from datetime import datetime, timedelta, timezone
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

import app.api_service as api_service
from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import (ApiKey, Automation, AutomationRun, ContactBusiness,
                        TimelineEvent, WebhookDelivery, WebhookSubscription)

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}
ALL_SCOPES = ["contacts:read", "contacts:write", "companies:read",
              "companies:write", "deals:read", "deals:write",
              "events:write", "finance:read"]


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
            "name": "Gerald", "email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code in (200, 201), r.text

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("Phase12 Khutbif"), biz("Phase12 Sellwithmi")
    r = client.post(f"/api/v1/businesses/{_state['KH']}/pipelines", json={
        "name": "Outreach12", "is_default": True, "stages": [
            {"name": "New Lead", "probability": 10},
            {"name": "Trial", "probability": 60},
            {"name": "Won", "probability": 100, "is_won": True},
            {"name": "Lost", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    _state["pipeline"] = r.json()
    _state["stages"] = {s["name"]: s["id"] for s in r.json()["stages"]}
    return _state


def kh():
    return setup()["KH"]


def sw():
    return setup()["SW"]


def make_key(business_id, scopes=ALL_SCOPES, name="sync", **extra):
    r = client.post(f"/api/v1/businesses/{business_id}/api-keys",
                    json={"name": name, "scopes": scopes, **extra}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def auth(key):
    return {"Authorization": f"Bearer {key}"}


def test_key_hash_not_exposed_scope_and_isolation():
    setup()
    created = make_key(kh(), scopes=["contacts:read"], name="read-only")
    full = created["api_key"]
    assert full.startswith("crm_live_")
    # list never returns the full key or hash
    r = client.get(f"/api/v1/businesses/{kh()}/api-keys")
    assert r.status_code == 200
    assert full not in r.text and "key_hash" not in r.text
    db = SessionLocal()
    row = db.get(ApiKey, created["id"])
    assert row.key_hash == hashlib.sha256(full.encode()).hexdigest()
    assert full not in row.key_hash
    db.close()
    # X-API-Key header also works; scope denial on write + finance
    r = client.get("/api/public/v1/contacts", headers={"X-API-Key": full})
    assert r.status_code == 200, r.text
    r = client.post("/api/public/v1/contacts",
                    json={"first_name": "Nope", "email": "nope12@x.example"},
                    headers=auth(full))
    assert r.status_code == 403, r.text
    r = client.get("/api/public/v1/subscriptions", headers=auth(full))
    assert r.status_code == 403, r.text
    # no key / bad key
    assert client.get("/api/public/v1/contacts").status_code == 401
    assert client.get("/api/public/v1/contacts",
                      headers=auth("crm_live_deadbeef_wrong")).status_code == 401
    # isolation: Khutbif key only ever sees Khutbif business
    r = client.get("/api/public/v1/me", headers=auth(full))
    assert r.json()["business_id"] == kh()
    full_key = make_key(kh(), name="full")["api_key"]
    _state["key"] = full_key
    r = client.post("/api/public/v1/contacts/upsert", json={
        "first_name": "Ahmed", "email": "ahmed12@mosque.example",
        "external_id": "mosque-1", "external_source": "khutbif-app"},
        headers=auth(full_key))
    assert r.status_code == 200, r.text
    _state["ahmed"] = r.json()
    sw_key = make_key(sw(), name="sw-full")["api_key"]
    _state["sw_key"] = sw_key
    r = client.get("/api/public/v1/contacts", headers=auth(sw_key))
    assert all(c["email"] != "ahmed12@mosque.example" for c in r.json()["data"])
    r = client.get(f"/api/public/v1/contacts/{_state['ahmed']['id']}",
                   headers=auth(sw_key))
    assert r.status_code == 404, r.text
    # same person can exist in Sellwithmi separately via its own key
    r = client.post("/api/public/v1/contacts/upsert", json={
        "first_name": "Ahmed", "email": "ahmed12@mosque.example",
        "external_id": "store-1", "external_source": "sellwithmi-app"},
        headers=auth(sw_key))
    assert r.status_code == 200 and r.json()["business_id"] == sw()


def test_bulk_upsert_idempotent_sync_and_tombstone():
    setup()
    key = _state["key"]
    contacts = [{
        "first_name": f"Imam{i}", "email": f"imam{i}@mosque12.example",
        "external_id": f"mosque-{100 + i}", "external_source": "khutbif-app",
        "tag_names": ["Mosque"], "company_name": f"Mosque {i}",
        "company_domain": f"mosque{i}.example", "lifecycle_stage": "lead",
    } for i in range(50)]
    headers = {**auth(key), "Idempotency-Key": "bulk-sync-001"}
    r = client.post("/api/public/v1/contacts/bulk-upsert",
                    json={"contacts": contacts}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["counts"] == {"created": 50, "updated": 0,
                                  "skipped": 0, "errors": 0}
    # exact replay returns stored response, creates nothing new
    r2 = client.post("/api/public/v1/contacts/bulk-upsert",
                     json={"contacts": contacts}, headers=headers)
    assert r2.json()["counts"]["created"] == 50
    # same payload, new idempotency key -> all updates, no duplicates
    r3 = client.post("/api/public/v1/contacts/bulk-upsert",
                     json={"contacts": contacts},
                     headers={**auth(key), "Idempotency-Key": "bulk-sync-002"})
    assert r3.json()["counts"] == {"created": 0, "updated": 50,
                                   "skipped": 0, "errors": 0}
    # idempotency key reused with different payload -> 409
    r4 = client.post("/api/public/v1/contacts/bulk-upsert",
                     json={"contacts": contacts[:1]}, headers=headers)
    assert r4.status_code == 409, r4.text
    db = SessionLocal()
    count = db.query(ContactBusiness).filter_by(
        business_id=kh(), external_source="khutbif-app").filter(
        ContactBusiness.deleted_at.is_(None)).count()
    assert count == 51  # 50 bulk + Ahmed
    db.close()
    # skip_older: stale client timestamp must not overwrite
    stale = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    r = client.post("/api/public/v1/contacts/bulk-upsert", json={
        "conflict_policy": "skip_older",
        "contacts": [{**contacts[0], "first_name": "STALE",
                      "client_updated_at": stale}]}, headers=auth(key))
    assert r.json()["counts"]["skipped"] == 1, r.text
    r = client.get("/api/public/v1/contacts?external_id=mosque-100",
                   headers=auth(key))
    assert r.json()["data"][0]["first_name"] == "Imam0"
    # updated_since + cursor pagination
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    r = client.get("/api/public/v1/contacts",
                   params={"updated_since": since, "limit": 10}, headers=auth(key))
    assert len(r.json()["data"]) == 10 and r.json()["has_more"] is True
    cursor = r.json()["next_cursor"]
    r = client.get("/api/public/v1/contacts",
                   params={"updated_since": since, "limit": 10, "cursor": cursor},
                   headers=auth(key))
    assert len(r.json()["data"]) == 10
    # delete -> tombstone visible to sync clients
    victim = client.get("/api/public/v1/contacts?external_id=mosque-149",
                        headers=auth(key)).json()["data"][0]
    r = client.delete(f"/api/public/v1/contacts/{victim['id']}", headers=auth(key))
    assert r.status_code == 200, r.text
    r = client.get("/api/public/v1/sync/tombstones",
                   params={"since": since}, headers=auth(key))
    assert any(t["external_id"] == "mosque-149" for t in r.json()["contacts"])


def test_companies_tags_lists_via_api():
    setup()
    key = _state["key"]
    r = client.post("/api/public/v1/companies/upsert", json={
        "name": "Al-Noor Mosque 12", "domain": "alnoor12.example",
        "external_id": "org-1", "external_source": "khutbif-app"},
        headers=auth(key))
    assert r.status_code == 200 and r.json()["_action"] == "created", r.text
    company = r.json()
    r = client.post("/api/public/v1/companies/upsert", json={
        "name": "Al-Noor Mosque 12 (renamed)", "domain": "alnoor12.example",
        "external_id": "org-1", "external_source": "khutbif-app"},
        headers=auth(key))
    assert r.json()["_action"] == "updated" and r.json()["id"] == company["id"]
    ahmed_id = _state["ahmed"]["id"]
    r = client.post(f"/api/public/v1/contacts/{ahmed_id}/tags",
                    json={"name": "VIP"}, headers=auth(key))
    assert "VIP" in [t["name"] for t in r.json()["tags"]]
    tag_id = [t["id"] for t in r.json()["tags"] if t["name"] == "VIP"][0]
    r = client.post(f"/api/public/v1/contacts/{ahmed_id}/lists",
                    json={"name": "Trial mosques"}, headers=auth(key))
    assert "Trial mosques" in [l["name"] for l in r.json()["lists"]]
    list_id = [l["id"] for l in r.json()["lists"]
               if l["name"] == "Trial mosques"][0]
    r = client.delete(f"/api/public/v1/contacts/{ahmed_id}/tags/{tag_id}",
                      headers=auth(key))
    assert "VIP" not in [t["name"] for t in r.json()["tags"]]
    r = client.delete(f"/api/public/v1/contacts/{ahmed_id}/lists/{list_id}",
                      headers=auth(key))
    assert "Trial mosques" not in [l["name"] for l in r.json()["lists"]]
    # cross-business company access impossible
    r = client.get(f"/api/public/v1/companies/{company['id']}",
                   headers=auth(_state["sw_key"]))
    assert r.status_code == 404


def test_deal_create_move_lost_reason_and_event_automation():
    setup()
    key = _state["key"]
    r = client.post("/api/public/v1/deals", json={
        "title": "Al-Noor Majlis via API", "pipeline_name": "Outreach12",
        "stage_name": "New Lead", "contact_external_id": "mosque-1",
        "contact_external_source": "khutbif-app", "source": "api",
        "line_items": [{"name": "Majlis", "unit_price_minor": 4000,
                        "interval": "monthly"}]},
        headers={**auth(key), "Idempotency-Key": "deal-001"})
    assert r.status_code == 201, r.text
    deal = r.json()
    assert deal["mrr_minor"] == 4000
    # idempotent replay: same deal, no duplicate
    r2 = client.post("/api/public/v1/deals", json={
        "title": "Al-Noor Majlis via API", "pipeline_name": "Outreach12",
        "stage_name": "New Lead", "contact_external_id": "mosque-1",
        "contact_external_source": "khutbif-app", "source": "api",
        "line_items": [{"name": "Majlis", "unit_price_minor": 4000,
                        "interval": "monthly"}]},
        headers={**auth(key), "Idempotency-Key": "deal-001"})
    assert r2.json()["id"] == deal["id"]
    # move to Trial, then Lost without reason rejected, with reason stored
    r = client.post(f"/api/public/v1/deals/{deal['id']}/move",
                    json={"stage_name": "Trial"}, headers=auth(key))
    assert r.status_code == 200 and r.json()["stage_name"] == "Trial", r.text
    r = client.post(f"/api/public/v1/deals/{deal['id']}/move",
                    json={"stage_name": "Lost"}, headers=auth(key))
    assert r.status_code == 422, r.text
    r = client.post(f"/api/public/v1/deals/{deal['id']}/move", json={
        "stage_name": "Lost",
        "exit": {"category": "price", "note": "Board said too expensive"}},
        headers=auth(key))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "lost" and r.json()["exit_category"] == "price"
    # custom event -> timeline + automation trigger
    db = SessionLocal()
    db.add(Automation(
        business_id=kh(), name="Trial started tag", trigger_type="custom_event",
        trigger_config=json.dumps({"event_name": "trial_started"}),
        conditions=json.dumps({"match": "all", "conditions": []}),
        steps=json.dumps([{"type": "add_tag",
                           "config": {"tag_name": "In Trial"}}]),
        status="active", reentry_policy="always"))
    db.commit(); db.close()
    r = client.post("/api/public/v1/events/track", json={
        "event_name": "trial_started", "contact_external_id": "mosque-1",
        "contact_external_source": "khutbif-app",
        "properties": {"plan": "majlis"}}, headers=auth(key))
    assert r.status_code == 201, r.text
    assert r.json()["automation_runs"] == 1
    r = client.get(f"/api/public/v1/contacts/{_state['ahmed']['id']}",
                   headers=auth(key))
    assert "In Trial" in [t["name"] for t in r.json()["tags"]]
    db = SessionLocal()
    events = db.query(TimelineEvent).filter_by(
        business_id=kh(), event_type="custom:trial_started").all()
    assert len(events) == 1
    runs = db.query(AutomationRun).filter_by(
        business_id=kh(), trigger_type="custom_event").all()
    assert runs and runs[0].status == "completed"
    db.close()
    # subscriptions read with finance scope (empty is fine), scope enforced above
    r = client.get("/api/public/v1/subscriptions", headers=auth(key))
    assert r.status_code == 200 and "data" in r.json()


def test_webhook_signature_delivery_retry_and_disable():
    setup()
    get_settings().automation_allow_private_webhooks = True
    sent = []

    def fake_sender(url, body, headers):
        sent.append((url, body, headers))
        return 200 if len(sent) > 1 else 500  # first attempt fails

    old_sender = api_service.WEBHOOK_HTTP_SENDER
    api_service.WEBHOOK_HTTP_SENDER = fake_sender
    try:
        r = client.post(f"/api/v1/businesses/{kh()}/webhooks", json={
            "name": "n8n", "url": "https://hooks.example.test/crm",
            "events": ["contact.created", "deal.lost"]}, headers=H)
        assert r.status_code == 201, r.text
        hook = r.json()
        secret = hook["secret"]
        assert secret.startswith("whsec_")
        # list never returns secret
        r = client.get(f"/api/v1/businesses/{kh()}/webhooks")
        assert secret not in r.text and "secret_encrypted" not in r.text
        # creating a contact queues a delivery; worker attempt fails then retries
        key = _state["key"]
        r = client.post("/api/public/v1/contacts/upsert", json={
            "first_name": "Webhook", "email": "webhook12@mosque.example",
            "external_id": "mosque-wh", "external_source": "khutbif-app"},
            headers=auth(key))
        assert r.status_code == 200, r.text
        db = SessionLocal()
        delivery = db.query(WebhookDelivery).filter_by(
            business_id=kh(), subscription_id=hook["id"],
            event_type="contact.created").order_by(
            WebhookDelivery.created_at.desc()).first()
        assert delivery is not None and delivery.status == "pending"
        results = api_service.process_webhook_deliveries(db)
        db.commit()
        db.refresh(delivery)
        assert delivery.status == "failed" and delivery.attempts == 1
        assert delivery.next_attempt_at is not None
        # force due, retry succeeds; signature verifies with the secret
        delivery.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
        api_service.process_webhook_deliveries(db)
        db.commit(); db.refresh(delivery)
        assert delivery.status == "succeeded" and delivery.attempts == 2
        db.close()
        assert len(sent) == 2
        url, body, headers = sent[-1]
        expected = "sha256=" + hmac.new(
            secret.encode(),
            f"{headers['X-CRM-Timestamp']}.".encode() + body,
            hashlib.sha256).hexdigest()
        assert hmac.compare_digest(expected, headers["X-CRM-Signature"])
        assert headers["X-CRM-Event"] == "contact.created"
        assert json.loads(body)["type"] == "contact.created"
        # test ping endpoint delivers immediately
        r = client.post(f"/api/v1/businesses/{kh()}/webhooks/{hook['id']}/test",
                        headers=H)
        assert r.status_code == 200 and r.json()["status"] == "succeeded", r.text
        # delivery log visible in settings API
        r = client.get(
            f"/api/v1/businesses/{kh()}/webhooks/{hook['id']}/deliveries")
        assert r.status_code == 200 and len(r.json()["data"]) >= 2
        _state["hook"] = hook
    finally:
        api_service.WEBHOOK_HTTP_SENDER = old_sender
        get_settings().automation_allow_private_webhooks = False
    # SSRF guard: private URL delivery is blocked and logged, not sent
    r = client.post(f"/api/v1/businesses/{kh()}/webhooks", json={
        "name": "evil", "url": "http://127.0.0.1:9999/hook",
        "events": ["contact.created"]}, headers=H)
    assert r.status_code == 201, r.text
    evil = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/webhooks/{evil['id']}/test",
                    headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert "SSRF" in (r.json()["last_error"] or "")


def test_rate_limit_ip_allowlist_expiry_and_revoke():
    setup()
    limited = make_key(kh(), scopes=["contacts:read"], name="limited",
                       rate_limit_per_minute=2)
    for _ in range(2):
        assert client.get("/api/public/v1/contacts",
                          headers=auth(limited["api_key"])).status_code == 200
    r = client.get("/api/public/v1/contacts", headers=auth(limited["api_key"]))
    assert r.status_code == 429, r.text
    # IP allowlist: TestClient IP is not 203.0.113.10
    ip_key = make_key(kh(), scopes=["contacts:read"], name="ip-locked",
                      ip_allowlist=["203.0.113.10"])
    r = client.get("/api/public/v1/contacts", headers=auth(ip_key["api_key"]))
    assert r.status_code == 403, r.text
    # expired key rejected
    expired = make_key(kh(), scopes=["contacts:read"], name="expired",
                       expires_at=(datetime.now(timezone.utc)
                                   - timedelta(hours=1)).isoformat())
    r = client.get("/api/public/v1/contacts", headers=auth(expired["api_key"]))
    assert r.status_code == 401, r.text
    # revoke takes effect immediately; rotate revokes old + issues new
    rotating = make_key(kh(), scopes=["contacts:read"], name="rotating")
    assert client.get("/api/public/v1/contacts",
                      headers=auth(rotating["api_key"])).status_code == 200
    r = client.post(
        f"/api/v1/businesses/{kh()}/api-keys/{rotating['id']}/rotate", headers=H)
    assert r.status_code == 201, r.text
    new_key = r.json()
    assert client.get("/api/public/v1/contacts",
                      headers=auth(rotating["api_key"])).status_code == 401
    assert client.get("/api/public/v1/contacts",
                      headers=auth(new_key["api_key"])).status_code == 200
    r = client.post(
        f"/api/v1/businesses/{kh()}/api-keys/{new_key['id']}/revoke", headers=H)
    assert r.status_code == 200 and r.json()["revoked_at"]
    assert client.get("/api/public/v1/contacts",
                      headers=auth(new_key["api_key"])).status_code == 401
    # usage summary
    r = client.get(f"/api/v1/businesses/{kh()}/api-usage")
    assert r.status_code == 200
    assert r.json()["api_keys"]["total_requests"] > 0
    assert r.json()["webhooks"]["succeeded"] >= 1
