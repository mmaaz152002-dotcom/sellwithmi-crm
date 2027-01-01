"""Automation builder UI deep review: engine gaps found from the canvas.

- A chosen shared template is authoritative: stale custom subject/body
  left in step config must never override it; only an explicit
  subject_override may replace the template subject.
- Publish validation covers the fields the canvas now exposes: chosen
  sender, create-deal owner, AI action, notify target, score bounds,
  task priority/due bounds.
"""
import json, os, tempfile
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import EmailJob

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}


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
    r = client.post("/api/v1/businesses", json={"name": "UI Review"},
                    headers=H)
    assert r.status_code == 201, r.text
    _state["B"] = r.json()["id"]
    r = client.post(f"/api/v1/businesses/{_state['B']}/email/accounts", json={
        "name": "Sender", "host": "mailpit", "port": 1025,
        "from_name": "Review", "from_email": "review@example.hu",
        "daily_limit": 50}, headers=H)
    assert r.status_code == 201, r.text
    _state["account"] = r.json()
    r = client.post(f"/api/v1/businesses/{_state['B']}/email/templates", json={
        "name": "Tpl Review", "subject": "Template subject",
        "body_html": "<p>Template body</p>", "body_text": "Template body"},
        headers=H)
    assert r.status_code == 201, r.text
    _state["template"] = r.json()
    r = client.post(f"/api/v1/businesses/{_state['B']}/contacts", json={
        "first_name": "Ahmed", "email": "ahmed-review@mosque.example"},
        headers=H)
    assert r.status_code in (200, 201), r.text
    _state["contact"] = r.json()
    return _state


def validate(steps):
    s = setup()
    r = client.post(f"/api/v1/businesses/{s['B']}/automations/validate", json={
        "trigger_type": "manual", "trigger_config": {},
        "conditions": {"match": "all", "conditions": []}, "steps": steps},
        headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_template_wins_over_stale_custom_body():
    s = setup()
    steps = [{"type": "send_email", "config": {
        "template_name": "Tpl Review",
        # Stale custom content from before the template was picked.
        "subject": "Stale subject", "body_html": "<p>Stale</p>",
        "body_text": "Stale"}}]
    r = client.post(f"/api/v1/businesses/{s['B']}/automations", json={
        "name": "Tpl wins", "status": "draft", "trigger_type": "manual",
        "steps": steps}, headers=H)
    assert r.status_code == 201, r.text
    auto = r.json()
    contact_id = s["contact"].get("contact_business_id") or s["contact"]["id"]
    r = client.post(
        f"/api/v1/businesses/{s['B']}/automations/{auto['id']}/enroll",
        json={"contact_business_id": contact_id}, headers=H)
    assert r.json()["status"] == "completed", r.text
    db = SessionLocal()
    job = db.query(EmailJob).filter_by(
        job_type="automation_email", business_id=s["B"]).order_by(
        EmailJob.created_at.desc()).first()
    payload = json.loads(job.payload)
    assert payload["template_id"] == s["template"]["id"]
    assert payload["subject"] is None
    assert payload["body_html"] is None and payload["body_text"] is None
    db.close()

    # Explicit subject override is honoured, body still the template's.
    steps[0]["config"]["subject_override"] = "Override {{first_name}}"
    r = client.patch(f"/api/v1/businesses/{s['B']}/automations/{auto['id']}",
                     json={"steps": steps}, headers=H)
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/v1/businesses/{s['B']}/automations/{auto['id']}/enroll",
        json={"contact_business_id": contact_id}, headers=H)
    assert r.json()["status"] == "completed", r.text
    db = SessionLocal()
    job = db.query(EmailJob).filter_by(
        job_type="automation_email", business_id=s["B"]).order_by(
        EmailJob.created_at.desc()).first()
    payload = json.loads(job.payload)
    assert payload["subject"] == "Override {{first_name}}"
    assert payload["body_html"] is None
    db.close()


def test_publish_validation_for_canvas_fields():
    s = setup()
    out = validate([
        {"type": "send_custom_email", "config": {
            "subject": "Hi", "body_text": "Body",
            "sending_account_id": "ghost-account"}},
        {"type": "create_deal", "config": {"owner_user_id": "ghost-user"}},
        {"type": "ai", "config": {"action": "explode"}},
        {"type": "ai", "config": {"action": "draft"}},
        {"type": "notify", "config": {"target": "user"}},
        {"type": "notify", "config": {"target": "everyone"}},
        {"type": "update_score", "config": {"score": 500}},
        {"type": "create_next_action", "config": {
            "priority": "whenever", "due_in_days": 9999}},
    ])
    assert out["valid"] is False
    fields = {e["field"] for e in out["errors"]}
    assert {"sending_account_id", "owner_user_id", "action",
            "template_text", "user_id", "target", "score", "priority",
            "due_in_days"} <= fields, out

    ok = validate([
        {"type": "send_custom_email", "config": {
            "subject": "Hi", "body_text": "Body",
            "sending_account_id": s["account"]["id"]}},
        {"type": "ai", "config": {"action": "draft", "goal": "welcome"}},
        {"type": "notify", "config": {"target": "managers", "title": "Hi"}},
        {"type": "update_score", "config": {"delta": -10}},
        {"type": "create_next_action", "config": {
            "title": "Call", "priority": "high", "due_in_days": 0}},
        {"type": "wait", "config": {"hours": 0.25}},
        {"type": "branch", "config": {
            "conditions": {"match": "all", "conditions": [
                {"field": "owner_user_id", "op": "exists"}]},
            "then_steps": [{"type": "end", "config": {}}],
            "else_steps": []}},
    ])
    assert ok == {"valid": True, "errors": []}, ok
