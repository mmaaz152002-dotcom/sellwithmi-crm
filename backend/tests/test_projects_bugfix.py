"""Projects bugfix regressions (2027-01-02): delete cascades, silent-fail
validation, template due_at, stage/status sync, timer safety.

Each test names the bug it pins. Fresh SQLite DB, bootstrap via API.
"""
import os
import tempfile
from datetime import datetime, timedelta, timezone

os.environ.setdefault("DATABASE_URL",
                      "sqlite:///" + tempfile.mktemp(suffix="-projbug.db"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-at-least-32-characters-long")
os.environ.setdefault("UPLOAD_DATA_DIR", tempfile.mkdtemp(prefix="crm-uploads-"))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

get_settings().upload_data_dir = os.environ["UPLOAD_DATA_DIR"]
Base.metadata.create_all(engine)
H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app, raise_server_exceptions=False)
_state = {}


def setup():
    if _state:
        return _state
    # Shared-suite pattern (see conftest): foundation bootstraps
    # owner@test.hu; standalone, register it here.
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
    _state["owner_id"] = r.json()["user"]["id"]
    r = client.post("/api/v1/businesses", json={"name": "ProjBug Biz"},
                    headers=H)
    assert r.status_code == 201, r.text
    _state["biz"] = r.json()["id"]
    return _state


def base():
    return f"/api/v1/businesses/{setup()['biz']}"


def make_project(name="Bugfix project", **kw):
    r = client.post(f"{base()}/projects", json={"name": name, **kw},
                    headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def make_task(title="Bugfix task", **kw):
    r = client.post(f"{base()}/tasks", json={"title": title, **kw},
                    headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def stages_of(project_id):
    board = client.get(f"{base()}/projects/{project_id}/board").json()
    return board, {s["name"]: s for s in board["stages"]}


def test_create_project_defaults_owner_to_creator():
    """Bug: UI 'Owner: Me' sent no owner -> owner_user_id null, card
    showed 'No owner' despite creator being owner member."""
    setup()
    project = make_project("Owner default")
    assert project["owner_user_id"] == setup()["owner_id"]
    assert project["owner_name"]
    assert project["members"][0]["role"] == "owner"


def test_blank_names_colors_currencies_and_huge_money_rejected():
    """Bugs: whitespace names accepted; any color string stored (broke
    String(7) on Postgres); currency '€€€' crashed Intl money formatting
    in the UI; unbounded minor units overflowed int32 money columns."""
    setup()
    for payload in ({"name": "   "},
                    {"name": "X", "color": "red; background:url(x)"},
                    {"name": "X", "currency": "€€€"},
                    {"name": "X", "budget_amount_minor": 10 ** 15},
                    {"name": "X", "hourly_rate_minor": -1}):
        r = client.post(f"{base()}/projects", json=payload, headers=H)
        assert r.status_code == 422, (payload, r.text)
    r = client.post(f"{base()}/tasks", json={"title": "  "}, headers=H)
    assert r.status_code == 422
    # Names are trimmed, not stored with padding.
    project = make_project("  Trimmed  ")
    assert project["name"] == "Trimmed"


def test_patch_nulls_are_422_not_500_and_date_order_checked():
    """Bug: PATCH {"name": null} etc. committed None into NOT NULL
    columns -> 500 internal_error (and the UI swallowed it silently)."""
    setup()
    project = make_project("Null patch")
    for field in ("name", "status", "color", "currency", "budget_minutes",
                  "budget_amount_minor"):
        r = client.patch(f"{base()}/projects/{project['id']}",
                         json={field: None}, headers=H)
        assert r.status_code == 422, (field, r.text)
    task = make_task("Null patch task", project_id=project["id"])
    for field in ("title", "status", "priority", "estimate_minutes"):
        r = client.patch(f"{base()}/tasks/{task['id']}",
                         json={field: None}, headers=H)
        assert r.status_code == 422, (field, r.text)
    _, stages = stages_of(project["id"])
    r = client.patch(
        f"{base()}/projects/{project['id']}/stages/{stages['To Do']['id']}",
        json={"name": None}, headers=H)
    assert r.status_code == 422
    # start after due rejected on create and patch (project + task).
    r = client.post(f"{base()}/projects", json={
        "name": "Bad dates", "start_at": "2027-02-01T00:00:00Z",
        "due_at": "2027-01-01T00:00:00Z"}, headers=H)
    assert r.status_code == 422
    r = client.patch(f"{base()}/tasks/{task['id']}", json={
        "start_at": "2027-02-01T00:00:00Z",
        "due_at": "2027-01-01T00:00:00Z"}, headers=H)
    assert r.status_code == 422


def test_patch_members_keeps_owner_member():
    """Bug: PATCH member_user_ids=[] orphaned the project (zero members,
    owner not among them)."""
    setup()
    project = make_project("Members keep owner")
    r = client.patch(f"{base()}/projects/{project['id']}",
                     json={"member_user_ids": []}, headers=H)
    assert r.status_code == 200, r.text
    assert [m["user_id"] for m in r.json()["members"]] == [setup()["owner_id"]]
    assert r.json()["members"][0]["role"] == "owner"


def test_delete_task_cascades_subtasks_timer_and_dependencies():
    """Bugs: deleting a task left subtasks orphaned on the board, left
    its timer running in the header pill, and left other tasks
    'blocked by' the deleted task."""
    setup()
    project = make_project("Delete cascade")
    task = make_task("Parent", project_id=project["id"],
                     assignee_ids=[setup()["owner_id"]])
    r = client.post(f"{base()}/tasks/{task['id']}/subtasks",
                    json={"title": "Child"}, headers=H)
    child = r.json()
    other = make_task("Blocked other", project_id=project["id"])
    r = client.post(f"{base()}/tasks/{other['id']}/dependencies",
                    json={"blocked_by_task_id": task["id"]}, headers=H)
    assert r.status_code == 201
    r = client.post(f"{base()}/time-entries/timer/start",
                    json={"task_id": task["id"]}, headers=H)
    assert r.status_code == 201, r.text
    r = client.delete(f"{base()}/tasks/{task['id']}", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["deleted_subtasks"] == 1
    assert r.json()["stopped_timers"] == 1
    assert client.get(f"{base()}/tasks/{child['id']}").status_code == 404
    timer = client.get("/api/v1/time-entries/timer/current").json()
    assert timer["timer"] is None
    detail = client.get(f"{base()}/tasks/{other['id']}").json()
    assert detail["is_blocked"] is False and detail["dependencies"] == []
    board, _ = stages_of(project["id"])
    titles = [t["title"] for s in board["stages"] for t in s["tasks"]]
    assert "Parent" not in titles and "Child" not in titles


def test_delete_project_cascades_tasks_and_timer():
    """Bug: deleting a project left its tasks in My Tasks / calendar /
    task lists pointing at a deleted project."""
    setup()
    project = make_project("Delete project cascade")
    task = make_task("Project task", project_id=project["id"],
                     assignee_ids=[setup()["owner_id"]],
                     due_at=(datetime.now(timezone.utc)
                             + timedelta(days=1)).isoformat())
    r = client.post(f"{base()}/time-entries/timer/start",
                    json={"task_id": task["id"]}, headers=H)
    assert r.status_code == 201, r.text
    r = client.delete(f"{base()}/projects/{project['id']}", headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["deleted_tasks"] == 1
    assert r.json()["stopped_timers"] == 1
    assert client.get(f"{base()}/tasks/{task['id']}").status_code == 404
    mine = client.get("/api/v1/my-tasks").json()
    assert all(t["id"] != task["id"] for t in mine)
    assert client.get("/api/v1/time-entries/timer/current").json()["timer"] is None


def test_stage_delete_move_to_done_completes_and_guards():
    """Bugs: stage-delete moving tasks into Done left them open (UI
    promised completion); duplicate reorder ids corrupted sort order;
    deleting the last stage was allowed."""
    setup()
    project = make_project("Stage delete sync")
    _, stages = stages_of(project["id"])
    task = make_task("Stage task", project_id=project["id"],
                     stage_id=stages["To Do"]["id"])
    r = client.delete(
        f"{base()}/projects/{project['id']}/stages/{stages['To Do']['id']}"
        f"?move_to_stage_id={stages['Done']['id']}", headers=H)
    assert r.status_code == 200, r.text
    detail = client.get(f"{base()}/tasks/{task['id']}").json()
    assert detail["status"] == "done" and detail["stage_name"] == "Done"
    board, stages = stages_of(project["id"])
    ids = [s["id"] for s in board["stages"]]
    r = client.post(f"{base()}/projects/{project['id']}/stages/reorder",
                    json={"stage_ids": [ids[0], ids[0], *ids[1:]]},
                    headers=H)
    assert r.status_code == 422
    # Delete down to one stage, then the last one is guarded.
    for stage in list(board["stages"])[1:]:
        target = board["stages"][0]["id"]
        r = client.delete(
            f"{base()}/projects/{project['id']}/stages/{stage['id']}"
            f"?move_to_stage_id={target}", headers=H)
        assert r.status_code == 200, r.text
    board, _ = stages_of(project["id"])
    assert len(board["stages"]) == 1
    r = client.delete(
        f"{base()}/projects/{project['id']}/stages/{board['stages'][0]['id']}",
        headers=H)
    assert r.status_code == 422


def test_status_and_stage_stay_in_agreement():
    """Bugs: drawer status=done left the card in To Do; creating a task
    in the Done column left it open; clearing project_id kept the old
    project's stage; moving projects without a stage 422'd."""
    setup()
    project = make_project("Status stage sync")
    _, stages = stages_of(project["id"])
    task = make_task("Sync task", project_id=project["id"],
                     stage_id=stages["To Do"]["id"])
    r = client.patch(f"{base()}/tasks/{task['id']}",
                     json={"status": "done"}, headers=H)
    assert r.json()["stage_name"] == "Done", r.text
    r = client.patch(f"{base()}/tasks/{task['id']}",
                     json={"status": "open"}, headers=H)
    assert r.json()["stage_name"] != "Done", r.text
    in_done = make_task("Created in Done", project_id=project["id"],
                        stage_id=stages["Done"]["id"])
    assert in_done["status"] == "done"
    # Stage without project adopts the stage's project (board-visible).
    adopted = make_task("Stage only", stage_id=stages["Review"]["id"])
    assert adopted["project_id"] == project["id"]
    # Clearing project clears stage; moving project lands in first stage.
    r = client.patch(f"{base()}/tasks/{adopted['id']}",
                     json={"project_id": None}, headers=H)
    assert r.json()["project_id"] is None and r.json()["stage_id"] is None
    other = make_project("Other project")
    r = client.patch(f"{base()}/tasks/{task['id']}",
                     json={"project_id": other["id"]}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["project_id"] == other["id"]
    assert r.json()["stage_name"] == "To Do"


def test_template_due_at_honored_and_malformed_template_rejected():
    """Bugs: instantiate silently dropped the UI's due_at (no such
    field); malformed template tasks were stored then 500'd on
    instantiate / broke the board (labels as string)."""
    setup()
    templates = client.get(f"{base()}/project-templates").json()
    r = client.post(
        f"{base()}/project-templates/{templates[0]['id']}/instantiate",
        json={"name": "Due template", "due_at": "2027-03-01T00:00:00Z"},
        headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["due_at"].startswith("2027-03-01")
    r = client.post(f"{base()}/project-templates", json={
        "name": "Malformed", "stages": [{"name": "S"}],
        "tasks": [{"title": "X", "due_offset_days": "abc",
                   "labels": "oops", "priority": "banana"}]}, headers=H)
    assert r.status_code == 422, r.text
    r = client.post(f"{base()}/project-templates", json={
        "name": "Good custom", "stages": [{"name": "Only"}],
        "tasks": [{"title": "Do it", "stage": "Only",
                   "due_offset_days": 2, "labels": ["a"],
                   "checklist": ["one"]}]}, headers=H)
    assert r.status_code == 201, r.text
    r = client.post(
        f"{base()}/project-templates/{r.json()['id']}/instantiate",
        json={"name": "From good"}, headers=H)
    assert r.status_code == 201 and r.json()["task_total"] == 1


def test_time_entry_validation_and_running_delete_guard():
    """Bugs: manual time could book to a different project than the
    task's, be future-dated (year 2999) or span 27 years; a running
    timer entry could be deleted, orphaning the timer."""
    setup()
    p1, p2 = make_project("Time P1"), make_project("Time P2")
    task = make_task("Time task", project_id=p1["id"])
    r = client.post(f"{base()}/time-entries", json={
        "task_id": task["id"], "project_id": p2["id"], "minutes": 30},
        headers=H)
    assert r.status_code == 422
    r = client.post(f"{base()}/time-entries", json={
        "task_id": task["id"], "minutes": 30,
        "ended_at": "2999-01-01T00:00:00Z"}, headers=H)
    assert r.status_code == 422
    r = client.post(f"{base()}/time-entries", json={
        "task_id": task["id"], "started_at": "2000-01-01T00:00:00Z",
        "ended_at": "2027-01-01T00:00:00Z"}, headers=H)
    assert r.status_code == 422
    r = client.post(f"{base()}/time-entries/timer/start",
                    json={"task_id": task["id"]}, headers=H)
    assert r.status_code == 201, r.text
    entry_id = r.json()["id"]
    assert r.json()["task_title"] == "Time task"
    r = client.delete(f"{base()}/time-entries/{entry_id}", headers=H)
    assert r.status_code == 409
    r = client.post(f"{base()}/time-entries/timer/stop", headers=H)
    assert r.status_code == 200
    r = client.delete(f"{base()}/time-entries/{entry_id}", headers=H)
    assert r.status_code == 200


def test_recurring_spawn_skips_missed_slots():
    """Bug: completing a long-overdue recurring task spawned an
    already-overdue occurrence, forever."""
    setup()
    task = make_task("Ancient weekly", due_at="2020-01-01T00:00:00Z",
                     recurring_rule={"freq": "weekly", "interval": 1})
    r = client.post(f"{base()}/tasks/{task['id']}/complete", headers=H)
    assert r.status_code == 200, r.text
    spawned_id = r.json()["recurring_spawned_task_id"]
    assert spawned_id
    spawned = client.get(f"{base()}/tasks/{spawned_id}").json()
    due = datetime.fromisoformat(spawned["due_at"])
    assert due > datetime.now(timezone.utc)
    assert spawned["overdue"] is False


def test_filter_and_date_validation_and_limit():
    """Bugs: bad status filters silently returned []; bad dates on
    time-entries/timesheet 500'd; ?limit= (task picker) was ignored."""
    setup()
    make_task("Limit one")
    make_task("Limit two")
    assert client.get(f"{base()}/projects?status=banana").status_code == 422
    assert client.get("/api/v1/my-tasks?status=banana").status_code == 422
    assert client.get(f"{base()}/tasks?status=banana").status_code == 422
    assert client.get(f"{base()}/time-entries?date_from=nope").status_code == 422
    assert client.get(f"{base()}/timesheet?date_from=nope").status_code == 422
    r = client.get("/api/v1/tasks/calendar"
                   "?date_from=2027-02-01&date_to=2027-01-01")
    assert r.status_code == 422
    rows = client.get(f"{base()}/tasks?limit=1").json()
    assert len(rows) == 1
    assert client.get(f"{base()}/tasks?limit=0").status_code == 422


def test_attachment_content_type_canonicalized():
    """Bug: a .txt uploaded as text/html was stored/served as HTML."""
    setup()
    task = make_task("Attachment type")
    r = client.post(f"{base()}/tasks/{task['id']}/attachments",
                    files={"file": ("x.txt", b"<script>alert(1)</script>",
                                    "text/html")}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["content_type"] == "text/plain"


def test_whitespace_checklist_and_comment_rejected():
    setup()
    task = make_task("Whitespace children")
    r = client.post(f"{base()}/tasks/{task['id']}/checklist",
                    json={"title": " "}, headers=H)
    assert r.status_code == 422
    r = client.post(f"{base()}/tasks/{task['id']}/comments",
                    json={"body": "   "}, headers=H)
    assert r.status_code == 422
    r = client.post(f"{base()}/tasks/{task['id']}/comments",
                    json={"body": "  hello  "}, headers=H)
    assert r.status_code == 201 and r.json()["body"] == "hello"
