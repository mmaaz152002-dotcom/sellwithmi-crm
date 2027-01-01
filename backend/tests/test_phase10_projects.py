"""Phase 10 tests: projects, tasks, time, attachments, profitability."""
import io
import os
import tempfile
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL", "sqlite:///" + tempfile.mktemp(suffix=".db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")
os.environ.setdefault("UPLOAD_DATA_DIR", tempfile.mkdtemp(prefix="crm-uploads-"))

from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.main import app
from app.models import Membership, Notification, Task, User
from app.security import hash_password

get_settings().upload_data_dir = os.environ["UPLOAD_DATA_DIR"]
get_settings().upload_max_bytes = 1024 * 1024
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
    _state["owner_id"] = r.json()["user"]["id"]

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("Phase10 Khutbif"), biz("Phase10 Sellwithmi")
    r = client.post(f"/api/v1/businesses/{_state['KH']}/contacts", json={
        "first_name": "Ahmed", "last_name": "Test",
        "email": "ahmed10@mosque.example"}, headers=H)
    assert r.status_code == 201, r.text
    _state["contact"] = r.json()
    r = client.post(f"/api/v1/businesses/{_state['KH']}/pipelines", json={
        "name": "Outreach10", "is_default": True, "stages": [
            {"name": "Contacted", "probability": 20},
            {"name": "Won", "probability": 100, "is_won": True},
            {"name": "Lost", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    stages = {s["name"]: s["id"] for s in r.json()["stages"]}
    r = client.post(f"/api/v1/businesses/{_state['KH']}/deals", json={
        "title": "Ahmed deal 10", "pipeline_id": r.json()["id"],
        "stage_id": stages["Contacted"],
        "contact_business_id": _state["contact"]["id"]}, headers=H)
    assert r.status_code == 201, r.text
    _state["deal"] = r.json()
    _state["won_stage"] = stages["Won"]
    return _state


def kh():
    return setup()["KH"]


def make_project(name="Project 10", **kw):
    body = {"name": name, "status": "active", "hourly_rate_minor": 5000,
            "cost_rate_minor": 2500, "budget_minutes": 600, **kw}
    r = client.post(f"/api/v1/businesses/{kh()}/projects", json=body, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def make_task(title, **kw):
    r = client.post(f"/api/v1/businesses/{kh()}/tasks",
                    json={"title": title, **kw}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def test_template_instantiate_and_from_deal():
    setup()
    r = client.get(f"/api/v1/businesses/{kh()}/project-templates")
    assert r.status_code == 200, r.text
    keys = {t["template_key"] for t in r.json()}
    assert {"khutbif_mosque_onboarding", "sellwithmi_store_setup",
            "agency_website_project"} <= keys
    template = next(t for t in r.json()
                    if t["template_key"] == "khutbif_mosque_onboarding")
    r = client.post(
        f"/api/v1/businesses/{kh()}/project-templates/{template['id']}/instantiate",
        json={"name": "Onboarding 10",
              "contact_business_id": setup()["contact"]["id"]}, headers=H)
    assert r.status_code == 201, r.text
    project = r.json()
    assert project["task_total"] == 5 and len(project["stages"]) == 4
    board = client.get(
        f"/api/v1/businesses/{kh()}/projects/{project['id']}/board").json()
    todo = next(s for s in board["stages"] if s["name"] == "To Do")
    assert len(todo["tasks"]) == 5
    assert todo["tasks"][0]["checklist_total"] == 2
    assert todo["tasks"][0]["assignees"][0]["user_id"] == setup()["owner_id"]
    # Won deal -> onboarding project; duplicate blocked.
    r = client.post(f"/api/v1/businesses/{kh()}/projects/from-deal/{setup()['deal']['id']}",
                    json={}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["deal_id"] == setup()["deal"]["id"]
    assert r.json()["task_total"] == 5
    r = client.post(f"/api/v1/businesses/{kh()}/projects/from-deal/{setup()['deal']['id']}",
                    json={}, headers=H)
    assert r.status_code == 409


def test_board_stage_delete_move_and_task_crud():
    setup()
    project = make_project("Board 10")
    stages = {s["name"]: s["id"] for s in project["stages"]}
    task = make_task("Board task", project_id=project["id"],
                     stage_id=stages["To Do"], priority="high",
                     labels=["urgent"], custom_fields={"room": "main"},
                     assignee_ids=[setup()["owner_id"]],
                     due_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat())
    assert task["assignees"][0]["name"]
    # Invalid custom field / priority rejected.
    r = client.post(f"/api/v1/businesses/{kh()}/tasks", json={
        "title": "Bad", "priority": "whenever"}, headers=H)
    assert r.status_code == 422
    # Delete stage with tasks: 409 without move target, then moves.
    r = client.delete(
        f"/api/v1/businesses/{kh()}/projects/{project['id']}/stages/{stages['To Do']}",
        headers=H)
    assert r.status_code == 409
    r = client.delete(
        f"/api/v1/businesses/{kh()}/projects/{project['id']}/stages/{stages['To Do']}"
        f"?move_to_stage_id={stages['In Progress']}", headers=H)
    assert r.status_code == 200 and r.json()["moved_tasks"] == 1
    moved = client.get(f"/api/v1/businesses/{kh()}/tasks/{task['id']}").json()
    assert moved["stage_id"] == stages["In Progress"]
    # Add/rename/reorder stage.
    r = client.post(f"/api/v1/businesses/{kh()}/projects/{project['id']}/stages",
                    json={"name": "Waiting"}, headers=H)
    assert r.status_code == 201
    board = client.get(f"/api/v1/businesses/{kh()}/projects/{project['id']}/board").json()
    ids = [s["id"] for s in board["stages"]]
    r = client.post(
        f"/api/v1/businesses/{kh()}/projects/{project['id']}/stages/reorder",
        json={"stage_ids": list(reversed(ids))}, headers=H)
    assert r.status_code == 200
    # Subtask + checklist + comment mention.
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{task['id']}/subtasks",
                    json={"title": "Subtask 10"}, headers=H)
    assert r.status_code == 201 and r.json()["parent_task_id"] == task["id"]
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{task['id']}/checklist",
                    json={"title": "Check display"}, headers=H)
    item = r.json()
    r = client.patch(
        f"/api/v1/businesses/{kh()}/tasks/{task['id']}/checklist/{item['id']}",
        json={"is_done": True}, headers=H)
    assert r.json()["is_done"] is True
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{task['id']}/comments",
                    json={"body": "Please review @owner@test.hu"}, headers=H)
    assert r.status_code == 201
    assert setup()["owner_id"] in r.json()["mentioned_user_ids"]


def test_dependency_cycle_and_recurring():
    setup()
    a = make_task("Task A10")
    b = make_task("Task B10")
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{a['id']}/dependencies",
                    json={"blocked_by_task_id": b["id"]}, headers=H)
    assert r.status_code == 201
    detail = client.get(f"/api/v1/businesses/{kh()}/tasks/{a['id']}").json()
    assert detail["is_blocked"] is True
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{b['id']}/dependencies",
                    json={"blocked_by_task_id": a["id"]}, headers=H)
    assert r.status_code == 422  # cycle
    # Recurring weekly: complete spawns next, completing again idempotent.
    due = datetime.now(timezone.utc) + timedelta(days=1)
    rec = make_task("Weekly check 10", due_at=due.isoformat(),
                    recurring_rule={"freq": "weekly", "interval": 1},
                    assignee_ids=[setup()["owner_id"]])
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{rec['id']}/complete",
                    headers=H)
    assert r.status_code == 200, r.text
    spawned_id = r.json()["recurring_spawned_task_id"]
    assert spawned_id
    spawned = client.get(f"/api/v1/businesses/{kh()}/tasks/{spawned_id}").json()
    assert spawned["status"] == "open"
    assert spawned["due_at"] > rec["due_at"]
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{rec['id']}/complete",
                    headers=H)
    assert r.json()["recurring_spawned_task_id"] is None
    mine = client.get("/api/v1/my-tasks").json()
    assert any(t["id"] == spawned_id for t in mine)


def test_timer_manual_profitability_and_timesheet():
    setup()
    project = make_project("Profit 10",
                           contact_business_id=setup()["contact"]["id"],
                           deal_id=setup()["deal"]["id"])
    task = make_task("Profit task", project_id=project["id"],
                     assignee_ids=[setup()["owner_id"]])
    # Manual 120 min: cost 2h*2500=5000, billable 2h*5000=10000.
    r = client.post(f"/api/v1/businesses/{kh()}/time-entries", json={
        "task_id": task["id"], "minutes": 120, "billable": True}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["duration_seconds"] == 7200
    assert r.json()["cost_rate_minor"] == 2500
    # Timer: one running only.
    r = client.post(f"/api/v1/businesses/{kh()}/time-entries/timer/start",
                    json={"task_id": task["id"]}, headers=H)
    assert r.status_code == 201, r.text
    r = client.post(f"/api/v1/businesses/{kh()}/time-entries/timer/start",
                    json={"task_id": task["id"]}, headers=H)
    assert r.status_code == 409
    r = client.post(f"/api/v1/businesses/{kh()}/time-entries/timer/stop",
                    headers=H)
    assert r.status_code == 200 and r.json()["ended_at"]
    # Collected revenue linked via invoice on the deal: €200 paid.
    r = client.post(f"/api/v1/businesses/{kh()}/invoices", json={
        "deal_id": setup()["deal"]["id"],
        "contact_business_id": setup()["contact"]["id"],
        "line_items": [{"name": "Setup", "unit_price_minor": 20000}]}, headers=H)
    assert r.status_code == 201, r.text
    invoice = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/invoices/{invoice['id']}/send",
                    headers=H)
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/businesses/{kh()}/payments", json={
        "invoice_id": invoice["id"], "amount_minor": 20000, "currency": "EUR",
        "status": "succeeded", "method": "bank_transfer"}, headers=H)
    assert r.status_code == 201, r.text
    # Linked expense €30.
    r = client.post(f"/api/v1/businesses/{kh()}/expenses", json={
        "category": "Travel", "amount_minor": 3000, "currency": "EUR",
        "project_id": project["id"]}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["project_id"] == project["id"]
    profit = client.get(
        f"/api/v1/businesses/{kh()}/projects/{project['id']}/profitability").json()
    # collected 20000 - time cost ~5000 - expenses 3000 = ~12000 (timer seconds add a bit)
    assert profit["collected_minor"] == 20000
    assert profit["expenses_minor"] == 3000
    assert profit["time_cost_minor"] >= 5000
    assert profit["profit_minor"] == 20000 - profit["time_cost_minor"] - 3000
    sheet = client.get(f"/api/v1/businesses/{kh()}/timesheet").json()
    assert sheet["total_minutes"] >= 120
    assert any(row["key"] == project["id"] for row in sheet["by_project"])
    assert any(row["key"] == setup()["owner_id"] for row in sheet["by_user"])


def test_attachment_upload_download_and_rejections():
    setup()
    task = make_task("Attachment task")
    pdf = b"%PDF-1.4 sample"
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{task['id']}/attachments",
                    files={"file": ("note.pdf", io.BytesIO(pdf), "application/pdf")},
                    headers=H)
    assert r.status_code == 201, r.text
    att = r.json()
    r = client.get(att["download_path"])
    assert r.status_code == 200 and r.content == pdf
    # Bad extension and fake PDF rejected.
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{task['id']}/attachments",
                    files={"file": ("evil.exe", io.BytesIO(b"MZ"),
                                    "application/octet-stream")}, headers=H)
    assert r.status_code == 422
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{task['id']}/attachments",
                    files={"file": ("fake.pdf", io.BytesIO(b"not a pdf"),
                                    "application/pdf")}, headers=H)
    assert r.status_code == 422
    # Oversize rejected (limit patched to 1 MB in this module).
    big = b"%PDF" + b"x" * (1024 * 1024 + 10)
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/{task['id']}/attachments",
                    files={"file": ("big.pdf", io.BytesIO(big), "application/pdf")},
                    headers=H)
    assert r.status_code == 413
    # Cross-business download impossible.
    r = client.get(f"/api/v1/businesses/{setup()['SW']}/tasks/{task['id']}"
                   f"/attachments/{att['id']}/download")
    assert r.status_code == 404


def test_automation_and_inbox_create_real_tasks():
    setup()
    # Automation create_next_action -> real task.
    r = client.post(f"/api/v1/businesses/{kh()}/automations", json={
        "name": "Task automation 10", "status": "active",
        "trigger_type": "manual", "trigger_config": {},
        "conditions": {"match": "all", "conditions": []},
        "steps": [{"type": "create_next_action",
                   "config": {"title": "Automation task 10", "due_in_days": 1}}],
        "reentry_policy": "always"}, headers=H)
    assert r.status_code == 201, r.text
    auto = r.json()
    r = client.post(f"/api/v1/businesses/{kh()}/automations/{auto['id']}/enroll",
                    json={"contact_business_id": setup()["contact"]["id"],
                          "deal_id": setup()["deal"]["id"]}, headers=H)
    assert r.status_code in (200, 201), r.text
    tasks = client.get(f"/api/v1/businesses/{kh()}/tasks",
                       params={"search": "Automation task 10"}).json()
    assert len(tasks) == 1 and tasks[0]["deal_id"] == setup()["deal"]["id"]
    assert tasks[0]["source"] == "automation"
    # Inbox one-click next action -> real task linked to conversation.
    get_settings().email_webhook_secret = "test-webhook-secret-10"
    r = client.post(f"/api/v1/public/inbox/webhooks/{kh()}", json={
        "from_email": "ahmed10@mosque.example", "from_name": "Ahmed",
        "subject": "Re: demo 10", "body_text": "Interested, lets talk",
        "message_id": "<phase10-reply-1@example>"},
        headers={"X-Webhook-Secret": "test-webhook-secret-10"})
    assert r.status_code in (200, 201), r.text
    convs = client.get(f"/api/v1/businesses/{kh()}/inbox/conversations").json()["conversations"]
    conv = next(c for c in convs if "demo 10" in c["subject"])
    r = client.post(
        f"/api/v1/businesses/{kh()}/inbox/conversations/{conv['id']}/actions",
        json={"action": "create_next_action", "title": "Inbox task 10"}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["task_id"]
    task = client.get(f"/api/v1/businesses/{kh()}/tasks/{r.json()['task_id']}").json()
    assert task["conversation_id"] == conv["id"] and task["source"] == "inbox"
    # Dashboard tasks now real.
    dash = client.get(f"/api/v1/businesses/{kh()}/analytics/dashboard").json()
    assert dash["kpis"]["tasks_status"] == "live"
    assert dash["kpis"]["tasks_open"] >= 2
    assert isinstance(dash["tasks"], list)


def test_overdue_scan_isolation_and_permissions():
    setup()
    overdue = make_task(
        "Overdue 10", assignee_ids=[setup()["owner_id"]],
        due_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
    r = client.post(f"/api/v1/businesses/{kh()}/tasks/scan-overdue", headers=H)
    assert r.status_code == 200 and r.json()["overdue_tasks"] >= 1
    db = SessionLocal()
    assert db.query(Notification).filter_by(
        notification_type="task_overdue", entity_id=overdue["id"]).count() == 1
    db.close()
    # Second scan does not re-notify same task.
    client.post(f"/api/v1/businesses/{kh()}/tasks/scan-overdue", headers=H)
    db = SessionLocal()
    assert db.query(Notification).filter_by(
        notification_type="task_overdue", entity_id=overdue["id"]).count() == 1
    # Viewer in SW only: cannot see KH project/task, cannot edit in SW.
    viewer = db.query(User).filter_by(email="viewer10@test.hu").first()
    if not viewer:
        viewer = User(name="Viewer10", email="viewer10@test.hu",
                      password_hash=hash_password("Password123!"))
        db.add(viewer)
        db.flush()
    if not db.query(Membership).filter_by(
            user_id=viewer.id, business_id=setup()["SW"]).first():
        db.add(Membership(user_id=viewer.id, business_id=setup()["SW"], role="viewer"))
    db.commit()
    db.close()
    project = make_project("Isolation 10")
    other = TestClient(app)
    r = other.post("/api/v1/auth/login",
                   json={"email": "viewer10@test.hu", "password": "Password123!"})
    assert r.status_code == 200, r.text
    assert other.get(
        f"/api/v1/businesses/{kh()}/projects/{project['id']}").status_code == 404
    assert other.get(f"/api/v1/businesses/{kh()}/tasks").status_code == 404
    r = other.post(f"/api/v1/businesses/{setup()['SW']}/tasks",
                   json={"title": "Viewer task"}, headers=H)
    assert r.status_code == 403  # viewer has projects.view only
    # Cross-business link rejected.
    r = client.post(f"/api/v1/businesses/{setup()['SW']}/tasks", json={
        "title": "Cross link", "project_id": project["id"]}, headers=H)
    assert r.status_code == 422
    # Calendar endpoint includes overdue task.
    start = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    end = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
    rows = client.get("/api/v1/tasks/calendar",
                      params={"date_from": start, "date_to": end}).json()
    assert any(t["id"] == overdue["id"] for t in rows)
