"""Visual builder Phase A: publish validation endpoint + publish blocking.

Drafts autosave with structural validation only; publishing (status=active)
requires referenced tag/template/pipeline/stage/sequence rows to exist in
the same business, with errors pinned by path/step_path for the canvas."""
import os, tempfile
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

from app.db import Base, engine
from app.main import app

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
            "name": "Gerald", "email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code in (200, 201), r.text
    _state["me"] = r.json()

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["A"], _state["B"] = biz("Builder A"), biz("Builder B")
    r = client.post(f"/api/v1/businesses/{_state['A']}/pipelines", json={
        "name": "Sales A", "is_default": True, "stages": [
            {"name": "New", "probability": 10},
            {"name": "Interested", "probability": 50},
            {"name": "Lost", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    _state["pipeline"] = r.json()
    r = client.post(f"/api/v1/businesses/{_state['A']}/email/templates", json={
        "name": "Welcome A", "subject": "Hi", "body_text": "Hello"}, headers=H)
    assert r.status_code == 201, r.text
    _state["template"] = r.json()
    r = client.post(f"/api/v1/businesses/{_state['A']}/email/sequences",
                    json={"name": "Nurture A"}, headers=H)
    assert r.status_code == 201, r.text
    _state["sequence"] = r.json()
    r = client.post(f"/api/v1/businesses/{_state['A']}/tags",
                    json={"name": "VIP A"}, headers=H)
    assert r.status_code == 201, r.text
    _state["tag"] = r.json()
    return _state


def validate(business, steps, trigger="manual", conditions=None):
    r = client.post(f"/api/v1/businesses/{business}/automations/validate", json={
        "trigger_type": trigger, "trigger_config": {},
        "conditions": conditions or {"match": "all", "conditions": []},
        "steps": steps}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_validate_ok_and_missing_refs_pinned():
    s = setup()
    ok = validate(s["A"], [
        {"type": "send_email", "config": {"template_name": "Welcome A"}},
        {"type": "move_deal", "config": {"stage_name": "Interested"}},
        {"type": "enroll_sequence", "config": {"sequence_name": "Nurture A"}},
        {"type": "remove_tag", "config": {"tag_name": "VIP A"}},
        # add_tag by name auto-creates at runtime: not an error.
        {"type": "add_tag", "config": {"tag_name": "Brand New Tag"}},
        {"type": "stop_sequence", "config": {}},  # blank = stop all
        {"type": "wait", "config": {"days": 2}},
    ])
    assert ok == {"valid": True, "errors": []}, ok

    bad = validate(s["A"], [
        {"type": "send_email", "config": {"template_name": "Nope"}},
        {"type": "branch", "config": {
            "conditions": {"match": "all", "conditions": [
                {"field": "lead_score", "op": "gte", "value": 50}]},
            "then_steps": [{"type": "move_deal",
                            "config": {"stage_name": "Ghost Stage"}}],
            "else_steps": [{"type": "enroll_sequence",
                            "config": {"sequence_name": "Ghost Seq"}}]}},
        {"type": "create_deal", "config": {"pipeline_name": "Ghost Pipe"}},
        {"type": "remove_tag", "config": {"tag_name": "Ghost Tag"}},
        {"type": "webhook", "config": {}},
        {"type": "wait", "config": {"days": 0}},
    ])
    assert bad["valid"] is False
    by_path = {e["path"]: e for e in bad["errors"]}
    assert by_path["steps[0].config.template_name"]["step_index"] == 0
    nested = by_path["steps[1].config.then_steps[0].config.stage_name"]
    assert nested["step_index"] == 1 and nested["step_path"] == [1, "then", 0]
    assert "steps[1].config.else_steps[0].config.sequence_name" in by_path
    assert "steps[2].config.pipeline_name" in by_path
    assert "steps[3].config.tag_name" in by_path
    assert "steps[4].config.url" in by_path
    assert "steps[5].config.days" in by_path


def test_validate_business_scoped_and_structural():
    s = setup()
    # Template exists in A, not in B.
    out = validate(s["B"], [{"type": "send_email",
                             "config": {"template_name": "Welcome A"}}])
    assert out["valid"] is False
    out = validate(s["A"], [{"type": "explode", "config": {}}], trigger="nope")
    fields = {e["field"] for e in out["errors"]}
    assert "trigger_type" in fields and "type" in fields
    # Empty branch condition is a publish error pinned to the branch node.
    out = validate(s["A"], [{"type": "branch", "config": {
        "conditions": {"match": "all", "conditions": []},
        "then_steps": [], "else_steps": []}}])
    assert out["errors"][0]["step_path"] == [0]
    assert out["errors"][0]["field"] == "conditions"


def test_publish_blocked_but_draft_autosaves():
    s = setup()
    steps = [{"type": "send_email", "config": {"template_name": "Missing"}}]
    # Draft create + autosave PATCH succeed despite the broken reference.
    r = client.post(f"/api/v1/businesses/{s['A']}/automations", json={
        "name": "Drafty", "status": "draft", "trigger_type": "manual",
        "steps": steps}, headers=H)
    assert r.status_code == 201, r.text
    auto = r.json()
    r = client.patch(f"/api/v1/businesses/{s['A']}/automations/{auto['id']}",
                     json={"steps": steps, "name": "Drafty 2"}, headers=H)
    assert r.status_code == 200, r.text
    # Publish is blocked until the reference is fixed.
    r = client.patch(f"/api/v1/businesses/{s['A']}/automations/{auto['id']}",
                     json={"status": "active"}, headers=H)
    assert r.status_code == 422 and "template" in r.text.lower()
    r = client.post(f"/api/v1/businesses/{s['A']}/automations", json={
        "name": "Born active bad", "status": "active",
        "trigger_type": "manual", "steps": steps}, headers=H)
    assert r.status_code == 422
    # Fix the step, then publish works; pause always works.
    fixed = [{"type": "send_email", "config": {"template_name": "Welcome A"}}]
    r = client.patch(f"/api/v1/businesses/{s['A']}/automations/{auto['id']}",
                     json={"steps": fixed, "status": "active"}, headers=H)
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    r = client.patch(f"/api/v1/businesses/{s['A']}/automations/{auto['id']}",
                     json={"status": "paused"}, headers=H)
    assert r.status_code == 200, r.text
