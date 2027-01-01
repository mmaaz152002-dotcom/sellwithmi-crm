#!/usr/bin/env python3
"""20k scalability load test (not part of the default pytest suite).

Seeds a throwaway database with bulk inserts, then measures p50/p95 of
the hot endpoints through the real FastAPI app (TestClient):

  contacts page / search / tag+lifecycle filter, companies page,
  deals list, pipeline board (per-stage page), inbox page + unread,
  dashboard (business + all), funnel, global search, campaign
  audience-count, and an automation emit_event burst.

Default seed (scale=1): 20,000 contacts across 3 businesses, 5,000
deals (+line items + stage history), 50,000 email sends, 50,000
conversations (+messages), 100,000 timeline events, plus companies,
tags/lists, payments/subscriptions/invoices for dashboard aggregates.

Database: LOAD_TEST_DATABASE_URL / --database-url if set (Postgres
recommended; the script drops and recreates all tables there, and
refuses non-SQLite URLs unless LOAD_TEST_ALLOW_RESET=1), otherwise a
temporary SQLite file. SQLite numbers are a caveat, not production
truth: LIKE search is a scan there, while Postgres uses the pg_trgm
GIN indexes from migration 0018 (created here too when on Postgres).

Usage:
  cd backend && .venv/bin/python ../scripts/load_test.py
  LOAD_TEST_DATABASE_URL=postgresql+psycopg://... LOAD_TEST_ALLOW_RESET=1 \
      .venv/bin/python ../scripts/load_test.py --json-out /tmp/load.json
"""
import argparse
import json
import logging
import os
import statistics
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--scale", type=float, default=1.0,
                    help="seed size multiplier (default 1 = full 20k seed)")
parser.add_argument("--iterations", type=int, default=15)
parser.add_argument("--database-url", default=os.environ.get("LOAD_TEST_DATABASE_URL", ""))
parser.add_argument("--json-out", default="")
parser.add_argument("--keep-db", action="store_true",
                    help="keep the temporary SQLite file and print its path")
args = parser.parse_args()

DB_URL = args.database_url
_tmp_db = None
if not DB_URL:
    # Repo-local temp dir: /tmp may be a small tmpfs that the full
    # 20k seed (hundreds of MB with indexes) overflows.
    _tmp_dir = os.path.join(os.path.dirname(__file__), "..", ".loadtest-tmp")
    os.makedirs(_tmp_dir, exist_ok=True)
    fd, _tmp_db = tempfile.mkstemp(prefix="crm-load-", suffix=".db", dir=_tmp_dir)
    os.close(fd)
    DB_URL = f"sqlite:///{_tmp_db}"
elif not DB_URL.startswith("sqlite") and os.environ.get("LOAD_TEST_ALLOW_RESET") != "1":
    sys.exit("Refusing to reset a non-SQLite database without "
             "LOAD_TEST_ALLOW_RESET=1 (this script drops all tables).")

os.environ["DATABASE_URL"] = DB_URL
os.environ.setdefault("SECRET_KEY", "load-test-secret-key-at-least-32-characters")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from sqlalchemy import insert, text  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app import models as m  # noqa: E402
from app.security import hash_password  # noqa: E402

logging.disable(logging.WARNING)
NOW = datetime.now(timezone.utc)
H = {"X-Requested-With": "XMLHttpRequest"}


def uid():
    return str(uuid.uuid4())


def bulk(db, model, rows, chunk=2000):
    for i in range(0, len(rows), chunk):
        db.execute(insert(model), rows[i:i + chunk])
    db.commit()


def seed(scale: float) -> dict:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    if engine.dialect.name == "postgresql":
        # Same trigram indexes migration 0018 creates.
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "backend",
                            "alembic", "versions", "0018_scalability.py")
        spec = importlib.util.spec_from_file_location("mig0018", path)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
            for name, table, expr in mig.TRIGRAM_INDEXES:
                conn.execute(text(
                    f"CREATE INDEX IF NOT EXISTS {name} ON {table} "
                    f"USING gin (({expr}) gin_trgm_ops)"))

    n_contacts = int(20_000 * scale)
    n_deals = int(5_000 * scale)
    n_sends = int(50_000 * scale)
    n_convs = int(50_000 * scale)
    n_timeline = int(100_000 * scale)
    db = SessionLocal()
    user_id = uid()
    bulk(db, m.User, [{"id": user_id, "email": "load@example.hu",
                       "name": "Load Owner",
                       "password_hash": hash_password("LoadTest123!"),
                       "is_active": True, "created_at": NOW}])
    businesses = []
    for i, name in enumerate(["Load Khutbif", "Load Sellwithmi", "Load Agency"]):
        bid = uid()
        businesses.append(bid)
        bulk(db, m.Business, [{"id": bid, "name": name, "slug": f"load-{i}",
                               "color": "#00B14F", "currency": "EUR",
                               "timezone": "Europe/Budapest", "status": "active",
                               "created_at": NOW}])
        bulk(db, m.Membership, [{"id": uid(), "user_id": user_id,
                                 "business_id": bid, "role": "owner",
                                 "created_at": NOW}])
    b0 = businesses[0]

    companies = []
    rows = []
    for i in range(900):
        cid = uid()
        companies.append(cid)
        rows.append({"id": cid, "business_id": businesses[i % 3],
                     "name": f"Load Company {i}", "domain": f"company{i}.example",
                     "created_at": NOW, "updated_at": NOW})
    bulk(db, m.Company, rows)

    tag_id, tag2_id, list_id = uid(), uid(), uid()
    bulk(db, m.Tag, [
        {"id": tag_id, "business_id": b0, "name": "LoadTag", "color": "#00B14F",
         "created_at": NOW},
        {"id": tag2_id, "business_id": b0, "name": "AutoTagged", "color": "#3B82F6",
         "created_at": NOW}])
    bulk(db, m.ContactList, [{"id": list_id, "business_id": b0, "name": "LoadList",
                              "created_at": NOW}])

    persons, cbs, cb_ids_by_business = [], [], {b: [] for b in businesses}
    for i in range(n_contacts):
        pid, cbid = uid(), uid()
        bid = businesses[i % 3]
        persons.append({"id": pid, "first_name": f"Contact{i}", "last_name": "Load",
                        "email": f"contact{i}@example.hu",
                        "phone": f"+3630{i:07d}", "city": "Budapest",
                        "country": "Hungary", "created_at": NOW, "updated_at": NOW})
        cbs.append({"id": cbid, "business_id": bid, "contact_id": pid,
                    "company_id": companies[i % len(companies)]
                    if businesses[i % 3] == businesses[(i % len(companies)) % 3] else None,
                    "lifecycle_stage": ["lead", "mql", "customer"][i % 3],
                    "lead_score": i % 100,
                    "email_status": "subscribed" if i % 10 else "unsubscribed",
                    "consent_status": "granted", "owner_user_id": user_id,
                    "source": "load_test",
                    "created_at": NOW - timedelta(days=i % 90),
                    "updated_at": NOW})
        cb_ids_by_business[bid].append(cbid)
    bulk(db, m.Contact, persons)
    bulk(db, m.ContactBusiness, cbs)
    bulk(db, m.ContactTag, [
        {"id": uid(), "business_id": b0, "contact_business_id": cbid,
         "tag_id": tag_id}
        for cbid in cb_ids_by_business[b0][::2]])
    bulk(db, m.ContactListMember, [
        {"id": uid(), "business_id": b0, "contact_business_id": cbid,
         "list_id": list_id}
        for cbid in cb_ids_by_business[b0][::3]])

    pipeline_id = uid()
    bulk(db, m.Pipeline, [{"id": pipeline_id, "business_id": b0, "name": "Load Pipe",
                           "is_default": True, "status": "active", "sort_order": 0,
                           "created_at": NOW, "updated_at": NOW}])
    stage_ids = []
    stage_rows = []
    for i, name in enumerate(["New", "Contacted", "Replied", "Interested",
                              "Demo", "Trial", "Won", "Lost"]):
        sid = uid()
        stage_ids.append(sid)
        stage_rows.append({"id": sid, "business_id": b0, "pipeline_id": pipeline_id,
                           "name": name, "color": "#9CA3AF", "sort_order": i,
                           "probability": 10 * (i + 1),
                           "is_won": name == "Won", "is_lost": name == "Lost",
                           "created_at": NOW})
    bulk(db, m.PipelineStage, stage_rows)

    deals, items, history = [], [], []
    b0_cbs = cb_ids_by_business[b0]
    for i in range(n_deals):
        did = uid()
        stage = stage_ids[i % len(stage_ids)]
        status = "won" if i % len(stage_ids) == 6 else \
            "lost" if i % len(stage_ids) == 7 else "open"
        deals.append({"id": did, "business_id": b0, "pipeline_id": pipeline_id,
                      "stage_id": stage,
                      "contact_business_id": b0_cbs[i % len(b0_cbs)],
                      "owner_user_id": user_id, "title": f"Load deal {i}",
                      "status": status, "currency": "EUR",
                      "probability": 10 + (i % 80), "source": "load_test",
                      "next_action_date": NOW + timedelta(days=(i % 30) - 5),
                      "stage_entered_at": NOW - timedelta(days=i % 20),
                      "won_at": NOW - timedelta(days=i % 30) if status == "won" else None,
                      "created_at": NOW - timedelta(days=i % 60),
                      "updated_at": NOW})
        items.append({"id": uid(), "business_id": b0, "deal_id": did,
                      "name": "Load plan", "quantity": 1,
                      "unit_price_minor": 4000 + (i % 50) * 100,
                      "currency": "EUR", "interval": "monthly",
                      "discount_percent": 0, "setup_fee_minor": 9900,
                      "trial_days": 0, "sort_order": 0, "created_at": NOW})
        history.append({"id": uid(), "business_id": b0, "deal_id": did,
                        "pipeline_id": pipeline_id, "from_stage_id": None,
                        "to_stage_id": stage_ids[0], "to_stage_name": "New",
                        "created_at": NOW - timedelta(days=(i % 60) + 2)})
        history.append({"id": uid(), "business_id": b0, "deal_id": did,
                        "pipeline_id": pipeline_id,
                        "from_stage_id": stage_ids[0], "to_stage_id": stage,
                        "from_stage_name": "New", "duration_seconds": 86400 * 3,
                        "created_at": NOW - timedelta(days=i % 30)})
    bulk(db, m.Deal, deals)
    bulk(db, m.DealLineItem, items)
    bulk(db, m.DealStageHistory, history)

    bulk(db, m.EmailSend, [
        {"id": uid(), "business_id": businesses[i % 3],
         "contact_business_id": cb_ids_by_business[businesses[i % 3]][
             i % len(cb_ids_by_business[businesses[i % 3]])],
         "to_email": f"contact{i % n_contacts}@example.hu",
         "subject": "Load campaign", "variant": "A", "status": "sent",
         "dedupe_key": f"load-send-{i}", "opened_count": i % 3,
         "clicked_count": 0, "reply_count": 0,
         "queued_at": NOW, "sent_at": NOW - timedelta(days=i % 30),
         "created_at": NOW}
        for i in range(n_sends)])

    convs, messages = [], []
    for i in range(n_convs):
        bid = businesses[i % 3]
        cid = uid()
        convs.append({"id": cid, "business_id": bid,
                      "contact_business_id": cb_ids_by_business[bid][
                          i % len(cb_ids_by_business[bid])],
                      "subject": f"Load thread {i}",
                      "normalized_subject": f"load thread {i}",
                      "participant_email": f"contact{i % n_contacts}@example.hu",
                      "participant_name": f"Contact{i % n_contacts} Load",
                      "status": "open",
                      "classification": ["interested", "question",
                                         "needs_review"][i % 3],
                      "classification_source": "heuristic",
                      "assigned_user_id": user_id, "labels": "[]",
                      "unread_count": 1 if i % 5 == 0 else 0,
                      "needs_reply": i % 4 == 0, "is_starred": False,
                      "last_message_at": NOW - timedelta(minutes=i % 10080),
                      "created_at": NOW, "updated_at": NOW})
        messages.append({"id": uid(), "business_id": bid, "conversation_id": cid,
                         "direction": "inbound",
                         "from_email": f"contact{i % n_contacts}@example.hu",
                         "to_emails": "[]", "cc_emails": "[]",
                         "subject": f"Load thread {i}",
                         "body_text": "Load message body", "body_html": "",
                         "snippet": "Load message snippet",
                         "message_id": f"<load-{i}@example.hu>",
                         "references": "[]", "headers": "{}", "attachments": "[]",
                         "is_auto_reply": False, "status": "received",
                         "created_at": NOW - timedelta(minutes=i % 10080)})
    bulk(db, m.Conversation, convs)
    bulk(db, m.InboxMessage, messages)

    bulk(db, m.TimelineEvent, [
        {"id": uid(), "business_id": businesses[i % 3],
         "contact_business_id": cb_ids_by_business[businesses[i % 3]][
             i % len(cb_ids_by_business[businesses[i % 3]])],
         "actor_user_id": user_id, "event_type": "note_added",
         "title": f"Load timeline {i}",
         "created_at": NOW - timedelta(days=i % 90)}
        for i in range(n_timeline)])

    # Finance rows so dashboard aggregates do real work.
    bulk(db, m.Payment, [
        {"id": uid(), "business_id": businesses[i % 3],
         "contact_business_id": cb_ids_by_business[businesses[i % 3]][
             i % len(cb_ids_by_business[businesses[i % 3]])],
         "owner_user_id": user_id, "amount_minor": 4000 + (i % 40) * 100,
         "currency": "EUR", "status": "succeeded", "method": "card",
         "paid_at": NOW - timedelta(days=i % 365), "created_at": NOW,
         "updated_at": NOW}
        for i in range(int(5_000 * scale))])

    automation_id = uid()
    bulk(db, m.Automation, [{
        "id": automation_id, "business_id": b0, "name": "Load automation",
        "status": "active", "trigger_type": "tag_added",
        "trigger_config": json.dumps({"tag_id": tag_id}),
        "conditions": json.dumps({"match": "all", "conditions": []}),
        "steps": json.dumps([{"type": "add_tag",
                              "config": {"tag_id": tag2_id}}]),
        "reentry_policy": "always", "cooldown_days": 30,
        "is_template": False, "created_at": NOW, "updated_at": NOW}])
    db.close()
    return {"businesses": businesses, "pipeline_id": pipeline_id,
            "tag_id": tag_id, "counts": {
                "contacts": n_contacts, "deals": n_deals, "sends": n_sends,
                "conversations": n_convs, "timeline": n_timeline}}


def percentile(values, pct):
    ordered = sorted(values)
    rank = max(1, int(round(pct / 100 * len(ordered))))
    return ordered[min(rank, len(ordered)) - 1]


def measure(name, fn, iterations):
    fn()  # warmup
    fn()
    times = []
    for _ in range(iterations):
        start = time.perf_counter()
        fn()
        times.append((time.perf_counter() - start) * 1000)
    return {"name": name, "p50_ms": round(statistics.median(times), 1),
            "p95_ms": round(percentile(times, 95), 1),
            "max_ms": round(max(times), 1), "iterations": iterations}


def main():
    started = time.perf_counter()
    ctx = seed(args.scale)
    seed_seconds = round(time.perf_counter() - started, 1)
    b0 = ctx["businesses"][0]
    client = TestClient(app)
    r = client.post("/api/v1/auth/login",
                    json={"email": "load@example.hu", "password": "LoadTest123!"})
    assert r.status_code == 200, r.text

    def get(path, params=None):
        def call():
            resp = client.get(path, params=params)
            assert resp.status_code == 200, (path, resp.status_code, resp.text[:300])
            return resp
        return call

    it = args.iterations
    results = [
        measure("contacts page (25)", get(
            f"/api/v1/businesses/{b0}/contacts", {"page_size": 25}), it),
        measure("contacts page 40 (25)", get(
            f"/api/v1/businesses/{b0}/contacts",
            {"page": 40, "page_size": 25}), it),
        measure("contacts search email", get(
            f"/api/v1/businesses/{b0}/contacts",
            {"search": "contact1234@example"}), it),
        measure("contacts search name fragment", get(
            f"/api/v1/businesses/{b0}/contacts", {"search": "Contact199"}), it),
        measure("contacts filter tag+lifecycle", get(
            f"/api/v1/businesses/{b0}/contacts",
            {"tag_id": ctx["tag_id"], "lifecycle": "customer",
             "page_size": 100}), it),
        measure("contacts all-businesses page", get(
            "/api/v1/contacts", {"page_size": 25}), it),
        measure("companies page", get(
            f"/api/v1/businesses/{b0}/companies", {"page_size": 25}), it),
        measure("deals list page", get(
            f"/api/v1/businesses/{b0}/deals", {"page_size": 25}), it),
        measure("pipeline board (per-stage page)", get(
            f"/api/v1/businesses/{b0}/pipelines/{ctx['pipeline_id']}/board"), it),
        measure("inbox page (business)", get(
            f"/api/v1/businesses/{b0}/inbox/conversations",
            {"page_size": 25}), it),
        measure("inbox page (all businesses)", get(
            "/api/v1/inbox/conversations", {"page_size": 25}), it),
        measure("inbox unread-count", get("/api/v1/inbox/unread-count"), it),
        measure("dashboard (business)", get(
            f"/api/v1/businesses/{b0}/analytics/dashboard",
            {"period": "90d"}), max(5, it // 2)),
        measure("dashboard (all businesses)", get(
            "/api/v1/analytics/dashboard", {"period": "90d"}), max(5, it // 2)),
        measure("funnel", get(
            f"/api/v1/businesses/{b0}/analytics/funnel",
            {"pipeline_id": ctx["pipeline_id"], "period": "90d"}), it),
        measure("global search", get(
            "/api/v1/search", {"q": "Contact199"}), it),
    ]

    def audience():
        resp = client.post(
            f"/api/v1/businesses/{b0}/email/campaigns/audience-count",
            headers=H, json={"name": "load", "audience_type": "tag",
                             "audience_id": ctx["tag_id"]})
        assert resp.status_code == 200, resp.text[:300]
    results.append(measure("campaign audience-count (tag)", audience, it))

    # Automation burst: 100 tag_added events through the real engine,
    # committing per event like request handlers do.
    from app.automation_service import emit_event
    db = SessionLocal()
    cb_ids = [row[0] for row in db.query(m.ContactBusiness.id).filter_by(
        business_id=b0).limit(100).all()]
    burst_times = []
    for i, cb_id in enumerate(cb_ids):
        start = time.perf_counter()
        emit_event(db, b0, "tag_added",
                   {"contact_business_id": cb_id, "tag_id": ctx["tag_id"]},
                   event_key=f"load-burst-{i}")
        db.commit()
        burst_times.append((time.perf_counter() - start) * 1000)
    db.close()
    results.append({
        "name": "automation burst per event (100 events)",
        "p50_ms": round(statistics.median(burst_times), 1),
        "p95_ms": round(percentile(burst_times, 95), 1),
        "max_ms": round(max(burst_times), 1), "iterations": len(burst_times)})

    dialect = engine.dialect.name
    print(f"# Load test — {dialect}, scale {args.scale}, seed {seed_seconds}s")
    print(f"Seed: {ctx['counts']} across 3 businesses"
          + (" (SQLite caveat: LIKE search scans; Postgres uses pg_trgm)"
             if dialect == "sqlite" else ""))
    print()
    print("| Endpoint | p50 ms | p95 ms | max ms | n |")
    print("|---|---:|---:|---:|---:|")
    for row in results:
        flag = " ⚠" if row["p95_ms"] > 500 else ""
        print(f"| {row['name']} | {row['p50_ms']} | {row['p95_ms']}{flag} "
              f"| {row['max_ms']} | {row['iterations']} |")
    slow = [r["name"] for r in results if r["p95_ms"] > 500]
    print()
    print("Over ~500ms p95: " + (", ".join(slow) if slow else "none"))
    if args.json_out:
        with open(args.json_out, "w") as fh:
            json.dump({"dialect": dialect, "scale": args.scale,
                       "seed_seconds": seed_seconds, "counts": ctx["counts"],
                       "results": results}, fh, indent=2)
    if _tmp_db and not args.keep_db:
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(_tmp_db + suffix)
            except OSError:
                pass
    elif _tmp_db:
        print(f"Kept DB: {_tmp_db}")


if __name__ == "__main__":
    main()
