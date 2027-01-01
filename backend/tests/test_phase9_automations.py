"""Phase 9 tests: automations engine, triggers, delays, webhooks, isolation."""
import hashlib, hmac, json, os, tempfile
from datetime import datetime, timedelta, timezone
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

import app.automation_service as auto_service
from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.email_service import process_due_jobs
from app.main import app
from app.models import (ActionToken, AutomationEnrollment, AutomationRun,
                        ContactBusiness, Deal, EmailJob, Notification, Tag)
from app.security import hash_token

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}


def setup():
    if _state:
        return _state
    get_settings().email_webhook_secret = "test-webhook-secret-9"
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/register", json={
            "name": "Gerald", "email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code in (200, 201), r.text
    _state["me"] = r.json()

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("Phase9 Khutbif"), biz("Phase9 Sellwithmi")

    def contact(first, email, score=80):
        r = client.post(f"/api/v1/businesses/{_state['KH']}/contacts", json={
            "first_name": first, "last_name": "Test", "email": email,
            "lead_score": score}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    _state["ahmed"] = contact("Ahmed", "ahmed9@mosque.example", 86)
    _state["yusuf"] = contact("Yusuf", "yusuf9@mosque.example", 40)
    r = client.post(f"/api/v1/businesses/{_state['KH']}/pipelines", json={
        "name": "Outreach9", "is_default": True, "stages": [
            {"name": "Contacted", "probability": 20},
            {"name": "Interested", "probability": 50},
            {"name": "Won", "probability": 100, "is_won": True},
            {"name": "Lost", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    _state["pipeline"] = r.json()
    _state["stages"] = {s["name"]: s["id"] for s in r.json()["stages"]}
    r = client.post(f"/api/v1/businesses/{_state['KH']}/deals", json={
        "title": "Ahmed deal 9", "pipeline_id": _state["pipeline"]["id"],
        "stage_id": _state["stages"]["Contacted"],
        "contact_business_id": _state["ahmed"]["id"]}, headers=H)
    assert r.status_code == 201, r.text
    _state["deal"] = r.json()
    r = client.post(f"/api/v1/businesses/{_state['KH']}/tags",
                    json={"name": "VIP9"}, headers=H)
    assert r.status_code == 201, r.text
    _state["tag"] = r.json()
    return _state


def kh():
    return setup()["KH"]


def make_automation(name, trigger, steps, status="active", trigger_config=None,
                    conditions=None, reentry="always", business=None):
    r = client.post(f"/api/v1/businesses/{business or kh()}/automations", json={
        "name": name, "status": status, "trigger_type": trigger,
        "trigger_config": trigger_config or {},
        "conditions": conditions or {"match": "all", "conditions": []},
        "steps": steps, "reentry_policy": reentry, "cooldown_days": 30}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def runs(automation_id):
    r = client.get(f"/api/v1/businesses/{kh()}/automations/{automation_id}/runs")
    assert r.status_code == 200, r.text
    return r.json()


def contact_tags(cb_id):
    r = client.get(f"/api/v1/businesses/{kh()}/contacts/{cb_id}")
    assert r.status_code == 200, r.text
    return [t["name"] for t in r.json()["tags"]]


def test_crud_validation_and_template_clone():
    setup()
    r = client.post(f"/api/v1/businesses/{kh()}/automations", json={
        "name": "Bad", "trigger_type": "nope", "steps": [{"type": "explode", "config": {}}]},
        headers=H)
    assert r.status_code == 422
    r = client.post(f"/api/v1/businesses/{kh()}/automations/templates/positive_reply/clone",
                    headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "draft" and r.json()["trigger_type"] == "reply_received"
    meta = client.get(f"/api/v1/businesses/{kh()}/automations/meta").json()
    assert "payment_failed" in meta["triggers"] and len(meta["templates"]) == 7


def test_tag_trigger_with_conditions():
    setup()
    auto = make_automation(
        "VIP tag -> hot", "tag_added",
        [{"type": "add_tag", "config": {"tag_name": "Hot9"}},
         {"type": "update_score", "config": {"delta": 5}}],
        trigger_config={"tag_id": setup()["tag"]["id"]},
        conditions={"match": "all", "conditions": [
            {"field": "lead_score", "op": "gte", "value": 50}]})
    # Yusuf score 40: condition blocks.
    r = client.post(f"/api/v1/businesses/{kh()}/contacts/bulk", json={
        "ids": [setup()["yusuf"]["id"]], "action": "add_tag",
        "tag_id": setup()["tag"]["id"]}, headers=H)
    assert r.status_code == 200, r.text
    assert "Hot9" not in contact_tags(setup()["yusuf"]["id"])
    # Ahmed score 86: fires.
    r = client.post(f"/api/v1/businesses/{kh()}/contacts/bulk", json={
        "ids": [setup()["ahmed"]["id"]], "action": "add_tag",
        "tag_id": setup()["tag"]["id"]}, headers=H)
    assert r.status_code == 200, r.text
    assert "Hot9" in contact_tags(setup()["ahmed"]["id"])
    assert runs(auto["id"])[0]["status"] == "completed"


def test_stage_trigger_and_reply_classification_move_deal():
    setup()
    auto = make_automation(
        "Interested reply", "reply_received",
        [{"type": "move_deal", "config": {"stage_name": "Interested"}},
         {"type": "notify", "config": {"target": "owner", "title": "Positive reply 9"}}],
        trigger_config={"classification": "interested"})
    r = client.post(f"/api/v1/public/inbox/webhooks/{kh()}", json={
        "from_email": "ahmed9@mosque.example", "from_name": "Ahmed",
        "subject": "Re: demo", "body_text": "Very interested, lets talk this week",
        "message_id": "<phase9-reply-1@example>"},
        headers={"X-Webhook-Secret": "test-webhook-secret-9"})
    assert r.status_code in (200, 201), r.text
    db = SessionLocal()
    deal = db.get(Deal, setup()["deal"]["id"])
    assert deal.stage_id == setup()["stages"]["Interested"]
    assert db.query(Notification).filter_by(title="Positive reply 9").count() >= 1
    db.close()
    assert runs(auto["id"])[0]["status"] == "completed"


def test_payment_failed_trigger_and_trial_scan():
    setup()
    auto = make_automation(
        "Dunning tag", "payment_failed",
        [{"type": "add_tag", "config": {"tag_name": "PaymentFailed9"}}])
    r = client.post(f"/api/v1/businesses/{kh()}/subscriptions", json={
        "contact_business_id": setup()["ahmed"]["id"], "name": "Majlis",
        "interval": "monthly", "unit_price_minor": 4000, "trial_days": 2}, headers=H)
    assert r.status_code == 201, r.text
    sub = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "subscription_id": sub["id"], "amount_minor": 4000, "currency": "EUR",
        "status": "failed", "method": "card"}, headers=H)
    assert r.status_code == 201, r.text
    assert "PaymentFailed9" in contact_tags(setup()["ahmed"]["id"])
    assert runs(auto["id"])[0]["status"] == "completed"
    # Trial ending scan (trial_days=2 -> ends within 3 days; status may be
    # past_due after failed payment, so create a fresh trial sub for Yusuf).
    r = client.post(f"/api/v1/businesses/{kh()}/subscriptions", json={
        "contact_business_id": setup()["yusuf"]["id"], "name": "ILM",
        "interval": "monthly", "unit_price_minor": 3000, "trial_days": 2}, headers=H)
    assert r.status_code == 201, r.text
    trial_auto = make_automation(
        "Trial ending", "trial_ending",
        [{"type": "add_tag", "config": {"tag_name": "TrialEnding9"}}],
        trigger_config={"days_before": 3})
    r = client.post(f"/api/v1/businesses/{kh()}/automations/run-scans", headers=H)
    assert r.status_code == 200, r.text
    assert "TrialEnding9" in contact_tags(setup()["yusuf"]["id"])
    # Re-scan is deduped.
    before = len(runs(trial_auto["id"]))
    client.post(f"/api/v1/businesses/{kh()}/automations/run-scans", headers=H)
    assert len(runs(trial_auto["id"])) == before


def test_wait_delay_then_process_due():
    setup()
    auto = make_automation(
        "Wait then tag", "manual",
        [{"type": "wait", "config": {"days": 1}},
         {"type": "add_tag", "config": {"tag_name": "AfterWait9"}}], status="draft")
    r = client.post(f"/api/v1/businesses/{kh()}/automations/{auto['id']}/enroll",
                    json={"contact_business_id": setup()["yusuf"]["id"]}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "waiting"
    assert "AfterWait9" not in contact_tags(setup()["yusuf"]["id"])
    db = SessionLocal()
    enrollment = db.query(AutomationEnrollment).filter_by(automation_id=auto["id"]).first()
    enrollment.due_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit(); db.close()
    r = client.post(f"/api/v1/businesses/{kh()}/automations/process-due", headers=H)
    assert r.status_code == 200, r.text
    assert "AfterWait9" in contact_tags(setup()["yusuf"]["id"])
    assert runs(auto["id"])[0]["status"] == "completed"


def test_branch_and_dry_run_no_side_effects():
    setup()
    auto = make_automation(
        "Branch score", "manual",
        [{"type": "branch", "config": {
            "conditions": {"match": "all", "conditions": [
                {"field": "lead_score", "op": "gte", "value": 50}]},
            "then_steps": [{"type": "add_tag", "config": {"tag_name": "BranchHigh9"}}],
            "else_steps": [{"type": "add_tag", "config": {"tag_name": "BranchLow9"}}]}}],
        status="draft")
    r = client.post(f"/api/v1/businesses/{kh()}/automations/{auto['id']}/test-run",
                    json={"contact_business_id": setup()["ahmed"]["id"]}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "dry_run"
    assert all(s["status"] in ("would_do", "completed") for s in r.json()["steps"])
    assert "BranchHigh9" not in contact_tags(setup()["ahmed"]["id"])
    r = client.post(f"/api/v1/businesses/{kh()}/automations/{auto['id']}/enroll",
                    json={"contact_business_id": setup()["yusuf"]["id"]}, headers=H)
    assert r.json()["status"] == "completed"
    assert "BranchLow9" in contact_tags(setup()["yusuf"]["id"])


def test_reentry_once_and_webhook_trigger_dedupe():
    setup()
    auto = make_automation(
        "Once only", "manual",
        [{"type": "add_tag", "config": {"tag_name": "Once9"}}],
        status="draft", reentry="once")
    # Manual enroll uses force=True, so test re-entry via emit path: webhook.
    hook = make_automation(
        "Hook once", "webhook",
        [{"type": "add_tag", "config": {"tag_name": "Hooked9"}}], reentry="once")
    assert hook["webhook_secret"]
    headers = {"X-Automation-Secret": hook["webhook_secret"],
               "Idempotency-Key": "evt-9-1"}
    payload = {"email": "ahmed9@mosque.example", "event_id": "evt-9-1"}
    r1 = client.post(f"/api/v1/public/automations/{hook['id']}/webhook",
                     json=payload, headers=headers)
    assert r1.status_code == 201, r1.text
    r2 = client.post(f"/api/v1/public/automations/{hook['id']}/webhook",
                     json=payload, headers=headers)
    assert r2.json()["run_id"] == r1.json()["run_id"]  # deduped event
    r3 = client.post(f"/api/v1/public/automations/{hook['id']}/webhook",
                     json={"email": "ahmed9@mosque.example"},
                     headers={"X-Automation-Secret": hook["webhook_secret"],
                              "Idempotency-Key": "evt-9-2"})
    assert r3.json()["status"] == "skipped"  # re-entry once
    bad = client.post(f"/api/v1/public/automations/{hook['id']}/webhook",
                      json=payload, headers={"X-Automation-Secret": "wrong"})
    assert bad.status_code == 401
    assert "Hooked9" in contact_tags(setup()["ahmed"]["id"])


def test_webhook_out_ssrf_and_signed_payload():
    setup()
    sent = []

    def fake_sender(url, payload, headers):
        sent.append((url, payload, headers))
        return {"status": 200}

    original = auto_service.WEBHOOK_SENDER
    auto_service.WEBHOOK_SENDER = fake_sender
    orig_dns = auto_service.socket.getaddrinfo
    auto_service.socket.getaddrinfo = lambda host, port, *a, **k: (
        [(2, 1, 6, "", ("93.184.216.34", port))]
        if host == "hooks.example.com" else orig_dns(host, port, *a, **k))
    try:
        blocked = make_automation(
            "SSRF", "manual",
            [{"type": "webhook", "config": {"url": "http://127.0.0.1:8000/admin"}}],
            status="draft")
        r = client.post(f"/api/v1/businesses/{kh()}/automations/{blocked['id']}/enroll",
                        json={"contact_business_id": setup()["ahmed"]["id"]}, headers=H)
        assert r.json()["status"] == "failed"
        assert "SSRF" in (r.json()["error"] or "")
        assert sent == []
        ok = make_automation(
            "Hook out", "manual",
            [{"type": "webhook", "config": {"url": "https://hooks.example.com/crm",
                                            "secret": "signing-secret-9"}}],
            status="draft")
        # example.com resolves publicly; fake sender avoids real network.
        r = client.post(f"/api/v1/businesses/{kh()}/automations/{ok['id']}/enroll",
                        json={"contact_business_id": setup()["ahmed"]["id"]}, headers=H)
        assert r.json()["status"] == "completed", r.text
        assert len(sent) == 1
        url, payload, headers = sent[0]
        body = json.dumps(payload, sort_keys=True).encode()
        expected = "sha256=" + hmac.new(b"signing-secret-9", body, hashlib.sha256).hexdigest()
        assert headers["X-CRM-Signature"] == expected
    finally:
        auto_service.WEBHOOK_SENDER = original
        auto_service.socket.getaddrinfo = orig_dns


def test_send_email_action_queues_and_loop_protection():
    setup()
    r = client.post(f"/api/v1/businesses/{kh()}/email/accounts", json={
        "name": "Auto sender", "host": "mailpit", "port": 1025,
        "from_name": "Khutbif", "from_email": "auto@khutbif9.example",
        "daily_limit": 50}, headers=H)
    assert r.status_code == 201, r.text
    r = client.post(f"/api/v1/businesses/{kh()}/email/templates", json={
        "name": "Welcome9", "subject": "Welcome {{first_name}}",
        "body_html": "<p>Welcome</p>", "body_text": "Welcome"}, headers=H)
    assert r.status_code == 201, r.text
    auto = make_automation(
        "Welcome email", "manual",
        [{"type": "send_email", "config": {"template_name": "Welcome9"}}], status="draft")
    r = client.post(f"/api/v1/businesses/{kh()}/automations/{auto['id']}/enroll",
                    json={"contact_business_id": setup()["ahmed"]["id"]}, headers=H)
    assert r.json()["status"] == "completed", r.text
    db = SessionLocal()
    job = db.query(EmailJob).filter_by(job_type="automation_email",
                                       business_id=kh()).order_by(EmailJob.created_at.desc()).first()
    assert job is not None
    sent = []
    results = process_due_jobs(db, sender=lambda account, msg: sent.append(msg["To"]) or msg["Message-ID"])
    assert any(x.get("sent") == 1 for x in results)
    assert "ahmed9@mosque.example" in sent
    db.close()
    # Loop protection: self-triggering tag automation terminates via depth
    # cap. Phase B publish validation blocks creating this active, so build
    # it as a draft and flip it active directly (legacy automation) to keep
    # covering the runtime guard.
    loop = make_automation(
        "Loop tag", "tag_added",
        [{"type": "add_tag", "config": {"tag_name": "Loop9"}}],
        trigger_config={"tag_name": "Loop9"}, status="draft")
    from app.models import Automation as _Automation
    db = SessionLocal()
    db.get(_Automation, loop["id"]).status = "active"
    db.commit(); db.close()
    r = client.post(f"/api/v1/businesses/{kh()}/tags", json={"name": "Loop9"}, headers=H)
    loop_tag = r.json()
    client.post(f"/api/v1/businesses/{kh()}/contacts/bulk", json={
        "ids": [setup()["yusuf"]["id"]], "action": "add_tag",
        "tag_id": loop_tag["id"]}, headers=H)
    loop_runs = runs(loop["id"])
    assert 1 <= len(loop_runs) <= 6
    assert all(x["status"] == "completed" for x in loop_runs)


def test_isolation_and_viewer_denied():
    setup()
    other = make_automation(
        "Sellwithmi auto", "manual",
        [{"type": "notify", "config": {"target": "owner", "title": "SW"}}],
        business=setup()["SW"])
    r = client.get(f"/api/v1/businesses/{kh()}/automations/{other['id']}")
    assert r.status_code == 404
    db = SessionLocal()
    db.add(ActionToken(kind="invite", email="viewer9@test.hu",
                       token_hash=hash_token("known-invite-token-9"),
                       business_id=kh(), role="viewer",
                       expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
    db.commit(); db.close()
    c2 = TestClient(app)
    r = c2.post("/api/v1/auth/invite/accept", json={
        "token": "known-invite-token-9", "name": "Viewer9", "password": "Password123!"})
    assert r.status_code == 200, r.text
    assert c2.get(f"/api/v1/businesses/{kh()}/automations").status_code == 403
    assert c2.post(f"/api/v1/businesses/{kh()}/automations", json={
        "name": "Nope", "trigger_type": "manual", "steps": []}, headers=H).status_code == 403
