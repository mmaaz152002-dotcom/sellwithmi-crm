"""Phase 13 tests: search scoping, push prefs, booking, calendar, Fluent imports."""
import io
import os
import tempfile
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")

from fastapi.testclient import TestClient

import app.notification_service as notification_service
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import Booking, Membership, Notification, Task, User
from app.notification_service import create_notification
from app.security import hash_password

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
    _state["owner"] = r.json()["user"]

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("Phase13 Khutbif"), biz("Phase13 Sellwithmi")
    r = client.post(f"/api/v1/businesses/{_state['KH']}/pipelines", json={
        "name": "Outreach13", "is_default": True, "stages": [
            {"name": "New Lead", "probability": 10},
            {"name": "Demo Booked", "probability": 65},
            {"name": "Won", "probability": 100, "is_won": True},
            {"name": "Lost", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    _state["pipeline"] = r.json()
    return _state


def kh():
    return setup()["KH"]


def sw():
    return setup()["SW"]


def test_search_scoped_by_business_and_permission():
    r = client.post(f"/api/v1/businesses/{kh()}/contacts", json={
        "first_name": "Zebra", "last_name": "Kovács",
        "email": "zebra13@example.hu"}, headers=H)
    assert r.status_code == 201, r.text
    r = client.get("/api/v1/search", params={"q": "Zebra", "business_id": kh()})
    assert r.status_code == 200, r.text
    assert r.json()["groups"]["contacts"][0]["title"] == "Zebra Kovács"
    r = client.get("/api/v1/search", params={"q": "Zebra", "business_id": sw()})
    assert r.json()["total"] == 0  # no cross-business leak
    # Viewer in SW only: cannot see KH contact, and no finance/inbox groups.
    db = SessionLocal()
    viewer = db.query(User).filter_by(email="viewer13@test.hu").first()
    if not viewer:
        viewer = User(name="Viewer13", email="viewer13@test.hu",
                      password_hash=hash_password("Password123!"))
        db.add(viewer); db.flush()
    if not db.query(Membership).filter_by(
            user_id=viewer.id, business_id=sw()).first():
        db.add(Membership(user_id=viewer.id, business_id=sw(), role="viewer"))
    db.commit(); db.close()
    other = TestClient(app)
    r = other.post("/api/v1/auth/login",
                   json={"email": "viewer13@test.hu", "password": "Password123!"})
    assert r.status_code == 200, r.text
    r = other.get("/api/v1/search", params={"q": "Zebra"})
    assert r.json()["total"] == 0


def test_push_subscription_prefs_and_fake_send():
    r = client.get("/api/v1/notifications/preferences")
    assert r.status_code == 200, r.text
    assert r.json()["preferences"]["replies"] is True
    r = client.post("/api/v1/notifications/push-subscriptions", json={
        "endpoint": "https://push.example.test/sub/abc",
        "keys": {"p256dh": "key1", "auth": "auth1"},
        "user_agent": "pytest"}, headers=H)
    assert r.status_code == 201, r.text
    # Upsert same endpoint, no duplicate.
    r = client.post("/api/v1/notifications/push-subscriptions", json={
        "endpoint": "https://push.example.test/sub/abc",
        "keys": {"p256dh": "key2", "auth": "auth2"}}, headers=H)
    assert r.status_code == 201
    sent = []
    notification_service.push_sender = lambda sub, payload: sent.append(payload)
    try:
        r = client.post("/api/v1/notifications/test-push", headers=H)
        assert r.status_code == 200, r.text
        assert r.json()["sent"] == 1 and sent[0]["title"] == "SellWithMI CRM"
        # Preference off -> category suppressed entirely.
        r = client.patch("/api/v1/notifications/preferences",
                         json={"replies": False}, headers=H)
        assert r.json()["preferences"]["replies"] is False
        db = SessionLocal()
        note = create_notification(
            db, business_id=kh(), user_id=setup()["owner"]["id"],
            notification_type="new_reply", title="Reply", link_url="/inbox")
        assert note is None
        db.rollback(); db.close()
        client.patch("/api/v1/notifications/preferences",
                     json={"replies": True}, headers=H)
    finally:
        notification_service.push_sender = None


def _booking_page(slug="phase13-demo"):
    r = client.post(f"/api/v1/businesses/{kh()}/booking-pages", json={
        "title": "Khutbif demo", "slug": slug, "duration_minutes": 30,
        "buffer_minutes": 0, "timezone": "Europe/Budapest",
        "availability": [{"weekday": d, "start": "00:00", "end": "23:30"}
                         for d in range(7)],
        "pipeline_id": setup()["pipeline"]["id"]}, headers=H)
    assert r.status_code in (201, 409), r.text
    if r.status_code == 409:
        pages = client.get(f"/api/v1/businesses/{kh()}/booking-pages").json()
        return next(p for p in pages if p["slug"] == slug)
    return r.json()


def test_booking_double_book_cancel_reschedule():
    page = _booking_page()
    r = client.get(f"/api/v1/public/booking/{page['slug']}")
    assert r.status_code == 200, r.text
    slots = r.json()["slots"]
    assert len(slots) > 2
    payload = {"name": "Imam Teszt", "email": "imam13@example.hu",
               "starts_at": slots[0], "notes": "Demo please"}
    r = client.post(f"/api/v1/public/booking/{page['slug']}", json=payload)
    assert r.status_code == 201, r.text
    booking = r.json()
    assert booking["deal_id"] and booking["task_id"] and booking["manage_token"]
    # Double-book same slot -> 409.
    r = client.post(f"/api/v1/public/booking/{page['slug']}", json={
        **payload, "email": "other13@example.hu"})
    assert r.status_code == 409, r.text
    # Reschedule via token to another slot.
    token = booking["manage_token"]
    r = client.post(f"/api/v1/public/booking-manage/{token}/reschedule",
                    json={"starts_at": slots[2]})
    assert r.status_code == 200, r.text
    assert r.json()["starts_at"].startswith(slots[2][:16])
    # Cancel frees the slot and cancels the task.
    r = client.post(f"/api/v1/public/booking-manage/{token}/cancel")
    assert r.json()["status"] == "cancelled"
    db = SessionLocal()
    task = db.get(Task, booking["task_id"])
    assert task.status == "cancelled"
    # Owner was notified.
    assert db.query(Notification).filter_by(
        notification_type="booking_created").count() >= 1
    db.close()
    r = client.post(f"/api/v1/public/booking/{page['slug']}", json={
        **payload, "starts_at": slots[2]})
    assert r.status_code == 201, r.text


def test_calendar_aggregation():
    start = datetime.now(timezone.utc) - timedelta(days=1)
    end = start + timedelta(days=30)
    r = client.get("/api/v1/calendar", params={
        "date_from": start.isoformat(), "date_to": end.isoformat(),
        "business_id": kh()})
    assert r.status_code == 200, r.text
    kinds = {e["kind"] for e in r.json()["events"]}
    assert "booking" in kinds and "task" in kinds
    r = client.get("/api/v1/calendar", params={
        "date_from": start.isoformat(), "date_to": end.isoformat(),
        "business_id": sw()})
    assert all(e["business_id"] == sw() for e in r.json()["events"])


def test_fluentcrm_preset_import():
    csv_text = (
        "ID,First Name,Last Name,Email Address,Phone,Status,Tags,Lists,City,Country\n"
        "101,Ágnes,Nagy,agnes13@example.hu,+361234567,subscribed,"
        "\"Mosque;VIP\",\"Newsletter\",Budapest,Hungary\n"
        "102,Béla,Kiss,bela13@example.hu,,unsubscribed,Mosque,Newsletter,Pécs,Hungary\n")
    r = client.post(f"/api/v1/businesses/{kh()}/contacts/import",
                    files={"file": ("fluent.csv", io.BytesIO(csv_text.encode()), "text/csv")},
                    data={"preset": "fluentcrm", "duplicate": "skip"}, headers=H)
    assert r.status_code == 202, r.text
    body = r.json()
    for _ in range(100):
        if body["status"] in ("done", "failed"):
            break
        body = client.get(
            f"/api/v1/businesses/{kh()}/contacts/import/{body['id']}").json()
    assert body["status"] == "done", body
    assert body["created"] == 2 and body["mapping"]["email"] == "Email Address"
    r = client.get(f"/api/v1/businesses/{kh()}/contacts",
                   params={"search": "agnes13"})
    contact = r.json()["items"][0]
    assert contact["name"] == "Ágnes Nagy"
    assert {t["name"] for t in contact["tags"]} == {"Mosque", "VIP"}
    assert contact["external_source"] == "fluentcrm"
    # Re-import: duplicates skipped via external_id/email.
    r = client.post(f"/api/v1/businesses/{kh()}/contacts/import",
                    files={"file": ("fluent.csv", io.BytesIO(csv_text.encode()), "text/csv")},
                    data={"preset": "fluentcrm", "duplicate": "skip"}, headers=H)
    assert r.status_code == 202, r.text
    body = r.json()
    for _ in range(100):
        if body["status"] in ("done", "failed"):
            break
        body = client.get(
            f"/api/v1/businesses/{kh()}/contacts/import/{body['id']}").json()
    assert body["created"] == 0 and body["skipped"] == 2, body


def test_fluentboards_import():
    csv_text = (
        "Title,Description,Stage,Board,Assignee,Due Date,Priority,Labels\n"
        "Setup display,Install TV,In Progress,Onboarding13,owner@test.hu,"
        "2027-02-01,high,\"hardware;urgent\"\n"
        "Train imam,,Done,Onboarding13,,2027-02-03,normal,training\n")
    r = client.post(
        f"/api/v1/businesses/{kh()}/projects/import/fluentboards",
        files={"file": ("boards.csv", io.BytesIO(csv_text.encode()), "text/csv")},
        data={}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 2
    assert r.json()["projects"][0]["name"] == "Onboarding13"
    # Re-import dedupes.
    r = client.post(
        f"/api/v1/businesses/{kh()}/projects/import/fluentboards",
        files={"file": ("boards.csv", io.BytesIO(csv_text.encode()), "text/csv")},
        data={}, headers=H)
    assert r.json()["created"] == 0 and r.json()["skipped"] == 2
    db = SessionLocal()
    done = db.query(Task).filter_by(title="Train imam").first()
    assert done.status == "done" and done.completed_at is not None
    db.close()
