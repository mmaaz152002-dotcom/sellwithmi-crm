"""Professional campaign wizard backend: audience builder, paced sending
engine (caps, pause/resume/cancel, edit pace, suppression, idempotency,
snapshot vs dynamic), review/report and permissions."""
import os, tempfile
os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.campaign_service import (cap_for_day_index, compute_batches,
                                  compute_schedule, normalize_plan,
                                  pace_cap_today, schedule_summary)
from app.db import Base, SessionLocal, engine
from app.email_service import process_campaign_job
from app.main import app
from app.models import (CampaignRecipient, EmailCampaign, EmailJob, EmailSend,
                        Notification, Suppression)
import app.routers.email as email_router

Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}
SENT = []
BUDAPEST = ZoneInfo("Europe/Budapest")
MONDAY = "2027-01-04"  # a Monday


def fake_sender(account, msg):
    SENT.append(msg["To"])
    return msg["Message-ID"]


def at(day, hour=10, minute=0):
    return datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}:00") \
        .replace(tzinfo=BUDAPEST).astimezone(timezone.utc)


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
    r = client.post("/api/v1/businesses", json={"name": "Paced Campaigns"},
                    headers=H)
    assert r.status_code == 201, r.text
    _state["B"] = r.json()["id"]
    r = client.post(f"/api/v1/businesses/{_state['B']}/email/accounts", json={
        "name": "Paced sender", "host": "mailpit", "port": 1025,
        "from_name": "Paced", "from_email": "paced@paced.example",
        "daily_limit": 100000}, headers=H)
    assert r.status_code == 201, r.text
    _state["acc"] = r.json()
    return _state


def biz():
    return setup()["B"]


def contact(email, lifecycle="lead", status="subscribed", tags=None, lists=None):
    r = client.post(f"/api/v1/businesses/{biz()}/contacts", json={
        "first_name": email.split("@")[0], "email": email,
        "lifecycle_stage": lifecycle, "email_status": status,
        "tag_ids": tags or [], "list_ids": lists or []}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def make_campaign(name, audience=None, account=None, **kw):
    body = {"name": name,
            "sending_account_id": (account or setup()["acc"])["id"],
            "subject": f"Subject {name}",
            "body_html": "<p>Hello {{first_name}}</p>"
                         "<a href='https://paced.example/x'>Go</a>",
            "body_text": "Hello",
            "audience": audience or {"include": {"all_subscribed": True}}}
    body.update(kw)
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns",
                    json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def launch(campaign_id):
    r = client.post(
        f"/api/v1/businesses/{biz()}/email/campaigns/{campaign_id}/send",
        headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def run_job(campaign_id, when):
    db = SessionLocal()
    try:
        job = db.query(EmailJob).filter_by(
            dedupe_key=f"job:campaign:{campaign_id}").first()
        assert job
        job.status = "pending"
        result = process_campaign_job(db, job, sender=fake_sender, at=when)
        db.commit()
        return result
    finally:
        db.close()


def recipients(campaign_id):
    db = SessionLocal()
    try:
        return [(r.email, r.status, r.scheduled_for) for r in
                db.query(CampaignRecipient)
                .filter_by(campaign_id=campaign_id)
                .order_by(CampaignRecipient.position).all()]
    finally:
        db.close()


# ---------------- pure pace computation ----------------
def test_pace_20k_at_1k_is_20_sending_days():
    plan = normalize_plan({"send_mode": "paced", "pace_per_day": 1000,
                           "pace_start_date": MONDAY, "pace_time": "09:00",
                           "pace_timezone": "Europe/Budapest"})
    summary = schedule_summary(20000, plan, at=at("2027-01-01", 8))
    assert summary["sending_days"] == 20
    assert summary["finish_date"] == "2027-01-23"  # 20 calendar days incl. start
    assert all(b["count"] == 1000 for b in summary["batches"])


def test_pace_weekdays_only_finish_date():
    plan = normalize_plan({"send_mode": "paced", "pace_per_day": 1000,
                           "pace_start_date": MONDAY, "pace_time": "09:00",
                           "pace_timezone": "Europe/Budapest",
                           "pace_weekdays_only": True})
    summary = schedule_summary(20000, plan, at=at("2027-01-01", 8))
    assert summary["sending_days"] == 20
    # 20 weekdays from Mon Jan 4 = Fri Jan 29.
    assert summary["finish_date"] == "2027-01-29"
    assert all(datetime.fromisoformat(b["date"]).weekday() < 5
               for b in summary["batches"])


def test_pace_timezone_and_dst_wall_time():
    # DST starts Sun 2027-03-28 in Europe/Budapest (02:00 -> 03:00).
    plan = normalize_plan({"send_mode": "paced", "pace_per_day": 1,
                           "pace_start_date": "2027-03-26", "pace_time": "09:00",
                           "pace_timezone": "Europe/Budapest"})
    times = compute_schedule(4, plan, at=at("2027-03-01", 8))
    local = [t.astimezone(BUDAPEST) for t in times]
    assert [t.hour for t in local] == [9, 9, 9, 9]  # wall time preserved
    offsets = [t.utcoffset() for t in local]
    assert offsets[0] == timedelta(hours=1)   # CET before DST
    assert offsets[-1] == timedelta(hours=2)  # CEST after


def test_pace_spread_and_burst():
    base = {"send_mode": "paced", "pace_per_day": 4, "pace_start_date": MONDAY,
            "pace_time": "09:00", "pace_timezone": "Europe/Budapest"}
    burst = compute_schedule(4, normalize_plan(base), at=at("2027-01-01", 8))
    assert len({t for t in burst}) == 1
    spread = compute_schedule(4, normalize_plan({**base, "pace_spread_hours": 4}),
                              at=at("2027-01-01", 8))
    local = [t.astimezone(BUDAPEST) for t in spread]
    assert [t.hour for t in local] == [9, 10, 11, 12]


def test_pace_ramp_amount_percent_and_cap():
    plan = normalize_plan({"send_mode": "paced", "pace_per_day": 100,
                           "pace_ramp_amount": 50, "pace_start_date": MONDAY})
    assert [cap_for_day_index(plan, i) for i in range(3)] == [100, 150, 200]
    plan = normalize_plan({"send_mode": "paced", "pace_per_day": 100,
                           "pace_ramp_percent": 100, "pace_cap": 250,
                           "pace_start_date": MONDAY})
    assert [cap_for_day_index(plan, i) for i in range(4)] == [100, 200, 250, 250]
    batches = compute_batches(1000, plan, at=at("2027-01-01", 8))
    assert [b["count"] for b in batches] == [100, 200, 250, 250, 200]
    assert pace_cap_today(plan, at(MONDAY)) == 100
    assert pace_cap_today(plan, at("2027-01-05")) == 200


def test_pace_account_cap_lower_wins_in_estimate():
    plan = normalize_plan({"send_mode": "paced", "pace_per_day": 1000,
                           "pace_start_date": MONDAY})
    summary = schedule_summary(2000, plan, at=at("2027-01-01", 8),
                               account_cap_for_date=lambda d, i: 500)
    assert summary["sending_days"] == 4
    assert all(b["effective_cap"] == 500 for b in summary["batches"])


# ---------------- audience builder ----------------
def test_audience_builder_breakdown_dedupe_exclusions():
    setup()
    tag = client.post(f"/api/v1/businesses/{biz()}/tags",
                      json={"name": "Paced VIP"}, headers=H).json()
    lst = client.post(f"/api/v1/businesses/{biz()}/lists",
                      json={"name": "Paced list"}, headers=H).json()
    excl = client.post(f"/api/v1/businesses/{biz()}/tags",
                       json={"name": "Paced exclude"}, headers=H).json()
    contact("a1@paced.example", tags=[tag["id"]], lists=[lst["id"]])
    contact("a2@paced.example", tags=[tag["id"]])
    contact("a3@paced.example", lists=[lst["id"]], lifecycle="customer")
    contact("a4@paced.example", tags=[tag["id"], excl["id"]])
    contact("a5@paced.example", tags=[tag["id"]], status="unsubscribed")
    contact("a6@paced.example", tags=[tag["id"]])
    client.post(f"/api/v1/businesses/{biz()}/email/suppressions",
                json={"email": "a6@paced.example", "reason": "manual"}, headers=H)
    _state["tag"], _state["list"], _state["excl"] = tag, lst, excl
    audience = {"include": {"tag_ids": [tag["id"]], "list_ids": [lst["id"]]},
                "exclude": {"tag_ids": [excl["id"]]}}
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/audience-preview",
                    json={"audience": audience}, headers=H)
    assert r.status_code == 200, r.text
    b = r.json()["breakdown"]
    # union a1..a6 = 6 (a1 in both sources -> 1 duplicate removed)
    assert b["matched"] == 6 and b["duplicates_removed"] == 1
    assert b["excluded_by_rules"] == 1       # a4
    assert b["unsubscribed"] == 1            # a5
    assert b["suppressed"] == 1              # a6
    assert b["final"] == 3                   # a1, a2, a3
    # Lifecycle filter narrows further.
    audience["include"]["lifecycle_stages"] = ["customer"]
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/audience-preview",
                    json={"audience": audience}, headers=H)
    assert r.json()["count"] == 1
    # Cross-business / unknown refs are rejected, never silently ignored.
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/audience-preview",
                    json={"audience": {"include": {"tag_ids": ["nope"]}}},
                    headers=H)
    assert r.status_code == 422


def test_audience_segment_and_custom_filter():
    setup()
    field = client.post(f"/api/v1/businesses/{biz()}/custom-fields", json={
        "key": "paced_tier", "label": "Tier", "field_type": "text"},
        headers=H)
    assert field.status_code == 201, field.text
    c = contact("cf1@paced.example", tags=[_state["tag"]["id"]])
    r = client.patch(f"/api/v1/businesses/{biz()}/contacts/{c['id']}", json={
        "custom_fields": {"paced_tier": "gold"}}, headers=H)
    assert r.status_code == 200, r.text
    segment = client.post(f"/api/v1/businesses/{biz()}/segments", json={
        "name": "Paced leads",
        "rules": {"match": "all", "conditions": [
            {"field": "lifecycle_stage", "op": "eq", "value": "lead"}]}},
        headers=H)
    assert segment.status_code == 201, segment.text
    audience = {"include": {
        "segment_ids": [segment.json()["id"]],
        "custom_filter": {"match": "all", "conditions": [
            {"field": "custom:paced_tier", "op": "eq", "value": "gold"}]}}}
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/audience-preview",
                    json={"audience": audience}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 1
    assert r.json()["sample"][0]["email"] == "cf1@paced.example"


# ---------------- paced engine ----------------
def test_paced_launch_snapshot_and_daily_batches():
    setup()
    for i in range(5):
        contact(f"p{i}@paced.example", tags=[_state["tag"]["id"]])
    campaign = make_campaign(
        "Paced five",
        audience={"include": {"tag_ids": [_state["tag"]["id"]]},
                  "exclude": {"tag_ids": [_state["excl"]["id"]]}},
        send_mode="paced", pace_per_day=2, pace_start_date=MONDAY,
        pace_time="09:00", pace_timezone="Europe/Budapest",
        pace_weekdays_only=True)
    launched = launch(campaign["id"])
    # a1,a2,cf1,p0..p4 = 8 (a4 excluded, a5 unsub, a6 suppressed)
    assert launched["queued_recipients"] == 8
    assert launched["status"] == "scheduled"
    assert launched["progress"]["remaining"] == 8
    assert launched["schedule"]["sending_days"] == 4
    rows = recipients(campaign["id"])
    days = [r[2].astimezone(BUDAPEST).date().isoformat() for r in rows]
    assert days == [MONDAY, MONDAY, "2027-01-05", "2027-01-05",
                    "2027-01-06", "2027-01-06", "2027-01-07", "2027-01-07"]
    SENT.clear()
    result = run_job(campaign["id"], at(MONDAY, 10))
    assert result["sent"] == 2 and len(SENT) == 2
    # Same day again: nothing more is due, pace cap holds.
    result = run_job(campaign["id"], at(MONDAY, 18))
    assert result["sent"] == 0
    _state["paced_campaign"] = campaign
    detail = client.get(
        f"/api/v1/businesses/{biz()}/email/campaigns/{campaign['id']}").json()
    assert detail["status"] == "sending"
    assert detail["progress"]["sent"] == 2
    assert detail["progress"]["next_batch_at"] is not None
    assert detail["progress"]["eta_finish_at"] is not None


def test_pause_resume_edit_pace_cancel_and_completion():
    campaign = _state["paced_campaign"]
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/"
                    f"{campaign['id']}/pause", headers=H)
    assert r.json()["status"] == "paused"
    SENT.clear()
    assert run_job(campaign["id"], at("2027-01-05", 10))["skipped"] == "paused"
    assert SENT == []
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/"
                    f"{campaign['id']}/resume", headers=H)
    assert r.status_code == 200, r.text
    # Edit pace: 3/day starting today (Tue) -> remaining 6 over Tue/Wed,
    # but 2 already sent Monday do not count against Tuesday.
    r = client.patch(f"/api/v1/businesses/{biz()}/email/campaigns/"
                     f"{campaign['id']}/pace", json={
                         "send_mode": "paced", "pace_per_day": 3,
                         "pace_start_date": "2027-01-05", "pace_time": "09:00",
                         "pace_timezone": "Europe/Budapest",
                         "pace_weekdays_only": True}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["rescheduled"] == 6
    pending_days = [row[2].astimezone(BUDAPEST).date().isoformat()
                    for row in recipients(campaign["id"])
                    if row[1] == "pending"]
    assert pending_days == ["2027-01-05"] * 3 + ["2027-01-06"] * 3
    SENT.clear()
    assert run_job(campaign["id"], at("2027-01-05", 12))["sent"] == 3
    assert run_job(campaign["id"], at("2027-01-06", 12))["sent"] == 3
    detail = client.get(
        f"/api/v1/businesses/{biz()}/email/campaigns/{campaign['id']}").json()
    assert detail["status"] == "sent" and detail["completed_at"]
    db = SessionLocal()
    assert db.query(Notification).filter_by(
        dedupe_key=f"campaign_completed:{campaign['id']}").first()
    db.close()
    # Cancel remaining on a fresh campaign.
    c2 = make_campaign("Cancel me", send_mode="paced", pace_per_day=1,
                       pace_start_date=MONDAY,
                       audience={"include": {"tag_ids": [_state["tag"]["id"]]},
                                 "exclude": {"tag_ids": [_state["excl"]["id"]]}})
    launch(c2["id"])
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/{c2['id']}/cancel",
                    headers=H)
    assert r.json()["status"] == "cancelled"
    assert r.json()["cancelled_recipients"] >= 8
    assert all(row[1] == "cancelled" for row in recipients(c2["id"]))


def test_account_cap_and_warmup_defer_never_exceed():
    setup()
    r = client.post(f"/api/v1/businesses/{biz()}/email/accounts", json={
        "name": "Capped", "host": "mailpit", "port": 1025,
        "from_name": "Capped", "from_email": "capped@paced.example",
        "daily_limit": 2}, headers=H)
    capped = r.json()
    lst = client.post(f"/api/v1/businesses/{biz()}/lists",
                      json={"name": "Cap list"}, headers=H).json()
    for i in range(5):
        contact(f"cap{i}@paced.example", lists=[lst["id"]])
    campaign = make_campaign(
        "Account capped", account=capped, send_mode="paced", pace_per_day=10,
        pace_start_date=MONDAY, pace_timezone="Europe/Budapest",
        audience={"include": {"list_ids": [lst["id"]]}})
    launched = launch(campaign["id"])
    # Account cap (2/day) is lower than pace (10/day) and wins in schedule.
    days = [row[2].astimezone(BUDAPEST).date().isoformat()
            for row in recipients(campaign["id"])]
    assert days == [MONDAY, MONDAY, "2027-01-05", "2027-01-05", "2027-01-06"]
    SENT.clear()
    assert run_job(campaign["id"], at(MONDAY, 10))["sent"] == 2
    # Force remaining due today: worker must defer, not exceed the cap.
    db = SessionLocal()
    for row in db.query(CampaignRecipient).filter_by(
            campaign_id=campaign["id"], status="pending").all():
        row.scheduled_for = at(MONDAY, 9)
    db.commit(); db.close()
    result = run_job(campaign["id"], at(MONDAY, 11))
    assert result["sent"] == 0 and result["deferred"] == 3
    assert all(row[2].astimezone(BUDAPEST).date().isoformat() == "2027-01-05"
               for row in recipients(campaign["id"]) if row[1] == "pending")
    # Warmup cap is honored in pace preview too.
    r = client.post(f"/api/v1/businesses/{biz()}/email/accounts", json={
        "name": "Warmup", "host": "mailpit", "port": 1025,
        "from_name": "Warm", "from_email": "warm@paced.example",
        "daily_limit": 1000, "warmup_enabled": True, "warmup_start_cap": 10,
        "warmup_daily_increment": 5}, headers=H)
    warm = r.json()
    assert warm["effective_daily_cap"] == 10
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/pace-preview",
                    json={"count": 100, "sending_account_id": warm["id"],
                          "send_mode": "paced", "pace_per_day": 1000,
                          "pace_start_date": MONDAY}, headers=H)
    assert r.json()["effective_per_day"] == 10
    assert 1 < r.json()["sending_days"] < 10  # warmup ramp raises the cap daily


def test_suppression_at_send_time_and_already_sent_exclusion():
    setup()
    lst = client.post(f"/api/v1/businesses/{biz()}/lists",
                      json={"name": "Suppress list"}, headers=H).json()
    contact("s1@paced.example", lists=[lst["id"]])
    contact("s2@paced.example", lists=[lst["id"]])
    campaign = make_campaign("Suppress later", send_mode="paced",
                             pace_per_day=10, pace_start_date=MONDAY,
                             audience={"include": {"list_ids": [lst["id"]]}})
    launch(campaign["id"])
    client.post(f"/api/v1/businesses/{biz()}/email/suppressions",
                json={"email": "s1@paced.example", "reason": "unsubscribe"},
                headers=H)
    SENT.clear()
    result = run_job(campaign["id"], at(MONDAY, 10))
    assert result["sent"] == 1 and result["skipped"] == 1
    assert SENT == ["s2@paced.example"]
    rows = {r[0]: r[1] for r in recipients(campaign["id"])}
    assert rows["s1@paced.example"] == "skipped_suppressed"
    # Already-sent exclusion: s2 got this campaign, so a follow-up excludes it.
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/audience-preview",
                    json={"audience": {"include": {"list_ids": [lst["id"]]},
                                       "exclude": {"already_sent_campaign_ids":
                                                   [campaign["id"]]}}},
                    headers=H)
    assert r.json()["breakdown"]["already_sent"] == 1
    assert r.json()["count"] == 0


def test_idempotent_launch_worker_restart_and_snapshot_vs_dynamic():
    setup()
    lst = client.post(f"/api/v1/businesses/{biz()}/lists",
                      json={"name": "Idempotent list"}, headers=H).json()
    contact("i1@paced.example", lists=[lst["id"]])
    contact("i2@paced.example", lists=[lst["id"]])
    campaign = make_campaign("Snapshot", send_mode="paced", pace_per_day=10,
                             pace_start_date=MONDAY,
                             audience={"include": {"list_ids": [lst["id"]]}})
    launch(campaign["id"])
    # Re-launch is rejected; recipients are not duplicated.
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/"
                    f"{campaign['id']}/send", headers=H)
    assert r.status_code == 409
    assert len(recipients(campaign["id"])) == 2
    # Snapshot: a contact joining after launch is NOT added.
    contact("i3@paced.example", lists=[lst["id"]])
    SENT.clear()
    assert run_job(campaign["id"], at(MONDAY, 10))["sent"] == 2
    assert "i3@paced.example" not in SENT
    # Worker restart replay: running the job again sends nothing twice.
    assert run_job(campaign["id"], at(MONDAY, 11))["sent"] == 0
    assert len(SENT) == 2
    # Stale claim recovery: claimed by a dead worker -> back to pending.
    dyn = make_campaign("Dynamic", send_mode="paced", pace_per_day=1,
                        pace_start_date=MONDAY, audience_mode="dynamic",
                        audience={"include": {"list_ids": [lst["id"]]}})
    launched = launch(dyn["id"])
    assert launched["queued_recipients"] == 3
    contact("i4@paced.example", lists=[lst["id"]])
    SENT.clear()
    result = run_job(dyn["id"], at(MONDAY, 10))
    assert result["sent"] == 1
    # Dynamic refresh added i4 to the queue during sending.
    emails = {r[0] for r in recipients(dyn["id"])}
    assert "i4@paced.example" in emails
    db = SessionLocal()
    stuck = db.query(CampaignRecipient).filter_by(
        campaign_id=dyn["id"], status="pending").first()
    stuck.status = "sending"
    stuck.claimed_at = at(MONDAY, 9) - timedelta(hours=2)
    stuck.scheduled_for = at("2027-01-05", 9)
    stuck_email = stuck.email
    db.commit(); db.close()
    run_job(dyn["id"], at("2027-01-05", 10))
    rows = {r[0]: r[1] for r in recipients(dyn["id"])}
    assert rows[stuck_email] == "sent"


def test_duplicate_archive_search_review_report_recipients(monkeypatch):
    setup()
    campaign = _state["paced_campaign"]
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/"
                    f"{campaign['id']}/duplicate", headers=H)
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["status"] == "draft" and copy["name"].endswith("(copy)")
    assert copy["progress"]["total"] == 0
    # Search + status filter + archive.
    found = client.get(f"/api/v1/businesses/{biz()}/email/campaigns",
                       params={"search": "paced five"}).json()
    assert any(c["id"] == campaign["id"] for c in found)
    sent_only = client.get(f"/api/v1/businesses/{biz()}/email/campaigns",
                           params={"status": "sent"}).json()
    assert all(c["status"] == "sent" for c in sent_only)
    client.post(f"/api/v1/businesses/{biz()}/email/campaigns/{copy['id']}/archive",
                headers=H)
    active = client.get(f"/api/v1/businesses/{biz()}/email/campaigns").json()
    assert all(c["id"] != copy["id"] for c in active)
    archived = client.get(f"/api/v1/businesses/{biz()}/email/campaigns",
                          params={"archived": True}).json()
    assert any(c["id"] == copy["id"] for c in archived)
    # Review checklist on the draft copy (test-send recorded via fake SMTP).
    monkeypatch.setattr(email_router, "send_smtp",
                        lambda account, msg: msg["Message-ID"])
    r = client.post(f"/api/v1/businesses/{biz()}/email/campaigns/{copy['id']}/test-send",
                    json={"to_email": "owner@test.hu"}, headers=H)
    assert r.status_code == 200, r.text
    review = client.get(
        f"/api/v1/businesses/{biz()}/email/campaigns/{copy['id']}/review").json()
    keys = {i["key"]: i for i in review["items"]}
    assert {"identity", "audience", "pace", "subject", "spam", "links",
            "images", "test", "dns"} <= set(keys)
    assert keys["test"]["status"] == "ok"
    assert review["ready"] is True
    # Report: funnel, per-day, recipients pagination.
    report = client.get(
        f"/api/v1/businesses/{biz()}/email/campaigns/{campaign['id']}/report").json()
    assert [f["stage"] for f in report["funnel"]] == [
        "Audience", "Sent", "Delivered", "Opened", "Clicked"]
    assert report["funnel"][1]["count"] == 8
    assert sum(d["sent"] for d in report["per_day"]) == 8
    page = client.get(
        f"/api/v1/businesses/{biz()}/email/campaigns/{campaign['id']}/recipients",
        params={"page": 1, "page_size": 25, "status": "sent"}).json()
    assert page["total"] == 8 and len(page["items"]) == 8
    # Click tracking records top link + device/client for the report.
    db = SessionLocal()
    send = db.query(EmailSend).filter_by(campaign_id=campaign["id"]).first()
    send_id = send.id
    db.close()
    from app.email_service import click_token
    token = click_token(send_id, "https://paced.example/x")
    r = client.get(f"/api/v1/public/email/click/{token}",
                   headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS) "
                                          "AppleWebKit Safari"},
                   follow_redirects=False)
    assert r.status_code == 302
    report = client.get(
        f"/api/v1/businesses/{biz()}/email/campaigns/{campaign['id']}/report").json()
    assert report["top_links"][0]["url"] == "https://paced.example/x"
    assert report["devices"][0]["device"] == "mobile"
    assert report["device_client_available"] is True


def test_campaign_permissions_and_isolation():
    setup()
    other = client.post("/api/v1/businesses", json={"name": "Paced Other"},
                        headers=H).json()
    campaign = _state["paced_campaign"]
    # Same campaign id under another business: 404, no data leak.
    assert client.get(f"/api/v1/businesses/{other['id']}/email/campaigns/"
                      f"{campaign['id']}").status_code == 404
    assert client.get(f"/api/v1/businesses/{other['id']}/email/campaigns/"
                      f"{campaign['id']}/report").status_code == 404
    assert client.post(f"/api/v1/businesses/{other['id']}/email/campaigns/"
                       f"{campaign['id']}/pause", headers=H).status_code == 404
    # Viewer (foundation fixture) has no email permissions.
    c2 = TestClient(app)
    r = c2.post("/api/v1/auth/login",
                json={"email": "viewer2@test.hu", "password": "Password123!"})
    if r.status_code != 200:
        return  # viewer fixture only exists in the full-suite run
    assert c2.get(f"/api/v1/businesses/{biz()}/email/campaigns").status_code in (403, 404)
    assert c2.post(f"/api/v1/businesses/{biz()}/email/campaigns",
                   json={"name": "Nope"}, headers=H).status_code in (403, 404)
    assert c2.post(f"/api/v1/businesses/{biz()}/email/campaigns/"
                   f"{campaign['id']}/send", headers=H).status_code in (403, 404)
