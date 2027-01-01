"""Visual builder Phase B: grouped palette actions, condition groups/fields,
wait delay/until/event+timeout, goal exit, multi-trigger, publish validation."""
import json, os, tempfile, uuid
from datetime import datetime, timedelta, timezone
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

import app.automation_service as auto
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import (ActionToken, AutomationEnrollment, Conversation, Deal,
                        DealExit, EmailJob, EmailSend)
from app.security import hash_token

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

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["A"], _state["B"] = biz("BuilderB A"), biz("BuilderB B")
    a = _state["A"]
    r = client.post(f"/api/v1/businesses/{a}/pipelines", json={
        "name": "SalesB", "is_default": True, "stages": [
            {"name": "NewB", "probability": 10},
            {"name": "InterestedB", "probability": 50},
            {"name": "WonB", "probability": 100, "is_won": True},
            {"name": "LostB", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    _state["pipeline"] = r.json()
    _state["stages"] = {s["name"]: s["id"] for s in r.json()["stages"]}
    _state["tag"] = client.post(f"/api/v1/businesses/{a}/tags",
                                json={"name": "VIPB"}, headers=H).json()
    _state["list"] = client.post(f"/api/v1/businesses/{a}/lists",
                                 json={"name": "ListB"}, headers=H).json()
    client.post(f"/api/v1/businesses/{a}/custom-fields", json={
        "key": "size_b", "label": "Size B", "field_type": "number"}, headers=H)
    _state["product"] = client.post(f"/api/v1/businesses/{a}/products", json={
        "name": "MajlisB", "pricing_model": "monthly", "price_minor": 4000,
        "currency": "EUR"}, headers=H).json()
    _state["form"] = client.post(f"/api/v1/businesses/{a}/forms",
                                 json={"name": "FormB"}, headers=H).json()

    def contact(name, email, score=80, **extra):
        r = client.post(f"/api/v1/businesses/{a}/contacts", json={
            "first_name": name, "last_name": "B", "email": email,
            "lead_score": score, **extra}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    _state["c1"] = contact("One", "one@builderb.example", 86,
                           lifecycle_stage="customer",
                           tag_ids=[_state["tag"]["id"]],
                           list_ids=[_state["list"]["id"]],
                           custom_fields={"size_b": 450})
    _state["c2"] = contact("Two", "two@builderb.example", 20)
    _state["c3"] = contact("Three", "three@builderb.example", 60)
    _state["c4"] = contact("Four", "four@builderb.example", 60)
    r = client.post(f"/api/v1/businesses/{a}/deals", json={
        "title": "Deal B", "pipeline_id": _state["pipeline"]["id"],
        "stage_id": _state["stages"]["InterestedB"],
        "contact_business_id": _state["c1"]["id"],
        "line_items": [{"product_id": _state["product"]["id"]}]}, headers=H)
    assert r.status_code == 201, r.text
    _state["deal"] = r.json()
    r = client.post(f"/api/v1/businesses/{a}/subscriptions", json={
        "contact_business_id": _state["c1"]["id"],
        "product_id": _state["product"]["id"], "name": "MajlisB sub",
        "interval": "monthly", "unit_price_minor": 4000}, headers=H)
    assert r.status_code == 201, r.text
    _state["sub"] = r.json()
    db = SessionLocal()
    db.add(EmailSend(business_id=a, contact_business_id=_state["c1"]["id"],
                     to_email="one@builderb.example", subject="Hi",
                     status="sent", dedupe_key=f"b-send-{uuid.uuid4()}",
                     opened_count=2, clicked_count=1, reply_count=1,
                     sent_at=datetime.now(timezone.utc),
                     replied_at=datetime.now(timezone.utc)))
    db.add(Conversation(business_id=a,
                        contact_business_id=_state["c1"]["id"],
                        subject="Re: demo", classification="interested",
                        participant_email="one@builderb.example"))
    db.commit(); db.close()
    return _state


def a():
    return setup()["A"]


def make(name, steps, trigger="manual", status="draft", **extra):
    body = {"name": name, "status": status, "trigger_type": trigger,
            "steps": steps, **extra}
    r = client.post(f"/api/v1/businesses/{a()}/automations",
                    json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def enroll(auto_id, contact, deal_id=None):
    body = {"contact_business_id": contact["id"]}
    if deal_id:
        body["deal_id"] = deal_id
    r = client.post(f"/api/v1/businesses/{a()}/automations/{auto_id}/enroll",
                    json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def tags_of(contact):
    r = client.get(f"/api/v1/businesses/{a()}/contacts/{contact['id']}")
    return [t["name"] for t in r.json()["tags"]]


def validate(steps, trigger="manual", trigger_config=None, conditions=None,
             triggers=None, business=None):
    r = client.post(
        f"/api/v1/businesses/{business or a()}/automations/validate", json={
            "trigger_type": trigger, "trigger_config": trigger_config or {},
            "triggers": triggers,
            "conditions": conditions or {"match": "all", "conditions": []},
            "steps": steps}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def test_new_actions_won_lost_custom_email_end():
    s = setup()
    client.post(f"/api/v1/businesses/{a()}/email/accounts", json={
        "name": "B sender", "host": "mailpit", "port": 1025,
        "from_name": "B", "from_email": "b@builderb.example",
        "daily_limit": 50}, headers=H)
    custom = make("Custom email B", [{"type": "send_custom_email", "config": {
        "subject": "Hello {{first_name}}", "body_text": "Custom body B"}}])
    run = enroll(custom["id"], s["c2"])
    assert run["status"] == "completed", run
    db = SessionLocal()
    job = (db.query(EmailJob).filter_by(business_id=a(),
                                        job_type="automation_email")
           .order_by(EmailJob.created_at.desc()).first())
    payload = json.loads(job.payload)
    assert payload["subject"] == "Hello {{first_name}}"
    assert payload["body_text"] == "Custom body B"
    assert payload["template_id"] is None
    db.close()

    won = make("Won B", [{"type": "mark_deal_won", "config": {}}])
    run = enroll(won["id"], s["c1"], deal_id=s["deal"]["id"])
    assert run["status"] == "completed", run
    db = SessionLocal()
    deal = db.get(Deal, s["deal"]["id"])
    assert deal.status == "won" and deal.stage_id == s["stages"]["WonB"]
    db.close()

    r = client.post(f"/api/v1/businesses/{a()}/deals", json={
        "title": "Deal B2", "pipeline_id": s["pipeline"]["id"],
        "stage_id": s["stages"]["NewB"],
        "contact_business_id": s["c2"]["id"]}, headers=H)
    deal2 = r.json()
    lost = make("Lost B", [{"type": "mark_deal_lost", "config": {
        "exit_category": "price", "exit_note": "Too expensive"}}])
    run = enroll(lost["id"], s["c2"], deal_id=deal2["id"])
    assert run["status"] == "completed", run
    db = SessionLocal()
    deal = db.get(Deal, deal2["id"])
    assert deal.status == "lost" and deal.exit_category == "price"
    assert db.query(DealExit).filter_by(deal_id=deal2["id"],
                                        category="price").count() == 1
    db.close()

    end = make("End B", [
        {"type": "add_tag", "config": {"tag_name": "BeforeEndB"}},
        {"type": "end", "config": {}},
        {"type": "add_tag", "config": {"tag_name": "AfterEndB"}}])
    run = enroll(end["id"], s["c3"])
    assert run["status"] == "completed"
    assert "BeforeEndB" in tags_of(s["c3"])
    assert "AfterEndB" not in tags_of(s["c3"])


def test_condition_fields_and_groups():
    s = setup()
    db = SessionLocal()
    ctx = {"contact_business_id": s["c1"]["id"], "deal_id": s["deal"]["id"]}

    def ev(rows, match="all", groups=None):
        return auto.evaluate_conditions(db, a(), ctx, {
            "match": match, "conditions": rows, "groups": groups or []})

    assert ev([{"field": "tag", "op": "eq", "value": "VIPB"}])
    assert ev([{"field": "list", "op": "eq", "value": "ListB"}])
    assert ev([{"field": "lifecycle_stage", "op": "eq", "value": "customer"}])
    assert ev([{"field": "score", "op": "gte", "value": 50}])
    assert ev([{"field": "custom.size_b", "op": "gt", "value": 100}])
    # Deal was marked won in the previous test; stage/value still readable
    # via explicit deal context.
    assert ev([{"field": "deal_stage", "op": "eq", "value": "WonB"}])
    assert ev([{"field": "deal_value_minor", "op": "gte", "value": 48000}])
    assert ev([{"field": "subscription_status", "op": "eq", "value": "active"}])
    assert ev([{"field": "email_activity", "op": "eq", "value": "clicked"}])
    assert ev([{"field": "email_opened_count", "op": "gte", "value": 2}])
    assert ev([{"field": "reply_classification", "op": "eq",
                "value": "interested"}])
    assert ev([{"field": "product_owned", "op": "eq", "value": "MajlisB"}])
    assert not ev([{"field": "product_owned", "op": "eq", "value": "NopeB"}])
    # Nested AND/OR groups: score>=50 AND (tag Nope OR lifecycle customer)
    assert ev([{"field": "lead_score", "op": "gte", "value": 50}],
              groups=[{"match": "any", "conditions": [
                  {"field": "tag", "op": "eq", "value": "NopeB"},
                  {"field": "lifecycle_stage", "op": "eq",
                   "value": "customer"}]}])
    assert not ev([{"field": "lead_score", "op": "gte", "value": 50}],
                  groups=[{"match": "any", "conditions": [
                      {"field": "tag", "op": "eq", "value": "NopeB"},
                      {"field": "lifecycle_stage", "op": "eq",
                       "value": "lead"}]}])
    # Group-as-row form also evaluates.
    assert auto.evaluate_conditions(db, a(), ctx, {
        "match": "any", "conditions": [
            {"field": "lead_score", "op": "lt", "value": 10},
            {"match": "all", "conditions": [
                {"field": "tag", "op": "eq", "value": "VIPB"}]}]})
    db.close()


def test_wait_event_resume_and_timeout():
    s = setup()
    wait_auto = make("Wait reply B", [
        {"type": "wait", "config": {
            "mode": "event", "event": "reply", "timeout_days": 2,
            "event_steps": [{"type": "add_tag",
                             "config": {"tag_name": "RepliedB"}}],
            "timeout_steps": [{"type": "add_tag",
                               "config": {"tag_name": "TimedOutB"}}]}},
        {"type": "add_tag", "config": {"tag_name": "AfterWaitB"}}])
    run = enroll(wait_auto["id"], s["c3"])
    assert run["status"] == "waiting", run
    db = SessionLocal()
    enrollment = (db.query(AutomationEnrollment)
                  .filter_by(automation_id=wait_auto["id"],
                             contact_business_id=s["c3"]["id"]).first())
    assert enrollment.status == "waiting" and enrollment.due_at is not None
    wait = json.loads(enrollment.context)["_wait"]
    assert wait["mode"] == "event" and wait["event"] == "reply_received"
    # A reply for a different contact does not resume this enrollment.
    auto.emit_event(db, a(), "reply_received",
                    {"contact_business_id": s["c4"]["id"],
                     "classification": "interested"},
                    event_key=f"b-reply-other-{uuid.uuid4()}")
    db.commit()
    assert "RepliedB" not in tags_of(s["c3"])
    auto.emit_event(db, a(), "reply_received",
                    {"contact_business_id": s["c3"]["id"],
                     "classification": "interested"},
                    event_key=f"b-reply-{uuid.uuid4()}")
    db.commit(); db.close()
    assert "RepliedB" in tags_of(s["c3"])
    assert "AfterWaitB" in tags_of(s["c3"])
    assert "TimedOutB" not in tags_of(s["c3"])

    # Timeout branch: enroll c4, force due, process-due.
    run = enroll(wait_auto["id"], s["c4"])
    assert run["status"] == "waiting"
    db = SessionLocal()
    enrollment = (db.query(AutomationEnrollment)
                  .filter_by(automation_id=wait_auto["id"],
                             contact_business_id=s["c4"]["id"],
                             status="waiting").first())
    enrollment.due_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db.commit(); db.close()
    r = client.post(f"/api/v1/businesses/{a()}/automations/process-due",
                    headers=H)
    assert r.status_code == 200, r.text
    assert "TimedOutB" in tags_of(s["c4"])
    assert "AfterWaitB" in tags_of(s["c4"])
    assert "RepliedB" not in tags_of(s["c4"])

    # Wait-for-tag with tag filter; wait-until future/past.
    tag_wait = make("Wait tag B", [
        {"type": "wait", "config": {
            "mode": "event", "event": "tag", "tag_name": "VIPB",
            "timeout_days": 1,
            "event_steps": [{"type": "add_tag",
                             "config": {"tag_name": "GotVipB"}}],
            "timeout_steps": []}}])
    assert enroll(tag_wait["id"], s["c2"])["status"] == "waiting"
    db = SessionLocal()
    auto.emit_event(db, a(), "tag_added",
                    {"contact_business_id": s["c2"]["id"],
                     "tag_id": "some-other-tag", "tag_name": "OtherB"},
                    event_key=f"b-tag-other-{uuid.uuid4()}")
    db.commit(); db.close()
    assert "GotVipB" not in tags_of(s["c2"])
    db = SessionLocal()
    auto.emit_event(db, a(), "tag_added",
                    {"contact_business_id": s["c2"]["id"],
                     "tag_id": s["tag"]["id"], "tag_name": "VIPB"},
                    event_key=f"b-tag-{uuid.uuid4()}")
    db.commit(); db.close()
    assert "GotVipB" in tags_of(s["c2"])

    future = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    until_auto = make("Wait until B", [
        {"type": "wait", "config": {"mode": "until", "until": future}},
        {"type": "add_tag", "config": {"tag_name": "UntilDoneB"}}])
    assert enroll(until_auto["id"], s["c2"])["status"] == "waiting"
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    past_auto = make("Wait until past B", [
        {"type": "wait", "config": {"mode": "until", "until": past}},
        {"type": "add_tag", "config": {"tag_name": "PastUntilB"}}])
    assert enroll(past_auto["id"], s["c2"])["status"] == "completed"
    assert "PastUntilB" in tags_of(s["c2"])


def test_goal_exit_checked_before_every_step():
    s = setup()
    goal_auto = make("Goal B", [
        {"type": "add_tag", "config": {"tag_name": "GoalHitB"}},
        {"type": "add_tag", "config": {"tag_name": "ShouldNotRunB"}},
        {"type": "goal", "config": {"conditions": {
            "match": "all", "conditions": [
                {"field": "tag", "op": "eq", "value": "GoalHitB"}]}}}])
    run = enroll(goal_auto["id"], s["c4"])
    assert run["status"] == "goal_met", run
    assert "GoalHitB" in tags_of(s["c4"])
    assert "ShouldNotRunB" not in tags_of(s["c4"])
    db = SessionLocal()
    enrollment = (db.query(AutomationEnrollment)
                  .filter_by(automation_id=goal_auto["id"]).first())
    assert enrollment.status == "completed"
    assert json.loads(enrollment.context)["_exit_reason"] == "goal_met"
    db.close()
    # Stats surface goal_met.
    got = client.get(
        f"/api/v1/businesses/{a()}/automations/{goal_auto['id']}").json()
    assert got["stats"]["goal_met"] == 1


def test_multi_trigger_any_of_and_backward_compat():
    s = setup()
    triggers = [
        {"trigger_type": "tag_added",
         "trigger_config": {"tag_id": s["tag"]["id"], "tag_name": "VIPB"}},
        {"trigger_type": "form_submitted",
         "trigger_config": {"form_id": s["form"]["id"],
                            "form_name": "FormB"}},
        {"trigger_type": "reply_received",
         "trigger_config": {"classification": "interested"}},
    ]
    multi = make("Multi B",
                 [{"type": "add_tag", "config": {"tag_name": "MultiHitB"}}],
                 trigger="tag_added", status="active", triggers=triggers)
    assert multi["trigger_type"] == "tag_added"  # primary = first
    assert "triggers" not in multi["trigger_config"]
    assert [t["trigger_type"] for t in multi["triggers"]] == [
        "tag_added", "form_submitted", "reply_received"]
    # Secondary trigger fires (form), with config picker match.
    db = SessionLocal()
    auto.emit_event(db, a(), "form_submitted",
                    {"contact_business_id": s["c2"]["id"],
                     "form_id": "wrong-form"},
                    event_key=f"b-form-wrong-{uuid.uuid4()}")
    db.commit(); db.close()
    assert "MultiHitB" not in tags_of(s["c2"])
    db = SessionLocal()
    auto.emit_event(db, a(), "form_submitted",
                    {"contact_business_id": s["c2"]["id"],
                     "form_id": s["form"]["id"]},
                    event_key=f"b-form-{uuid.uuid4()}")
    db.commit(); db.close()
    assert "MultiHitB" in tags_of(s["c2"])
    # Third trigger with classification filter.
    db = SessionLocal()
    auto.emit_event(db, a(), "reply_received",
                    {"contact_business_id": s["c3"]["id"],
                     "classification": "question"},
                    event_key=f"b-reply-q-{uuid.uuid4()}")
    db.commit(); db.close()
    assert "MultiHitB" not in tags_of(s["c3"])
    db = SessionLocal()
    auto.emit_event(db, a(), "reply_received",
                    {"contact_business_id": s["c3"]["id"],
                     "classification": "interested"},
                    event_key=f"b-reply-i-{uuid.uuid4()}")
    db.commit(); db.close()
    assert "MultiHitB" in tags_of(s["c3"])
    # Status-only PATCH preserves the trigger list.
    r = client.patch(f"/api/v1/businesses/{a()}/automations/{multi['id']}",
                     json={"status": "paused"}, headers=H)
    assert r.status_code == 200 and len(r.json()["triggers"]) == 3
    client.patch(f"/api/v1/businesses/{a()}/automations/{multi['id']}",
                 json={"status": "active"}, headers=H)
    # Legacy single-trigger payload still works and serializes one trigger.
    legacy = make("Legacy B", [{"type": "notify", "config": {
        "target": "owner", "title": "Legacy"}}],
        trigger="tag_added", status="active",
        trigger_config={"tag_id": s["tag"]["id"]})
    assert legacy["triggers"] == [{"trigger_type": "tag_added",
                                   "trigger_config": {"tag_id": s["tag"]["id"]}}]
    # Webhook as a secondary trigger: secret issued + endpoint accepts.
    hook = make("Multi hook B",
                [{"type": "add_tag", "config": {"tag_name": "HookMultiB"}}],
                trigger="manual", status="active",
                triggers=[{"trigger_type": "manual", "trigger_config": {}},
                          {"trigger_type": "webhook", "trigger_config": {}}])
    assert hook["webhook_secret"]
    r = client.post(f"/api/v1/public/automations/{hook['id']}/webhook",
                    json={"email": "two@builderb.example"},
                    headers={"X-Automation-Secret": hook["webhook_secret"],
                             "Idempotency-Key": "b-hook-1"})
    assert r.status_code == 201, r.text
    assert "HookMultiB" in tags_of(s["c2"])


def test_validation_unreachable_empty_loop_missing_refs():
    s = setup()
    out = validate([
        {"type": "end", "config": {}},
        {"type": "add_tag", "config": {"tag_name": "VIPB"}}])
    assert out["valid"] is False
    assert out["errors"][0]["step_path"] == [1]
    assert "Unreachable" in out["errors"][0]["message"]

    out = validate([{"type": "branch", "config": {
        "conditions": {"match": "all", "conditions": [
            {"field": "lead_score", "op": "gte", "value": 1}]},
        "then_steps": [], "else_steps": []}}])
    assert any("Empty branch" in e["message"] for e in out["errors"])

    # Self-trigger loop blocks publish (draft autosave still allowed).
    out = validate([{"type": "add_tag", "config": {"tag_name": "VIPB"}}],
                   trigger="tag_added", trigger_config={"tag_name": "VIPB"})
    assert any("Loop" in e["message"] for e in out["errors"])
    r = client.post(f"/api/v1/businesses/{a()}/automations", json={
        "name": "Loop draft B", "status": "draft", "trigger_type": "tag_added",
        "trigger_config": {"tag_name": "VIPB"},
        "steps": [{"type": "add_tag", "config": {"tag_name": "VIPB"}}]},
        headers=H)
    assert r.status_code == 201, r.text
    r = client.patch(
        f"/api/v1/businesses/{a()}/automations/{r.json()['id']}",
        json={"status": "active"}, headers=H)
    assert r.status_code == 422 and "Loop" in r.text

    out = validate([
        {"type": "send_custom_email", "config": {"subject": "Only subject"}},
        {"type": "mark_deal_lost", "config": {}},
        {"type": "goal", "config": {"conditions": {
            "match": "all", "conditions": []}}},
        {"type": "wait", "config": {"mode": "event", "event": "reply",
                                    "timeout_days": 0}},
        {"type": "wait", "config": {"mode": "until",
                                    "until": "2020-01-01T00:00:00Z"}},
    ], conditions={"match": "all", "conditions": [
        {"field": "tag", "op": "eq", "value": "GhostTagB"},
        {"field": "custom.ghost_b", "op": "eq", "value": 1},
        {"field": "product_owned", "op": "eq", "value": "GhostProductB"},
        {"field": "subscription_status", "op": "eq", "value": "bogus"},
    ]}, triggers=[{"trigger_type": "form_submitted",
                   "trigger_config": {"form_id": "ghost-form"}}])
    messages = " | ".join(e["message"] for e in out["errors"])
    for needle in ("custom email body", "exit reason", "goal condition",
                   "timeout", "in the past", "GhostTagB", "ghost_b",
                   "GhostProductB", "subscription status", "Trigger form"):
        assert needle.lower() in messages.lower(), (needle, messages)
    pinned = {e["step_path"][0] for e in out["errors"] if e["step_path"]}
    assert pinned == {0, 1, 2, 3, 4}

    # A fully valid Phase B automation publishes.
    ok = make("Valid B", [
        {"type": "wait", "config": {
            "mode": "event", "event": "open", "timeout_days": 3,
            "event_steps": [{"type": "add_tag",
                             "config": {"tag_name": "OpenedB"}}],
            "timeout_steps": [{"type": "send_custom_email", "config": {
                "subject": "Still there?", "body_text": "Bump"}}]}},
        {"type": "goal", "config": {"conditions": {
            "match": "any", "conditions": [
                {"field": "product_owned", "op": "eq", "value": "MajlisB"}],
            "groups": [{"match": "all", "conditions": [
                {"field": "tag", "op": "eq", "value": "VIPB"}]}]}}},
        {"type": "end", "config": {}}],
        trigger="form_submitted", status="active",
        trigger_config={"form_id": s["form"]["id"]})
    assert ok["status"] == "active"


def test_round_trip_steps_and_triggers_preserved():
    s = setup()
    steps = [
        {"type": "branch", "config": {
            "conditions": {"match": "all", "conditions": [
                {"field": "lead_score", "op": "gte", "value": 50}],
                "groups": [{"match": "any", "conditions": [
                    {"field": "tag", "op": "eq", "value": "VIPB"}]}]},
            "then_steps": [{"type": "wait", "config": {
                "mode": "event", "event": "click", "timeout_days": 2,
                "timeout_hours": 3, "future_key": {"x": 1},
                "event_steps": [{"type": "mark_deal_won", "config": {}}],
                "timeout_steps": [{"type": "mark_deal_lost", "config": {
                    "exit_category": "timing"}}]}}],
            "else_steps": [{"type": "send_custom_email", "config": {
                "subject": "Hi", "body_text": "Body"}}]}},
        {"type": "goal", "config": {"conditions": {
            "match": "all", "conditions": [
                {"field": "subscription_status", "op": "eq",
                 "value": "active"}]}}},
        {"type": "end", "config": {}}]
    created = make("Round trip B", steps, trigger="tag_added",
                   triggers=[
                       {"trigger_type": "tag_added",
                        "trigger_config": {"tag_name": "VIPB"}},
                       {"trigger_type": "manual", "trigger_config": {}}])
    got = client.get(
        f"/api/v1/businesses/{a()}/automations/{created['id']}").json()
    assert got["steps"] == steps
    assert [t["trigger_type"] for t in got["triggers"]] == [
        "tag_added", "manual"]


def test_permissions_and_business_isolation():
    s = setup()
    mine = make("Isolated B", [{"type": "end", "config": {}}])
    r = client.get(f"/api/v1/businesses/{s['B']}/automations/{mine['id']}")
    assert r.status_code == 404
    # References from business A do not validate in business B.
    out = validate([{"type": "branch", "config": {
        "conditions": {"match": "all", "conditions": [
            {"field": "tag", "op": "eq", "value": "VIPB"}]},
        "then_steps": [{"type": "end", "config": {}}], "else_steps": []}}],
        business=s["B"])
    assert out["valid"] is False
    # Viewer cannot validate/create (automations.view/edit required).
    db = SessionLocal()
    db.add(ActionToken(kind="invite", email="viewer-b@test.hu",
                       token_hash=hash_token("known-invite-token-b"),
                       business_id=a(), role="viewer",
                       expires_at=datetime.now(timezone.utc)
                       + timedelta(days=1)))
    db.commit(); db.close()
    c2 = TestClient(app)
    r = c2.post("/api/v1/auth/invite/accept", json={
        "token": "known-invite-token-b", "name": "ViewerB",
        "password": "Password123!"})
    assert r.status_code == 200, r.text
    assert c2.post(f"/api/v1/businesses/{a()}/automations/validate", json={
        "trigger_type": "manual", "steps": []}, headers=H).status_code == 403
    assert c2.post(f"/api/v1/businesses/{a()}/automations", json={
        "name": "Nope", "trigger_type": "manual", "steps": []},
        headers=H).status_code == 403
