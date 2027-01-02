"""Phase 10 projects & tasks API.

Business-scoped, projects.view/edit permission-checked. Attachments are
stored on local disk under UPLOAD_DATA_DIR with generated keys (S3/MinIO
later behind the same storage_key); downloads recheck permission.
Profitability = collected payments linked via deal/subscription/invoices
minus time cost (hours x cost rate snapshot) minus linked expenses.
"""
import json
import mimetypes
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import (APIRouter, Depends, File, HTTPException, UploadFile)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user, get_membership, require_permission
from ..models import (Business, Company, ContactBusiness, Conversation, Deal,
                      Expense, Invoice, Membership, Payment, Project,
                      ProjectMember, ProjectStage, ProjectTemplate, Subscription,
                      Task, TaskAssignee, TaskAttachment, TaskChecklistItem,
                      TaskComment, TaskDependency, TimeEntry, User)
from ..permissions import has_permission
from ..project_service import (DEFAULT_STAGES, create_stages, create_task_record,
                               ensure_templates, instantiate_template, notify,
                               parse_mentions, scan_overdue_tasks,
                               spawn_recurring, validate_template_payload)
from .finance import collected_amount

router = APIRouter(tags=["projects"])
B = "/api/v1/businesses/{business_id}"
STATUSES = {"planned", "active", "on_hold", "done", "archived"}
TASK_STATUSES = {"open", "in_progress", "done", "cancelled"}
PRIORITIES = {"low", "normal", "high", "urgent"}
ALLOWED_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".txt", ".md",
               ".csv", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
               ".zip", ".mp3", ".mp4"}
ALLOWED_MIME_PREFIXES = ("image/", "text/", "audio/", "video/")
ALLOWED_MIMES = {"application/pdf", "application/zip", "application/msword",
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                 "application/vnd.ms-excel",
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                 "application/vnd.ms-powerpoint",
                 "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                 "application/octet-stream"}


def now():
    return datetime.now(timezone.utc)


def aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def iso(dt):
    return aware(dt).isoformat() if dt else None


# Money columns are 32-bit integers in Postgres; unbounded input used to
# 500 there (and render absurd budgets in the UI). Cap well below int32.
MAX_MINOR = 2_000_000_000
COLOR_PATTERN = r"^#[0-9A-Fa-f]{6}$"
CURRENCY_PATTERN = r"^[A-Za-z]{3}$"


def _strip_required(value):
    """Trim names/titles. Whitespace-only is rejected by the field's
    pattern=r"\S" (a ValueError here would carry a non-JSON-serializable
    ctx through the global validation handler and turn 422 into 500)."""
    return str(value).strip() if value is not None else value


def _json_list(raw) -> list:
    """Defensive JSON-column read: legacy/malformed values must not crash
    serialization or the frontend (labels.map on a string broke the UI)."""
    try:
        value = json.loads(raw or "[]")
    except (ValueError, TypeError):
        return []
    return value if isinstance(value, list) else []


def _json_dict(raw) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _reject_nulls(data: dict, fields: tuple[str, ...]):
    """Explicit null for a non-nullable column used to 500 at commit."""
    for field in fields:
        if field in data and data[field] is None:
            raise HTTPException(422, f"{field} must not be null")


def _check_date_order(start_at, due_at):
    if start_at and due_at and aware(start_at) > aware(due_at):
        raise HTTPException(422, "start_at must not be after due_at")


def _parse_dt(value: str, field: str) -> datetime:
    try:
        return aware(datetime.fromisoformat(value))
    except (ValueError, TypeError):
        raise HTTPException(422, f"{field} must be an ISO date/datetime")


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=240, pattern=r"\S")
    description: str | None = Field(default=None, max_length=5000)
    status: str = "planned"
    color: str = Field(default="#00B14F", pattern=COLOR_PATTERN)

    _name = field_validator("name")(_strip_required)
    owner_user_id: str | None = None
    member_user_ids: list[str] = []
    contact_business_id: str | None = None
    company_id: str | None = None
    deal_id: str | None = None
    subscription_id: str | None = None
    start_at: datetime | None = None
    due_at: datetime | None = None
    budget_minutes: int = Field(default=0, ge=0, le=10_000_000)
    budget_amount_minor: int = Field(default=0, ge=0, le=MAX_MINOR)
    hourly_rate_minor: int = Field(default=0, ge=0, le=MAX_MINOR)
    cost_rate_minor: int = Field(default=0, ge=0, le=MAX_MINOR)
    currency: str = Field(default="EUR", pattern=CURRENCY_PATTERN)


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=240, pattern=r"\S")
    description: str | None = Field(default=None, max_length=5000)
    status: str | None = None
    color: str | None = Field(default=None, pattern=COLOR_PATTERN)
    _name = field_validator("name")(_strip_required)
    owner_user_id: str | None = None
    member_user_ids: list[str] | None = None
    contact_business_id: str | None = None
    company_id: str | None = None
    deal_id: str | None = None
    subscription_id: str | None = None
    start_at: datetime | None = None
    due_at: datetime | None = None
    budget_minutes: int | None = Field(default=None, ge=0, le=10_000_000)
    budget_amount_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    hourly_rate_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    cost_rate_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    currency: str | None = Field(default=None, pattern=CURRENCY_PATTERN)


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200, pattern=r"\S")
    _name = field_validator("name")(_strip_required)
    description: str | None = Field(default=None, max_length=2000)
    stages: list[dict] = []
    tasks: list[dict] = []


class InstantiateIn(BaseModel):
    name: str | None = Field(default=None, max_length=240, pattern=r"\S")
    contact_business_id: str | None = None
    company_id: str | None = None
    deal_id: str | None = None
    subscription_id: str | None = None
    owner_user_id: str | None = None
    start_at: datetime | None = None
    # The UI always sent due_at; it was silently dropped (no such field).
    due_at: datetime | None = None
    _name = field_validator("name")(_strip_required)


class FromDealIn(BaseModel):
    template_id: str | None = None
    template_key: str | None = None
    name: str | None = Field(default=None, max_length=240, pattern=r"\S")
    owner_user_id: str | None = None
    _name = field_validator("name")(_strip_required)


class StageIn(BaseModel):
    name: str = Field(min_length=1, max_length=160, pattern=r"\S")
    color: str = Field(default="#9CA3AF", pattern=COLOR_PATTERN)
    is_done: bool = False
    _name = field_validator("name")(_strip_required)


class StagePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160, pattern=r"\S")
    color: str | None = Field(default=None, pattern=COLOR_PATTERN)
    is_done: bool | None = None
    _name = field_validator("name")(_strip_required)


class ReorderIn(BaseModel):
    stage_ids: list[str]


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=300, pattern=r"\S")
    _title = field_validator("title")(_strip_required)
    description: str | None = Field(default=None, max_length=10000)
    project_id: str | None = None
    stage_id: str | None = None
    parent_task_id: str | None = None
    contact_business_id: str | None = None
    company_id: str | None = None
    deal_id: str | None = None
    conversation_id: str | None = None
    status: str = "open"
    priority: str = "normal"
    start_at: datetime | None = None
    due_at: datetime | None = None
    estimate_minutes: int = Field(default=0, ge=0, le=1_000_000)
    labels: list[str] = []
    custom_fields: dict = {}
    recurring_rule: dict | None = None
    assignee_ids: list[str] = []


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300, pattern=r"\S")
    _title = field_validator("title")(_strip_required)
    description: str | None = Field(default=None, max_length=10000)
    project_id: str | None = None
    stage_id: str | None = None
    contact_business_id: str | None = None
    company_id: str | None = None
    deal_id: str | None = None
    conversation_id: str | None = None
    status: str | None = None
    priority: str | None = None
    start_at: datetime | None = None
    due_at: datetime | None = None
    estimate_minutes: int | None = Field(default=None, ge=0, le=1_000_000)
    labels: list[str] | None = None
    custom_fields: dict | None = None
    recurring_rule: dict | None = None
    assignee_ids: list[str] | None = None
    sort_order: int | None = None


class MoveTaskIn(BaseModel):
    stage_id: str
    sort_order: int | None = None


class ChecklistIn(BaseModel):
    title: str = Field(min_length=1, max_length=300, pattern=r"\S")
    _title = field_validator("title")(_strip_required)


class ChecklistPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300, pattern=r"\S")
    is_done: bool | None = None
    _title = field_validator("title")(_strip_required)


class DependencyIn(BaseModel):
    blocked_by_task_id: str


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000, pattern=r"\S")
    _body = field_validator("body")(_strip_required)
    mentioned_user_ids: list[str] = []


class TimeIn(BaseModel):
    task_id: str | None = None
    project_id: str | None = None
    minutes: int | None = Field(default=None, ge=1, le=100_000)
    started_at: datetime | None = None
    ended_at: datetime | None = None
    billable: bool = True
    hourly_rate_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    cost_rate_minor: int | None = Field(default=None, ge=0, le=MAX_MINOR)
    currency: str | None = Field(default=None, pattern=CURRENCY_PATTERN)
    notes: str | None = Field(default=None, max_length=500)


class TimerStartIn(BaseModel):
    task_id: str | None = None
    project_id: str | None = None
    billable: bool = True
    notes: str | None = Field(default=None, max_length=500)


# ------------------------------------------------------------------ helpers
def user_name(db, uid_):
    u = db.get(User, uid_) if uid_ else None
    return u.name if u else None


def check_member(db, business_id, uid_):
    if uid_ and not db.query(Membership).filter_by(
            business_id=business_id, user_id=uid_).first():
        raise HTTPException(422, "User is not a member of this business")


def check_links(db, business_id, data: dict):
    """Referenced records must exist in this business (no cross-business)."""
    checks = [
        ("contact_business_id", ContactBusiness), ("company_id", Company),
        ("deal_id", Deal), ("subscription_id", Subscription),
        ("conversation_id", Conversation), ("project_id", Project),
    ]
    for field, model in checks:
        value = data.get(field)
        if value:
            row = db.query(model).filter_by(id=value, business_id=business_id).first()
            if not row or getattr(row, "deleted_at", None):
                raise HTTPException(422, f"{field} not found in this business")


def get_project(db, business_id, project_id) -> Project:
    p = db.query(Project).filter_by(id=project_id, business_id=business_id).first()
    if not p or p.deleted_at:
        raise HTTPException(404, "Project not found")
    return p


def get_task(db, business_id, task_id) -> Task:
    t = db.query(Task).filter_by(id=task_id, business_id=business_id).first()
    if not t or t.deleted_at:
        raise HTTPException(404, "Task not found")
    return t


def validate_task_fields(data: dict):
    if data.get("status") and data["status"] not in TASK_STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(TASK_STATUSES)}")
    if data.get("priority") and data["priority"] not in PRIORITIES:
        raise HTTPException(422, f"priority must be one of {sorted(PRIORITIES)}")
    labels = data.get("labels")
    if labels is not None:
        if len(labels) > 20 or any(not isinstance(x, str) or len(x) > 60 for x in labels):
            raise HTTPException(422, "labels: max 20 strings of 60 chars")
    cf = data.get("custom_fields")
    if cf is not None:
        if len(cf) > 30:
            raise HTTPException(422, "custom_fields: max 30 keys")
        for k, v in cf.items():
            if not re.fullmatch(r"[a-zA-Z0-9_]{1,60}", str(k)):
                raise HTTPException(422, f"custom field key invalid: {k}")
            if not isinstance(v, (str, int, float, bool, type(None))):
                raise HTTPException(422, "custom field values must be scalar")
            if isinstance(v, str) and len(v) > 500:
                raise HTTPException(422, "custom field value too long")
    rule = data.get("recurring_rule")
    if rule:
        if rule.get("freq") not in ("daily", "weekly", "monthly"):
            raise HTTPException(422, "recurring freq must be daily|weekly|monthly")
        interval = rule.get("interval", 1)
        if not isinstance(interval, int) or not 1 <= interval <= 52:
            raise HTTPException(422, "recurring interval must be 1-52")


def task_dict(db, t: Task, detail=False) -> dict:
    assignees = db.query(TaskAssignee).filter_by(task_id=t.id).all()
    checklist = (db.query(TaskChecklistItem).filter_by(task_id=t.id)
                 .order_by(TaskChecklistItem.sort_order).all())
    subtasks = (db.query(Task).filter_by(parent_task_id=t.id)
                .filter(Task.deleted_at.is_(None)).all())
    deps = db.query(TaskDependency).filter_by(task_id=t.id).all()
    blocked_open = []
    for d in deps:
        bt = db.get(Task, d.blocked_by_task_id)
        if bt and bt.status != "done" and not bt.deleted_at:
            blocked_open.append(bt.id)
    tracked = sum(e.duration_seconds for e in db.query(TimeEntry)
                  .filter_by(task_id=t.id).filter(TimeEntry.deleted_at.is_(None)).all()
                  if e.ended_at)
    running = db.query(TimeEntry).filter_by(task_id=t.id, ended_at=None) \
        .filter(TimeEntry.deleted_at.is_(None)).first()
    project = db.get(Project, t.project_id) if t.project_id else None
    stage = db.get(ProjectStage, t.stage_id) if t.stage_id else None
    out = {
        "id": t.id, "business_id": t.business_id,
        "business_name": (db.get(Business, t.business_id).name
                          if db.get(Business, t.business_id) else None),
        "project_id": t.project_id, "project_name": project.name if project else None,
        "stage_id": t.stage_id, "stage_name": stage.name if stage else None,
        "parent_task_id": t.parent_task_id,
        "contact_business_id": t.contact_business_id, "company_id": t.company_id,
        "deal_id": t.deal_id, "conversation_id": t.conversation_id,
        "title": t.title, "description": t.description, "status": t.status,
        "priority": t.priority, "start_at": iso(t.start_at), "due_at": iso(t.due_at),
        "estimate_minutes": t.estimate_minutes,
        "labels": [str(x) for x in _json_list(t.labels)],
        "custom_fields": _json_dict(t.custom_fields),
        "recurring_rule": (_json_dict(t.recurring_rule)
                           if t.recurring_rule else None) or None,
        "sort_order": t.sort_order, "source": t.source,
        "assignees": [{"user_id": a.user_id, "name": user_name(db, a.user_id)}
                      for a in assignees],
        "checklist_total": len(checklist),
        "checklist_done": len([c for c in checklist if c.is_done]),
        "subtask_total": len(subtasks),
        "subtask_done": len([s for s in subtasks if s.status == "done"]),
        "blocked_by": [d.blocked_by_task_id for d in deps],
        "is_blocked": bool(blocked_open),
        "tracked_seconds": tracked,
        "timer_running": bool(running),
        "overdue": bool(t.due_at and aware(t.due_at) < now()
                        and t.status in ("open", "in_progress")),
        "completed_at": iso(t.completed_at), "created_at": iso(t.created_at),
        "updated_at": iso(t.updated_at),
    }
    if detail:
        out["checklist"] = [{"id": c.id, "title": c.title, "is_done": c.is_done,
                             "sort_order": c.sort_order} for c in checklist]
        out["subtasks"] = [task_dict(db, s) for s in subtasks]
        out["dependencies"] = []
        for d in deps:
            bt = db.get(Task, d.blocked_by_task_id)
            out["dependencies"].append({
                "id": d.id, "blocked_by_task_id": d.blocked_by_task_id,
                "title": bt.title if bt else None,
                "status": bt.status if bt else None})
        out["comments"] = [{
            "id": c.id, "author_user_id": c.author_user_id,
            "author_name": user_name(db, c.author_user_id), "body": c.body,
            "mentioned_user_ids": [str(x) for x in _json_list(c.mentioned_user_ids)],
            "created_at": iso(c.created_at)}
            for c in db.query(TaskComment).filter_by(task_id=t.id)
            .order_by(TaskComment.created_at).all()]
        out["attachments"] = [attachment_dict(a) for a in
                              db.query(TaskAttachment).filter_by(task_id=t.id)
                              .filter(TaskAttachment.deleted_at.is_(None))
                              .order_by(TaskAttachment.created_at).all()]
        out["time_entries"] = [time_dict(db, e) for e in
                               db.query(TimeEntry).filter_by(task_id=t.id)
                               .filter(TimeEntry.deleted_at.is_(None))
                               .order_by(TimeEntry.started_at.desc()).all()]
    return out


def attachment_dict(a: TaskAttachment) -> dict:
    return {"id": a.id, "task_id": a.task_id, "filename": a.filename,
            "content_type": a.content_type, "size_bytes": a.size_bytes,
            "uploaded_by_user_id": a.uploaded_by_user_id,
            "created_at": iso(a.created_at),
            "download_path": f"/api/v1/businesses/{a.business_id}/tasks/"
                             f"{a.task_id}/attachments/{a.id}/download"}


def time_dict(db, e: TimeEntry) -> dict:
    running_seconds = None
    if not e.ended_at:
        running_seconds = max(0, int((now() - aware(e.started_at)).total_seconds()))
    task = db.get(Task, e.task_id) if e.task_id else None
    project = db.get(Project, e.project_id) if e.project_id else None
    return {"id": e.id, "business_id": e.business_id, "task_id": e.task_id,
            "task_title": task.title if task and not task.deleted_at else None,
            "project_id": e.project_id,
            "project_name": project.name if project else None,
            "user_id": e.user_id,
            "user_name": user_name(db, e.user_id),
            "started_at": iso(e.started_at), "ended_at": iso(e.ended_at),
            "duration_seconds": e.duration_seconds if e.ended_at else running_seconds,
            "is_running": e.ended_at is None, "billable": e.billable,
            "hourly_rate_minor": e.hourly_rate_minor,
            "cost_rate_minor": e.cost_rate_minor, "currency": e.currency,
            "notes": e.notes, "source": e.source}


def project_dict(db, p: Project, detail=False) -> dict:
    tasks = (db.query(Task).filter_by(project_id=p.id)
             .filter(Task.deleted_at.is_(None))
             .filter(Task.parent_task_id.is_(None)).all())
    done = [t for t in tasks if t.status == "done"]
    entries = (db.query(TimeEntry).filter_by(project_id=p.id)
               .filter(TimeEntry.deleted_at.is_(None), TimeEntry.ended_at.isnot(None)).all())
    tracked_seconds = sum(e.duration_seconds for e in entries)
    members = db.query(ProjectMember).filter_by(project_id=p.id).all()
    stages = (db.query(ProjectStage).filter_by(project_id=p.id)
              .order_by(ProjectStage.sort_order).all())
    out = {
        "id": p.id, "business_id": p.business_id,
        "business_name": (db.get(Business, p.business_id).name
                          if db.get(Business, p.business_id) else None),
        "name": p.name, "description": p.description, "status": p.status,
        "color": p.color, "owner_user_id": p.owner_user_id,
        "owner_name": user_name(db, p.owner_user_id),
        "contact_business_id": p.contact_business_id, "company_id": p.company_id,
        "deal_id": p.deal_id, "subscription_id": p.subscription_id,
        "template_id": p.template_id, "start_at": iso(p.start_at),
        "due_at": iso(p.due_at), "budget_minutes": p.budget_minutes,
        "budget_amount_minor": p.budget_amount_minor,
        "hourly_rate_minor": p.hourly_rate_minor,
        "cost_rate_minor": p.cost_rate_minor, "currency": p.currency,
        "source": p.source,
        "members": [{"user_id": m.user_id, "name": user_name(db, m.user_id),
                     "role": m.role} for m in members],
        "stages": [{"id": s.id, "name": s.name, "color": s.color,
                    "sort_order": s.sort_order, "is_done": s.is_done,
                    "task_count": len([t for t in tasks if t.stage_id == s.id])}
                   for s in stages],
        "task_total": len(tasks), "task_done": len(done),
        "progress_percent": round(len(done) * 100 / len(tasks)) if tasks else 0,
        "tracked_seconds": tracked_seconds,
        "tracked_minutes": tracked_seconds // 60,
        "estimate_minutes": sum(t.estimate_minutes for t in tasks),
        "overdue_tasks": len([t for t in tasks if t.due_at
                               and aware(t.due_at) < now()
                               and t.status in ("open", "in_progress")]),
        "created_at": iso(p.created_at), "updated_at": iso(p.updated_at),
    }
    if detail:
        out["profitability"] = profitability(db, p)
    return out


def profitability(db, p: Project) -> dict:
    """Collected linked revenue - time cost - linked expenses (per currency)."""
    payments = []
    if p.deal_id:
        payments += db.query(Payment).filter_by(
            business_id=p.business_id, deal_id=p.deal_id).all() \
            if hasattr(Payment, "deal_id") else []
    invoice_ids = set()
    if p.deal_id:
        invoice_ids |= {i.id for i in db.query(Invoice).filter_by(
            business_id=p.business_id, deal_id=p.deal_id).all()}
    if p.subscription_id:
        invoice_ids |= {i.id for i in db.query(Invoice).filter_by(
            business_id=p.business_id, subscription_id=p.subscription_id).all()}
    seen = {pay.id for pay in payments}
    for pay in db.query(Payment).filter_by(business_id=p.business_id).all():
        if pay.id in seen or pay.deleted_at:
            continue
        if (p.subscription_id and pay.subscription_id == p.subscription_id) or \
                (pay.invoice_id and pay.invoice_id in invoice_ids):
            payments.append(pay)
            seen.add(pay.id)
    collected: dict[str, int] = {}
    for pay in payments:
        if pay.deleted_at:
            continue
        collected[pay.currency] = collected.get(pay.currency, 0) + collected_amount(pay)
    entries = (db.query(TimeEntry).filter_by(project_id=p.id)
               .filter(TimeEntry.deleted_at.is_(None),
                       TimeEntry.ended_at.isnot(None)).all())
    time_cost: dict[str, int] = {}
    billable_value: dict[str, int] = {}
    for e in entries:
        time_cost[e.currency] = time_cost.get(e.currency, 0) + \
            e.duration_seconds * e.cost_rate_minor // 3600
        if e.billable:
            billable_value[e.currency] = billable_value.get(e.currency, 0) + \
                e.duration_seconds * e.hourly_rate_minor // 3600
    expenses: dict[str, int] = {}
    for exp in db.query(Expense).filter_by(business_id=p.business_id, project_id=p.id) \
            .filter(Expense.deleted_at.is_(None)) \
            .filter(Expense.status == "paid").all():  # paid only, like ledger profit
        expenses[exp.currency] = expenses.get(exp.currency, 0) + exp.amount_minor
    currencies = sorted(set(collected) | set(time_cost) | set(expenses)
                        | {p.currency})
    rows = []
    for cur in currencies:
        rows.append({
            "currency": cur, "collected_minor": collected.get(cur, 0),
            "time_cost_minor": time_cost.get(cur, 0),
            "expenses_minor": expenses.get(cur, 0),
            "billable_value_minor": billable_value.get(cur, 0),
            "profit_minor": collected.get(cur, 0) - time_cost.get(cur, 0)
            - expenses.get(cur, 0)})
    primary = next((r for r in rows if r["currency"] == p.currency), rows[0])
    return {"by_currency": rows, **primary,
            "tracked_seconds": sum(e.duration_seconds for e in entries),
            "budget_minutes": p.budget_minutes,
            "budget_amount_minor": p.budget_amount_minor,
            "method": "collected payments linked via deal/subscription/invoices "
                      "- time cost (hours x cost rate) - linked expenses"}


def project_detail(db, p: Project, role: str) -> dict:
    out = project_dict(db, p, detail=True)
    if not has_permission(role, "finance.view"):
        prof = out.get("profitability") or {}
        out["profitability"] = {"finance_access": False,
                                "tracked_seconds": prof.get("tracked_seconds", 0),
                                "budget_minutes": prof.get("budget_minutes", 0),
                                "method": "Money figures need finance.view"}
    else:
        out["profitability"]["finance_access"] = True
    return out


def _stop_running_timers(db, *, task_ids=(), project_id=None) -> int:
    """Deleting a task/project must not leave a timer running on a record
    that no longer exists (header pill kept counting, stop was confusing)."""
    q = (db.query(TimeEntry).filter(TimeEntry.ended_at.is_(None),
                                    TimeEntry.deleted_at.is_(None)))
    if project_id:
        q = q.filter((TimeEntry.project_id == project_id)
                     | (TimeEntry.task_id.in_(list(task_ids) or [""])))
    elif task_ids:
        q = q.filter(TimeEntry.task_id.in_(list(task_ids)))
    else:
        return 0
    stopped = 0
    for entry in q.all():
        entry.ended_at = now()
        entry.duration_seconds = max(
            1, int((entry.ended_at - aware(entry.started_at)).total_seconds()))
        stopped += 1
    return stopped


def _task_descendants(db, task_id: str) -> list[Task]:
    """All subtasks below a task (breadth-first, cycle-safe)."""
    out, seen, frontier = [], {task_id}, [task_id]
    while frontier:
        children = (db.query(Task).filter(Task.parent_task_id.in_(frontier))
                    .filter(Task.deleted_at.is_(None)).all())
        frontier = []
        for child in children:
            if child.id not in seen:
                seen.add(child.id)
                out.append(child)
                frontier.append(child.id)
    return out


def _apply_stage_completion(db, task, stage, actor_id):
    """Moving a task into a Done stage completes it (spawning the next
    recurring occurrence); moving it back out reopens it. One rule for
    board drag, stage-delete moves and create-in-stage."""
    spawned = None
    if stage is not None and stage.is_done and task.status != "done":
        task.status = "done"
        task.completed_at = now()
        task.completed_by_user_id = actor_id
        spawned = spawn_recurring(db, task, actor_id=actor_id)
    elif stage is not None and not stage.is_done and task.status == "done":
        task.status = "open"
        task.completed_at = None
        task.completed_by_user_id = None
    return spawned


def _sync_stage_to_status(db, task):
    """Status edited directly (drawer select / create with status=done):
    keep the board column in agreement instead of a done task sitting
    in To Do (or an open task sitting in Done)."""
    if not task.project_id:
        return
    stages = (db.query(ProjectStage).filter_by(project_id=task.project_id)
              .order_by(ProjectStage.sort_order).all())
    current = next((s for s in stages if s.id == task.stage_id), None)
    if task.status == "done" and not (current and current.is_done):
        done_stage = next((s for s in stages if s.is_done), None)
        if done_stage:
            task.stage_id = done_stage.id
    elif task.status != "done" and current and current.is_done:
        open_stage = next((s for s in stages if not s.is_done), None)
        if open_stage:
            task.stage_id = open_stage.id


# ---------------------------------------------------------------- templates
@router.get(B + "/project-templates")
def list_templates(business_id: str,
                   m: Membership = Depends(require_permission("projects.view")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    ensure_templates(db, business_id, user.id)
    db.commit()
    rows = (db.query(ProjectTemplate).filter_by(business_id=business_id)
            .filter(ProjectTemplate.deleted_at.is_(None))
            .order_by(ProjectTemplate.created_at).all())
    return [{"id": t.id, "business_id": t.business_id, "template_key": t.template_key,
             "name": t.name, "description": t.description,
             "stages": [x for x in _json_list(t.stages)
                        if isinstance(x, dict)],
             "tasks": [x for x in _json_list(t.tasks)
                       if isinstance(x, dict)], "source": t.source}
            for t in rows]


@router.post(B + "/project-templates", status_code=201)
def create_template(business_id: str, body: TemplateIn,
                    m: Membership = Depends(require_permission("projects.edit")),
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        stages, tasks = validate_template_payload(
            body.stages or DEFAULT_STAGES, body.tasks)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    key = re.sub(r"[^a-z0-9]+", "_", body.name.lower()).strip("_")[:70] or "template"
    if db.query(ProjectTemplate).filter_by(business_id=business_id, template_key=key).first():
        key = f"{key}_{uuid.uuid4().hex[:6]}"
    t = ProjectTemplate(business_id=business_id, template_key=key, name=body.name,
                        description=body.description,
                        stages=json.dumps(stages),
                        tasks=json.dumps(tasks), source="manual",
                        created_by_user_id=user.id)
    db.add(t)
    db.commit()
    return {"id": t.id, "template_key": t.template_key, "name": t.name,
            "description": t.description, "stages": json.loads(t.stages),
            "tasks": json.loads(t.tasks)}


@router.post(B + "/project-templates/{template_id}/instantiate", status_code=201)
def instantiate(business_id: str, template_id: str, body: InstantiateIn,
                m: Membership = Depends(require_permission("projects.edit")),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    ensure_templates(db, business_id, user.id)
    template = db.query(ProjectTemplate).filter_by(
        id=template_id, business_id=business_id).first() or \
        db.query(ProjectTemplate).filter_by(
            business_id=business_id, template_key=template_id).first()
    if not template or template.deleted_at:
        raise HTTPException(404, "Project template not found")
    data = body.model_dump(exclude_none=True)
    _check_date_order(body.start_at, body.due_at)
    check_links(db, business_id, data)
    check_member(db, business_id, body.owner_user_id)
    project = instantiate_template(db, business_id, template, actor_id=user.id, **data)
    audit(db, business_id=business_id, actor_id=user.id, action="project.created",
          entity_type="project", entity_id=project.id,
          details={"template": template.template_key})
    db.commit()
    return project_detail(db, project, m.role)


# ----------------------------------------------------------------- projects
@router.get(B + "/projects")
def list_projects(business_id: str, status: str | None = None,
                  contact_business_id: str | None = None,
                  m: Membership = Depends(require_permission("projects.view")),
                  db: Session = Depends(get_db)):
    if status and status not in STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(STATUSES)}")
    q = (db.query(Project).filter_by(business_id=business_id)
         .filter(Project.deleted_at.is_(None)))
    if status:
        q = q.filter_by(status=status)
    if contact_business_id:
        q = q.filter_by(contact_business_id=contact_business_id)
    return [project_dict(db, p) for p in q.order_by(Project.created_at.desc()).all()]


@router.get("/api/v1/projects")
def list_all_projects(user: User = Depends(current_user), db: Session = Depends(get_db)):
    memberships = db.query(Membership).filter_by(user_id=user.id).all()
    ids = [m.business_id for m in memberships if has_permission(m.role, "projects.view")]
    if not ids:
        return []
    rows = (db.query(Project).filter(Project.business_id.in_(ids))
            .filter(Project.deleted_at.is_(None))
            .order_by(Project.created_at.desc()).all())
    return [project_dict(db, p) for p in rows]


@router.post(B + "/projects", status_code=201)
def create_project(business_id: str, body: ProjectIn,
                   m: Membership = Depends(require_permission("projects.edit")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    if body.status not in STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(STATUSES)}")
    data = body.model_dump()
    members = data.pop("member_user_ids")
    _check_date_order(body.start_at, body.due_at)
    check_links(db, business_id, data)
    check_member(db, business_id, body.owner_user_id)
    for uid_ in members:
        check_member(db, business_id, uid_)
    # "Owner: Me" in the UI sends no owner; the creator IS the owner.
    # Previously owner_user_id stayed null and cards showed "No owner"
    # even though the creator was added as the owner member.
    data["owner_user_id"] = body.owner_user_id or user.id
    data["start_at"] = aware(data.get("start_at"))
    data["due_at"] = aware(data.get("due_at"))
    data["currency"] = data["currency"].upper()
    project = Project(business_id=business_id, source="manual",
                      created_by_user_id=user.id, **data)
    db.add(project)
    db.flush()
    create_stages(db, project, DEFAULT_STAGES)
    member_ids = dict.fromkeys([body.owner_user_id or user.id] + members)
    for uid_ in member_ids:
        if uid_:
            db.add(ProjectMember(business_id=business_id, project_id=project.id,
                                 user_id=uid_,
                                 role="owner" if uid_ == (body.owner_user_id or user.id)
                                 else "member"))
    audit(db, business_id=business_id, actor_id=user.id, action="project.created", entity_type="project", entity_id=project.id)
    db.commit()
    return project_detail(db, project, m.role)


@router.post(B + "/projects/from-deal/{deal_id}", status_code=201)
def project_from_deal(business_id: str, deal_id: str, body: FromDealIn,
                      m: Membership = Depends(require_permission("projects.edit")),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    deal = db.query(Deal).filter_by(id=deal_id, business_id=business_id) \
        .filter(Deal.deleted_at.is_(None)).first()
    if not deal:
        raise HTTPException(404, "Deal not found")
    existing = (db.query(Project).filter_by(business_id=business_id, deal_id=deal_id)
                .filter(Project.deleted_at.is_(None)).first())
    if existing:
        raise HTTPException(409, "A project already exists for this deal")
    ensure_templates(db, business_id, user.id)
    template = None
    if body.template_id:
        template = db.query(ProjectTemplate).filter_by(
            id=body.template_id, business_id=business_id).first()
    elif body.template_key:
        template = db.query(ProjectTemplate).filter_by(
            business_id=business_id, template_key=body.template_key).first()
    else:
        # Default by business slug.
        business = db.get(Business, business_id)
        key = {"khutbif-ai": "khutbif_mosque_onboarding",
               "sellwithmi": "sellwithmi_store_setup"}.get(
                   business.slug if business else "", "agency_website_project")
        template = db.query(ProjectTemplate).filter_by(
            business_id=business_id, template_key=key).first()
    if not template:
        raise HTTPException(422, "Project template not found in this business")
    check_member(db, business_id, body.owner_user_id)
    sub = (db.query(Subscription).filter_by(business_id=business_id, deal_id=deal_id)
           .filter(Subscription.deleted_at.is_(None)).first())
    project = instantiate_template(
        db, business_id, template, name=body.name or deal.title, actor_id=user.id,
        contact_business_id=deal.contact_business_id, company_id=deal.company_id,
        deal_id=deal.id, subscription_id=sub.id if sub else None,
        owner_user_id=body.owner_user_id or deal.owner_user_id or user.id,
        source="won_deal")
    project.currency = deal.currency
    audit(db, business_id=business_id, actor_id=user.id,
          action="project.created_from_deal", entity_type="project",
          entity_id=project.id,
          details={"deal_id": deal.id, "template": template.template_key})
    db.commit()
    return project_detail(db, project, m.role)


@router.get(B + "/projects/{project_id}")
def get_project_detail(business_id: str, project_id: str,
                       m: Membership = Depends(require_permission("projects.view")),
                       db: Session = Depends(get_db)):
    return project_detail(db, get_project(db, business_id, project_id), m.role)


@router.patch(B + "/projects/{project_id}")
def patch_project(business_id: str, project_id: str, body: ProjectPatch,
                  m: Membership = Depends(require_permission("projects.edit")),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = get_project(db, business_id, project_id)
    data = body.model_dump(exclude_unset=True)
    members = data.pop("member_user_ids", None)
    _reject_nulls(data, ("name", "status", "color", "currency",
                         "budget_minutes", "budget_amount_minor",
                         "hourly_rate_minor", "cost_rate_minor"))
    if "member_user_ids" in body.model_fields_set and members is None:
        raise HTTPException(422, "member_user_ids must not be null")
    _check_date_order(data.get("start_at", project.start_at),
                      data.get("due_at", project.due_at))
    if data.get("status") and data["status"] not in STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(STATUSES)}")
    check_links(db, business_id, {k: v for k, v in data.items() if v})
    check_member(db, business_id, data.get("owner_user_id"))
    for field, value in data.items():
        if field in ("start_at", "due_at"):
            value = aware(value)
        if field == "currency" and value:
            value = value.upper()
        setattr(project, field, value)
    if members is not None:
        for uid_ in members:
            check_member(db, business_id, uid_)
        # The owner is always a member; an empty list used to orphan
        # the project (no members at all, owner not among them).
        if project.owner_user_id and project.owner_user_id not in members:
            members = [project.owner_user_id, *members]
        db.query(ProjectMember).filter_by(project_id=project.id).delete()
        for uid_ in dict.fromkeys(members):
            db.add(ProjectMember(business_id=business_id, project_id=project.id,
                                 user_id=uid_,
                                 role="owner" if uid_ == project.owner_user_id else "member"))
    audit(db, business_id=business_id, actor_id=user.id, action="project.updated", entity_type="project", entity_id=project.id)
    db.commit()
    return project_detail(db, project, m.role)


@router.delete(B + "/projects/{project_id}")
def delete_project(business_id: str, project_id: str,
                   m: Membership = Depends(require_permission("projects.edit")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    project = get_project(db, business_id, project_id)
    # Cascade: its tasks used to survive as orphans in My Tasks / calendar
    # / task lists, pointing at a deleted project. Soft-delete them too
    # and stop any running timer on them.
    tasks = (db.query(Task).filter_by(project_id=project.id)
             .filter(Task.deleted_at.is_(None)).all())
    stopped = _stop_running_timers(
        db, task_ids=[t.id for t in tasks], project_id=project.id)
    moment = now()
    for task in tasks:
        task.deleted_at = moment
    project.deleted_at = moment
    project.status = "archived"
    audit(db, business_id=business_id, actor_id=user.id, action="project.deleted", entity_type="project", entity_id=project.id,
          details={"deleted_tasks": len(tasks), "stopped_timers": stopped})
    db.commit()
    return {"ok": True, "deleted_tasks": len(tasks),
            "stopped_timers": stopped}


@router.get(B + "/projects/{project_id}/board")
def project_board(business_id: str, project_id: str,
                  m: Membership = Depends(require_permission("projects.view")),
                  db: Session = Depends(get_db)):
    project = get_project(db, business_id, project_id)
    stages = (db.query(ProjectStage).filter_by(project_id=project.id)
              .order_by(ProjectStage.sort_order).all())
    tasks = (db.query(Task).filter_by(project_id=project.id)
             .filter(Task.deleted_at.is_(None), Task.parent_task_id.is_(None))
             .order_by(Task.sort_order, Task.created_at).all())
    # task_count includes subtasks: the stage manager's delete guard must
    # match the backend, which refuses to delete a stage holding any task.
    stage_counts: dict[str, int] = {}
    for (sid,) in (db.query(Task.stage_id)
                   .filter_by(project_id=project.id)
                   .filter(Task.deleted_at.is_(None),
                           Task.stage_id.isnot(None)).all()):
        stage_counts[sid] = stage_counts.get(sid, 0) + 1
    stage_ids = {s.id for s in stages}
    return {"project": project_detail(db, project, m.role),
            "stages": [{**{"id": s.id, "name": s.name, "color": s.color,
                           "sort_order": s.sort_order, "is_done": s.is_done,
                           "task_count": stage_counts.get(s.id, 0)},
                        "tasks": [task_dict(db, t) for t in tasks if t.stage_id == s.id]}
                       for s in stages],
            # A task whose stage vanished (legacy data) must still show.
            "unassigned_tasks": [task_dict(db, t) for t in tasks
                                 if t.stage_id not in stage_ids]}


@router.get(B + "/projects/{project_id}/profitability")
def project_profitability(business_id: str, project_id: str,
                          m: Membership = Depends(require_permission("projects.view")),
                          db: Session = Depends(get_db)):
    project = get_project(db, business_id, project_id)
    if not has_permission(m.role, "finance.view"):
        # Time/budget visible, money redacted without finance permission.
        entries = (db.query(TimeEntry).filter_by(project_id=project.id)
                   .filter(TimeEntry.deleted_at.is_(None),
                           TimeEntry.ended_at.isnot(None)).all())
        return {"finance_access": False,
                "tracked_seconds": sum(e.duration_seconds for e in entries),
                "budget_minutes": project.budget_minutes,
                "note": "Money figures require finance.view"}
    return {"finance_access": True, **profitability(db, project)}


# ------------------------------------------------------------------- stages
@router.post(B + "/projects/{project_id}/stages", status_code=201)
def add_stage(business_id: str, project_id: str, body: StageIn,
              m: Membership = Depends(require_permission("projects.edit")),
              db: Session = Depends(get_db)):
    project = get_project(db, business_id, project_id)
    last = (db.query(ProjectStage).filter_by(project_id=project.id)
            .order_by(ProjectStage.sort_order.desc()).first())
    stage = ProjectStage(business_id=business_id, project_id=project.id,
                         name=body.name, color=body.color, is_done=body.is_done,
                         sort_order=(last.sort_order + 1) if last else 0)
    db.add(stage)
    db.commit()
    return {"id": stage.id, "name": stage.name, "color": stage.color,
            "sort_order": stage.sort_order, "is_done": stage.is_done}


@router.patch(B + "/projects/{project_id}/stages/{stage_id}")
def patch_stage(business_id: str, project_id: str, stage_id: str, body: StagePatch,
                m: Membership = Depends(require_permission("projects.edit")),
                db: Session = Depends(get_db)):
    get_project(db, business_id, project_id)
    stage = db.query(ProjectStage).filter_by(
        id=stage_id, project_id=project_id, business_id=business_id).first()
    if not stage:
        raise HTTPException(404, "Stage not found")
    data = body.model_dump(exclude_unset=True)
    _reject_nulls(data, ("name", "color", "is_done"))
    for field, value in data.items():
        setattr(stage, field, value)
    db.commit()
    return {"id": stage.id, "name": stage.name, "color": stage.color,
            "sort_order": stage.sort_order, "is_done": stage.is_done}


@router.post(B + "/projects/{project_id}/stages/reorder")
def reorder_stages(business_id: str, project_id: str, body: ReorderIn,
                   m: Membership = Depends(require_permission("projects.edit")),
                   db: Session = Depends(get_db)):
    get_project(db, business_id, project_id)
    stages = {s.id: s for s in db.query(ProjectStage)
              .filter_by(project_id=project_id, business_id=business_id).all()}
    if len(body.stage_ids) != len(set(body.stage_ids)) \
            or set(body.stage_ids) != set(stages):
        raise HTTPException(422, "stage_ids must contain every stage exactly once")
    for idx, sid in enumerate(body.stage_ids):
        stages[sid].sort_order = idx
    db.commit()
    return {"ok": True, "stage_ids": body.stage_ids}


@router.delete(B + "/projects/{project_id}/stages/{stage_id}")
def delete_stage(business_id: str, project_id: str, stage_id: str,
                 move_to_stage_id: str | None = None,
                 m: Membership = Depends(require_permission("projects.edit")),
                 user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    get_project(db, business_id, project_id)
    stage = db.query(ProjectStage).filter_by(
        id=stage_id, project_id=project_id, business_id=business_id).first()
    if not stage:
        raise HTTPException(404, "Stage not found")
    if db.query(ProjectStage).filter_by(project_id=project_id).count() <= 1:
        raise HTTPException(422, "A project needs at least one stage")
    tasks = db.query(Task).filter_by(stage_id=stage_id) \
        .filter(Task.deleted_at.is_(None)).all()
    if tasks:
        if not move_to_stage_id:
            raise HTTPException(409, "Stage has tasks; provide move_to_stage_id")
        target = db.query(ProjectStage).filter_by(
            id=move_to_stage_id, project_id=project_id, business_id=business_id).first()
        if not target or target.id == stage_id:
            raise HTTPException(422, "move_to_stage_id must be another stage of this project")
        for t in tasks:
            t.stage_id = target.id
            # Same completion rule as dragging onto the board: the UI
            # promised "moved into Done = completed" but this path
            # left tasks open in the Done column.
            _apply_stage_completion(db, t, target, user.id)
    # Soft-deleted tasks still reference the stage; clear them so the
    # hard stage delete cannot hit a foreign-key violation.
    for t in db.query(Task).filter_by(stage_id=stage_id) \
            .filter(Task.deleted_at.isnot(None)).all():
        t.stage_id = None
    db.delete(stage)
    db.flush()
    remaining = (db.query(ProjectStage).filter_by(project_id=project_id)
                 .order_by(ProjectStage.sort_order).all())
    for idx, s in enumerate(remaining):
        s.sort_order = idx
    db.commit()
    return {"ok": True, "moved_tasks": len(tasks)}


# -------------------------------------------------------------------- tasks
def _validate_task_links(db, business_id, data):
    """Validate links; returns the stage row (or None) for adoption."""
    check_links(db, business_id, data)
    stage = None
    if data.get("stage_id"):
        stage = db.query(ProjectStage).filter_by(
            id=data["stage_id"], business_id=business_id).first()
        if not stage:
            raise HTTPException(422, "stage_id not found in this business")
        if data.get("project_id") and stage.project_id != data["project_id"]:
            raise HTTPException(422, "stage does not belong to the project")
    if data.get("parent_task_id"):
        parent = db.query(Task).filter_by(
            id=data["parent_task_id"], business_id=business_id).first()
        if not parent or parent.deleted_at:
            raise HTTPException(422, "parent_task_id not found in this business")
    for uid_ in data.get("assignee_ids") or []:
        check_member(db, business_id, uid_)
    return stage


@router.get(B + "/tasks")
def list_tasks(business_id: str, project_id: str | None = None,
               contact_business_id: str | None = None, deal_id: str | None = None,
               status: str | None = None, assignee_id: str | None = None,
               search: str | None = None, overdue: bool = False,
               limit: int | None = None,
               m: Membership = Depends(require_permission("projects.view")),
               db: Session = Depends(get_db)):
    if status and status not in TASK_STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(TASK_STATUSES)}")
    if limit is not None and not 1 <= limit <= 1000:
        raise HTTPException(422, "limit must be 1-1000")
    q = (db.query(Task).filter_by(business_id=business_id)
         .filter(Task.deleted_at.is_(None)))
    if project_id:
        q = q.filter_by(project_id=project_id)
    if contact_business_id:
        q = q.filter_by(contact_business_id=contact_business_id)
    if deal_id:
        q = q.filter_by(deal_id=deal_id)
    if status:
        q = q.filter_by(status=status)
    if search:
        escaped = (search.replace("\\", "\\\\").replace("%", "\\%")
                   .replace("_", "\\_"))
        q = q.filter(Task.title.ilike(f"%{escaped}%", escape="\\"))
    rows = q.order_by(Task.due_at.is_(None), Task.due_at, Task.created_at).all()
    if assignee_id:
        ids = {a.task_id for a in db.query(TaskAssignee)
               .filter_by(business_id=business_id, user_id=assignee_id).all()}
        rows = [t for t in rows if t.id in ids]
    if overdue:
        rows = [t for t in rows if t.due_at and aware(t.due_at) < now()
                and t.status in ("open", "in_progress")]
    # The task picker always sent ?limit=200; it was silently ignored and
    # every task in the business was serialized (N+1 each) on drawer open.
    if limit is not None:
        rows = rows[:limit]
    return [task_dict(db, t) for t in rows]


@router.get("/api/v1/my-tasks")
def my_tasks(status: str | None = None, user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    if status and status not in TASK_STATUSES:
        raise HTTPException(422, f"status must be one of {sorted(TASK_STATUSES)}")
    memberships = db.query(Membership).filter_by(user_id=user.id).all()
    ids = [m.business_id for m in memberships if has_permission(m.role, "projects.view")]
    if not ids:
        return []
    task_ids = {a.task_id for a in db.query(TaskAssignee)
                .filter(TaskAssignee.business_id.in_(ids),
                        TaskAssignee.user_id == user.id).all()}
    q = (db.query(Task).filter(Task.id.in_(task_ids), Task.business_id.in_(ids))
         .filter(Task.deleted_at.is_(None)))
    if status:
        q = q.filter_by(status=status)
    rows = q.order_by(Task.due_at.is_(None), Task.due_at, Task.created_at).all()
    return [task_dict(db, t) for t in rows]


@router.get("/api/v1/tasks/calendar")
def tasks_calendar(date_from: str, date_to: str,
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    start = _parse_dt(date_from, "date_from")
    end = _parse_dt(date_to, "date_to")
    if end <= start:
        raise HTTPException(422, "date_to must be after date_from")
    if (end - start).days > 366:
        raise HTTPException(422, "calendar range must be at most 366 days")
    memberships = db.query(Membership).filter_by(user_id=user.id).all()
    ids = [m.business_id for m in memberships if has_permission(m.role, "projects.view")]
    if not ids:
        return []
    rows = (db.query(Task).filter(Task.business_id.in_(ids))
            .filter(Task.deleted_at.is_(None), Task.due_at.isnot(None),
                    Task.due_at >= start, Task.due_at < end)
            .order_by(Task.due_at).all())
    return [task_dict(db, t) for t in rows]


@router.post(B + "/tasks", status_code=201)
def create_task(business_id: str, body: TaskIn,
                m: Membership = Depends(require_permission("projects.edit")),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    data = body.model_dump()
    validate_task_fields(data)
    _check_date_order(body.start_at, body.due_at)
    stage = _validate_task_links(db, business_id, data)
    if stage is not None and not data.get("project_id"):
        # A stage implies its project; otherwise the task was standalone
        # with a stage and invisible on that project's board.
        data["project_id"] = stage.project_id
    task = create_task_record(db, business_id, actor_id=user.id, source="manual", **data)
    if task.status == "done":
        task.completed_at = now()
        task.completed_by_user_id = user.id
        _sync_stage_to_status(db, task)
    elif stage is not None and stage.is_done:
        _apply_stage_completion(db, task, stage, user.id)
    audit(db, business_id=business_id, actor_id=user.id, action="task.created", entity_type="task", entity_id=task.id)
    db.commit()
    return task_dict(db, task, detail=True)


@router.get(B + "/tasks/{task_id}")
def get_task_detail(business_id: str, task_id: str,
                    m: Membership = Depends(require_permission("projects.view")),
                    db: Session = Depends(get_db)):
    return task_dict(db, get_task(db, business_id, task_id), detail=True)


@router.patch(B + "/tasks/{task_id}")
def patch_task(business_id: str, task_id: str, body: TaskPatch,
               m: Membership = Depends(require_permission("projects.edit")),
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, business_id, task_id)
    data = body.model_dump(exclude_unset=True)
    validate_task_fields(data)
    _reject_nulls(data, ("title", "status", "priority", "estimate_minutes",
                         "sort_order"))
    if "assignee_ids" in body.model_fields_set \
            and data.get("assignee_ids") is None:
        raise HTTPException(422, "assignee_ids must not be null")
    _check_date_order(data.get("start_at", task.start_at),
                      data.get("due_at", task.due_at))
    # Project/stage coherence: clearing the project clears its stage
    # (was: standalone task still showing the old project's stage);
    # moving to another project without a stage lands in its first
    # stage (was: 422 because the merged old stage mismatched).
    if "project_id" in data and data["project_id"] != task.project_id:
        if data["project_id"] is None:
            if data.get("stage_id"):
                raise HTTPException(
                    422, "stage_id requires a project_id")
            data["stage_id"] = None
        elif "stage_id" not in data:
            first = (db.query(ProjectStage)
                     .filter_by(project_id=data["project_id"])
                     .order_by(ProjectStage.sort_order).first())
            data["stage_id"] = first.id if first else None
    merged = {"project_id": data.get("project_id", task.project_id),
              "stage_id": data.get("stage_id", task.stage_id),
              "contact_business_id": data.get("contact_business_id",
                                              task.contact_business_id),
              "company_id": data.get("company_id", task.company_id),
              "deal_id": data.get("deal_id", task.deal_id),
              "conversation_id": data.get("conversation_id", task.conversation_id),
              "assignee_ids": data.get("assignee_ids") or []}
    _validate_task_links(db, business_id, merged)
    assignees = data.pop("assignee_ids", None)
    was_done = task.status == "done"
    for field, value in data.items():
        if field in ("start_at", "due_at"):
            value = aware(value)
            if field == "due_at" and value != aware(task.due_at):
                task.overdue_notified_at = None
        elif field == "labels":
            value = json.dumps(value or [])
        elif field == "custom_fields":
            value = json.dumps(value or {})
        elif field == "recurring_rule":
            value = json.dumps(value) if value else None
        setattr(task, field, value)
    if assignees is not None:
        old = {a.user_id for a in db.query(TaskAssignee).filter_by(task_id=task.id).all()}
        db.query(TaskAssignee).filter_by(task_id=task.id).delete()
        for uid_ in dict.fromkeys(assignees):
            db.add(TaskAssignee(business_id=business_id, task_id=task.id, user_id=uid_))
            if uid_ not in old and uid_ != user.id:
                notify(db, business_id, uid_, "task_assigned",
                       f"Task assigned: {task.title}", entity_id=task.id)
    spawned = None
    if task.status == "done" and not was_done:
        task.completed_at = now()
        task.completed_by_user_id = user.id
        spawned = spawn_recurring(db, task, actor_id=user.id)
    elif task.status != "done":
        task.completed_at = None
        task.completed_by_user_id = None
    if "status" in data and "stage_id" not in body.model_fields_set:
        _sync_stage_to_status(db, task)
    audit(db, business_id=business_id, actor_id=user.id, action="task.updated", entity_type="task", entity_id=task.id)
    db.commit()
    out = task_dict(db, task, detail=True)
    out["recurring_spawned_task_id"] = spawned.id if spawned else None
    return out


@router.post(B + "/tasks/{task_id}/move")
def move_task(business_id: str, task_id: str, body: MoveTaskIn,
              m: Membership = Depends(require_permission("projects.edit")),
              user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, business_id, task_id)
    stage = db.query(ProjectStage).filter_by(
        id=body.stage_id, business_id=business_id).first()
    if not stage:
        raise HTTPException(422, "stage_id not found in this business")
    if task.project_id and stage.project_id != task.project_id:
        raise HTTPException(422, "stage does not belong to the task project")
    task.stage_id = stage.id
    if not task.project_id:
        task.project_id = stage.project_id
    if body.sort_order is not None:
        task.sort_order = body.sort_order
    spawned = _apply_stage_completion(db, task, stage, user.id)
    db.commit()
    out = task_dict(db, task, detail=True)
    out["recurring_spawned_task_id"] = spawned.id if spawned else None
    return out


@router.post(B + "/tasks/{task_id}/complete")
def complete_task(business_id: str, task_id: str,
                  m: Membership = Depends(require_permission("projects.edit")),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, business_id, task_id)
    spawned = None
    if task.status != "done":
        task.status = "done"
        task.completed_at = now()
        task.completed_by_user_id = user.id
        if task.project_id:
            done_stage = (db.query(ProjectStage)
                          .filter_by(project_id=task.project_id, is_done=True)
                          .order_by(ProjectStage.sort_order).first())
            if done_stage:
                task.stage_id = done_stage.id
        spawned = spawn_recurring(db, task, actor_id=user.id)
    db.commit()
    out = task_dict(db, task, detail=True)
    out["recurring_spawned_task_id"] = spawned.id if spawned else None
    return out


@router.delete(B + "/tasks/{task_id}")
def delete_task(business_id: str, task_id: str,
                m: Membership = Depends(require_permission("projects.edit")),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, business_id, task_id)
    # Cascade to subtasks (they used to survive as orphans on the board),
    # stop running timers on any of them, and drop dependency rows so
    # other tasks are not "blocked by" a deleted task forever.
    descendants = _task_descendants(db, task.id)
    all_ids = [task.id] + [t.id for t in descendants]
    stopped = _stop_running_timers(db, task_ids=all_ids)
    db.query(TaskDependency).filter(
        (TaskDependency.task_id.in_(all_ids))
        | (TaskDependency.blocked_by_task_id.in_(all_ids))).delete(
            synchronize_session=False)
    moment = now()
    task.deleted_at = moment
    for child in descendants:
        child.deleted_at = moment
    audit(db, business_id=business_id, actor_id=user.id, action="task.deleted", entity_type="task", entity_id=task.id,
          details={"deleted_subtasks": len(descendants),
                   "stopped_timers": stopped})
    db.commit()
    return {"ok": True, "deleted_subtasks": len(descendants),
            "stopped_timers": stopped}


@router.post(B + "/tasks/{task_id}/subtasks", status_code=201)
def create_subtask(business_id: str, task_id: str, body: TaskIn,
                   m: Membership = Depends(require_permission("projects.edit")),
                   user: User = Depends(current_user), db: Session = Depends(get_db)):
    parent = get_task(db, business_id, task_id)
    data = body.model_dump()
    data.update({"parent_task_id": parent.id,
                 "project_id": data.get("project_id") or parent.project_id,
                 "stage_id": data.get("stage_id") or parent.stage_id,
                 "contact_business_id": data.get("contact_business_id")
                 or parent.contact_business_id,
                 "company_id": data.get("company_id") or parent.company_id,
                 "deal_id": data.get("deal_id") or parent.deal_id})
    validate_task_fields(data)
    _check_date_order(body.start_at, body.due_at)
    _validate_task_links(db, business_id, data)
    task = create_task_record(db, business_id, actor_id=user.id, source="manual", **data)
    if task.status == "done":
        task.completed_at = now()
        task.completed_by_user_id = user.id
    db.commit()
    return task_dict(db, task, detail=True)


# ------------------------------------------------------- checklist/comments
@router.post(B + "/tasks/{task_id}/checklist", status_code=201)
def add_checklist(business_id: str, task_id: str, body: ChecklistIn,
                  m: Membership = Depends(require_permission("projects.edit")),
                  db: Session = Depends(get_db)):
    task = get_task(db, business_id, task_id)
    last = (db.query(TaskChecklistItem).filter_by(task_id=task.id)
            .order_by(TaskChecklistItem.sort_order.desc()).first())
    item = TaskChecklistItem(business_id=business_id, task_id=task.id,
                             title=body.title,
                             sort_order=(last.sort_order + 1) if last else 0)
    db.add(item)
    db.commit()
    return {"id": item.id, "title": item.title, "is_done": item.is_done,
            "sort_order": item.sort_order}


@router.patch(B + "/tasks/{task_id}/checklist/{item_id}")
def patch_checklist(business_id: str, task_id: str, item_id: str,
                    body: ChecklistPatch,
                    m: Membership = Depends(require_permission("projects.edit")),
                    db: Session = Depends(get_db)):
    get_task(db, business_id, task_id)
    item = db.query(TaskChecklistItem).filter_by(
        id=item_id, task_id=task_id, business_id=business_id).first()
    if not item:
        raise HTTPException(404, "Checklist item not found")
    data = body.model_dump(exclude_unset=True)
    _reject_nulls(data, ("title", "is_done"))
    for field, value in data.items():
        setattr(item, field, value)
    db.commit()
    return {"id": item.id, "title": item.title, "is_done": item.is_done,
            "sort_order": item.sort_order}


@router.delete(B + "/tasks/{task_id}/checklist/{item_id}")
def delete_checklist(business_id: str, task_id: str, item_id: str,
                     m: Membership = Depends(require_permission("projects.edit")),
                     db: Session = Depends(get_db)):
    get_task(db, business_id, task_id)
    item = db.query(TaskChecklistItem).filter_by(
        id=item_id, task_id=task_id, business_id=business_id).first()
    if not item:
        raise HTTPException(404, "Checklist item not found")
    db.delete(item)
    db.commit()
    return {"ok": True}


def _would_cycle(db, task_id: str, blocked_by_id: str) -> bool:
    """Adding task blocked-by X cycles if X (transitively) is blocked by task."""
    stack, seen = [blocked_by_id], set()
    while stack:
        current = stack.pop()
        if current == task_id:
            return True
        if current in seen:
            continue
        seen.add(current)
        stack.extend(d.blocked_by_task_id for d in
                     db.query(TaskDependency).filter_by(task_id=current).all())
    return False


@router.post(B + "/tasks/{task_id}/dependencies", status_code=201)
def add_dependency(business_id: str, task_id: str, body: DependencyIn,
                   m: Membership = Depends(require_permission("projects.edit")),
                   db: Session = Depends(get_db)):
    task = get_task(db, business_id, task_id)
    blocker = get_task(db, business_id, body.blocked_by_task_id)
    if blocker.id == task.id:
        raise HTTPException(422, "A task cannot block itself")
    if _would_cycle(db, task.id, blocker.id):
        raise HTTPException(422, "Dependency would create a cycle")
    existing = db.query(TaskDependency).filter_by(
        task_id=task.id, blocked_by_task_id=blocker.id).first()
    if existing:
        return {"id": existing.id, "task_id": task.id,
                "blocked_by_task_id": blocker.id}
    dep = TaskDependency(business_id=business_id, task_id=task.id,
                         blocked_by_task_id=blocker.id)
    db.add(dep)
    db.commit()
    return {"id": dep.id, "task_id": task.id, "blocked_by_task_id": blocker.id}


@router.delete(B + "/tasks/{task_id}/dependencies/{dependency_id}")
def delete_dependency(business_id: str, task_id: str, dependency_id: str,
                      m: Membership = Depends(require_permission("projects.edit")),
                      db: Session = Depends(get_db)):
    get_task(db, business_id, task_id)
    dep = db.query(TaskDependency).filter_by(
        id=dependency_id, task_id=task_id, business_id=business_id).first()
    if not dep:
        raise HTTPException(404, "Dependency not found")
    db.delete(dep)
    db.commit()
    return {"ok": True}


@router.post(B + "/tasks/{task_id}/comments", status_code=201)
def add_comment(business_id: str, task_id: str, body: CommentIn,
                m: Membership = Depends(require_permission("projects.edit")),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    task = get_task(db, business_id, task_id)
    mentions = parse_mentions(db, business_id, body.body, body.mentioned_user_ids)
    comment = TaskComment(business_id=business_id, task_id=task.id,
                          author_user_id=user.id, body=body.body,
                          mentioned_user_ids=json.dumps(mentions))
    db.add(comment)
    db.flush()
    for uid_ in mentions:
        if uid_ != user.id:
            notify(db, business_id, uid_, "task_mention",
                   f"Mentioned on task: {task.title}",
                   body=body.body[:300], entity_id=task.id)
    db.commit()
    return {"id": comment.id, "author_user_id": user.id,
            "author_name": user.name, "body": comment.body,
            "mentioned_user_ids": mentions, "created_at": iso(comment.created_at)}


@router.post(B + "/tasks/scan-overdue")
def scan_overdue(business_id: str,
                 m: Membership = Depends(require_permission("projects.edit")),
                 db: Session = Depends(get_db)):
    return scan_overdue_tasks(db, business_id)


# --------------------------------------------------------------- attachments
def _upload_root() -> Path:
    root = Path(get_settings().upload_data_dir)
    if not root.is_absolute():
        root = Path(__file__).resolve().parents[2] / root
    root.mkdir(parents=True, exist_ok=True)
    return root


@router.post(B + "/tasks/{task_id}/attachments", status_code=201)
async def upload_attachment(business_id: str, task_id: str,
                            file: UploadFile = File(...),
                            m: Membership = Depends(require_permission("projects.edit")),
                            user: User = Depends(current_user),
                            db: Session = Depends(get_db)):
    task = get_task(db, business_id, task_id)
    filename = Path(file.filename or "upload").name[:300]
    ext = Path(filename).suffix.lower()
    content_type = (file.content_type or
                    mimetypes.guess_type(filename)[0] or
                    "application/octet-stream").lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(422, f"File type {ext or '(none)'} is not allowed")
    if content_type not in ALLOWED_MIMES and not content_type.startswith(
            ALLOWED_MIME_PREFIXES):
        raise HTTPException(422, f"Content type {content_type} is not allowed")
    # Store the canonical type for the extension, never the uploader's
    # claim (a .txt uploaded as text/html was stored and served as HTML).
    content_type = {
        ".pdf": "application/pdf", ".png": "image/png",
        ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
        ".webp": "image/webp", ".txt": "text/plain", ".md": "text/markdown",
        ".csv": "text/csv", ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument"
                 ".wordprocessingml.document",
        ".xls": "application/vnd.ms-excel",
        ".xlsx": "application/vnd.openxmlformats-officedocument"
                 ".spreadsheetml.sheet",
        ".ppt": "application/vnd.ms-powerpoint",
        ".pptx": "application/vnd.openxmlformats-officedocument"
                 ".presentationml.presentation",
        ".zip": "application/zip", ".mp3": "audio/mpeg",
        ".mp4": "video/mp4",
    }[ext]
    max_bytes = get_settings().upload_max_bytes
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(413, f"File exceeds {max_bytes // (1024 * 1024)} MB limit")
    if not data:
        raise HTTPException(422, "File is empty")
    # Basic content sniffing for images/PDF; never trust extension alone.
    if ext == ".pdf" and not data.startswith(b"%PDF"):
        raise HTTPException(422, "File content does not match PDF")
    if ext == ".png" and not data.startswith(b"\x89PNG"):
        raise HTTPException(422, "File content does not match PNG")
    if ext in (".jpg", ".jpeg") and not data.startswith(b"\xff\xd8"):
        raise HTTPException(422, "File content does not match JPEG")
    storage_key = f"{business_id}/{task.id}/{uuid.uuid4().hex}{ext}"
    dest = _upload_root() / storage_key
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    att = TaskAttachment(business_id=business_id, task_id=task.id,
                         filename=filename, content_type=content_type,
                         size_bytes=len(data), storage_key=storage_key,
                         uploaded_by_user_id=user.id)
    db.add(att)
    audit(db, business_id=business_id, actor_id=user.id,
          action="task.attachment_uploaded", entity_type="task",
          entity_id=task.id,
          details={"filename": filename, "size_bytes": len(data)})
    db.commit()
    return attachment_dict(att)


@router.get(B + "/tasks/{task_id}/attachments/{attachment_id}/download")
def download_attachment(business_id: str, task_id: str, attachment_id: str,
                        m: Membership = Depends(require_permission("projects.view")),
                        db: Session = Depends(get_db)):
    get_task(db, business_id, task_id)
    att = db.query(TaskAttachment).filter_by(
        id=attachment_id, task_id=task_id, business_id=business_id) \
        .filter(TaskAttachment.deleted_at.is_(None)).first()
    if not att:
        raise HTTPException(404, "Attachment not found")
    root = _upload_root().resolve()
    path = (root / att.storage_key).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(404, "Attachment file missing")
    return FileResponse(path, media_type=att.content_type,
                        filename=att.filename,
                        content_disposition_type="attachment")


@router.delete(B + "/tasks/{task_id}/attachments/{attachment_id}")
def delete_attachment(business_id: str, task_id: str, attachment_id: str,
                      m: Membership = Depends(require_permission("projects.edit")),
                      user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    get_task(db, business_id, task_id)
    att = db.query(TaskAttachment).filter_by(
        id=attachment_id, task_id=task_id, business_id=business_id) \
        .filter(TaskAttachment.deleted_at.is_(None)).first()
    if not att:
        raise HTTPException(404, "Attachment not found")
    att.deleted_at = now()
    audit(db, business_id=business_id, actor_id=user.id,
          action="task.attachment_deleted", entity_type="task",
          entity_id=task_id, details={"filename": att.filename})
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------------- time
def _rates(db, business_id, task_id, project_id, body_rates=(None, None, None)):
    hourly, cost, currency = body_rates
    project = None
    if task_id:
        task = get_task(db, business_id, task_id)
        if project_id and task.project_id and project_id != task.project_id:
            # Time was booked to a different project than the task's,
            # corrupting both projects' tracked time / profitability.
            raise HTTPException(
                422, "project_id does not match the task's project")
        project_id = project_id or task.project_id
    if project_id:
        project = get_project(db, business_id, project_id)
    if project:
        hourly = project.hourly_rate_minor if hourly is None else hourly
        cost = project.cost_rate_minor if cost is None else cost
        currency = currency or project.currency
    business = db.get(Business, business_id)
    return (hourly or 0, cost or 0,
            (currency or (business.currency if business else "EUR")).upper(),
            project_id)


@router.post(B + "/time-entries", status_code=201)
def create_time_entry(business_id: str, body: TimeIn,
                      m: Membership = Depends(require_permission("projects.edit")),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    hourly, cost, currency, project_id = _rates(
        db, business_id, body.task_id, body.project_id,
        (body.hourly_rate_minor, body.cost_rate_minor, body.currency))
    if body.minutes and body.started_at:
        raise HTTPException(
            422, "Provide either minutes or started_at + ended_at, not both")
    if body.minutes:
        ended = aware(body.ended_at) or now()
        started = ended - timedelta(minutes=body.minutes)
        duration = body.minutes * 60
    elif body.started_at and body.ended_at:
        started, ended = aware(body.started_at), aware(body.ended_at)
        duration = int((ended - started).total_seconds())
        if duration <= 0:
            raise HTTPException(422, "ended_at must be after started_at")
        if duration > 100_000 * 60:
            raise HTTPException(422, "time entry must be at most 100000 minutes")
    else:
        raise HTTPException(422, "Provide minutes or started_at + ended_at")
    if ended > now() + timedelta(minutes=5):
        # Future-dated manual time (year 2999 was accepted) poisons
        # tracked totals and profitability.
        raise HTTPException(422, "ended_at must not be in the future")
    entry = TimeEntry(business_id=business_id, task_id=body.task_id,
                      project_id=project_id, user_id=user.id,
                      started_at=started, ended_at=ended,
                      duration_seconds=duration, billable=body.billable,
                      hourly_rate_minor=hourly, cost_rate_minor=cost,
                      currency=currency, notes=body.notes, source="manual")
    db.add(entry)
    db.commit()
    return time_dict(db, entry)


@router.post(B + "/time-entries/timer/start", status_code=201)
def start_timer(business_id: str, body: TimerStartIn,
                m: Membership = Depends(require_permission("projects.edit")),
                user: User = Depends(current_user), db: Session = Depends(get_db)):
    running = (db.query(TimeEntry).filter_by(user_id=user.id, ended_at=None)
               .filter(TimeEntry.deleted_at.is_(None)).first())
    if running:
        raise HTTPException(409, "A timer is already running for this user")
    hourly, cost, currency, project_id = _rates(
        db, business_id, body.task_id, body.project_id)
    entry = TimeEntry(business_id=business_id, task_id=body.task_id,
                      project_id=project_id, user_id=user.id, started_at=now(),
                      ended_at=None, duration_seconds=0, billable=body.billable,
                      hourly_rate_minor=hourly, cost_rate_minor=cost,
                      currency=currency, notes=body.notes, source="timer")
    db.add(entry)
    db.commit()
    return time_dict(db, entry)


@router.post(B + "/time-entries/timer/stop")
def stop_timer(business_id: str,
               m: Membership = Depends(require_permission("projects.edit")),
               user: User = Depends(current_user), db: Session = Depends(get_db)):
    entry = (db.query(TimeEntry)
             .filter_by(business_id=business_id, user_id=user.id, ended_at=None)
             .filter(TimeEntry.deleted_at.is_(None)).first())
    if not entry:
        raise HTTPException(404, "No running timer in this business")
    entry.ended_at = now()
    entry.duration_seconds = max(
        1, int((entry.ended_at - aware(entry.started_at)).total_seconds()))
    db.commit()
    return time_dict(db, entry)


@router.get(B + "/time-entries/current")
def current_timer(business_id: str,
                  m: Membership = Depends(require_permission("projects.view")),
                  user: User = Depends(current_user), db: Session = Depends(get_db)):
    entry = (db.query(TimeEntry)
             .filter_by(business_id=business_id, user_id=user.id, ended_at=None)
             .filter(TimeEntry.deleted_at.is_(None)).first())
    return time_dict(db, entry) if entry else None


@router.get("/api/v1/time-entries/timer/current")
def current_timer_global(user: User = Depends(current_user),
                         db: Session = Depends(get_db)):
    """The header timer pill polls this across businesses; it must
    answer 200 {"timer": null} when nothing runs, not 404."""
    member_business_ids = [m.business_id for m in db.query(Membership)
                           .filter_by(user_id=user.id).all()]
    entry = (db.query(TimeEntry)
             .filter(TimeEntry.business_id.in_(member_business_ids),
                     TimeEntry.user_id == user.id,
                     TimeEntry.ended_at.is_(None))
             .filter(TimeEntry.deleted_at.is_(None))
             .order_by(TimeEntry.started_at.desc()).first()) \
        if member_business_ids else None
    return {"timer": time_dict(db, entry) if entry else None}


@router.get(B + "/time-entries")
def list_time_entries(business_id: str, project_id: str | None = None,
                      task_id: str | None = None, user_id: str | None = None,
                      date_from: str | None = None, date_to: str | None = None,
                      m: Membership = Depends(require_permission("projects.view")),
                      db: Session = Depends(get_db)):
    q = (db.query(TimeEntry).filter_by(business_id=business_id)
         .filter(TimeEntry.deleted_at.is_(None)))
    if project_id:
        q = q.filter_by(project_id=project_id)
    if task_id:
        q = q.filter_by(task_id=task_id)
    if user_id:
        q = q.filter_by(user_id=user_id)
    rows = q.order_by(TimeEntry.started_at.desc()).all()
    if date_from:
        start = _parse_dt(date_from, "date_from")
        rows = [e for e in rows if aware(e.started_at) >= start]
    if date_to:
        end = _parse_dt(date_to, "date_to")
        rows = [e for e in rows if aware(e.started_at) < end]
    return [time_dict(db, e) for e in rows]


@router.delete(B + "/time-entries/{entry_id}")
def delete_time_entry(business_id: str, entry_id: str,
                      m: Membership = Depends(require_permission("projects.edit")),
                      user: User = Depends(current_user), db: Session = Depends(get_db)):
    entry = db.query(TimeEntry).filter_by(id=entry_id, business_id=business_id) \
        .filter(TimeEntry.deleted_at.is_(None)).first()
    if not entry:
        raise HTTPException(404, "Time entry not found")
    if entry.user_id != user.id and not has_permission(m.role, "settings.edit") \
            and m.role not in ("owner", "admin", "manager"):
        raise HTTPException(403, "You can only delete your own time entries")
    if entry.ended_at is None:
        raise HTTPException(409, "Stop the timer before deleting its entry")
    entry.deleted_at = now()
    db.commit()
    return {"ok": True}


@router.get(B + "/timesheet")
def timesheet(business_id: str, date_from: str | None = None,
              date_to: str | None = None,
              m: Membership = Depends(require_permission("projects.view")),
              db: Session = Depends(get_db)):
    rows = (db.query(TimeEntry).filter_by(business_id=business_id)
            .filter(TimeEntry.deleted_at.is_(None),
                    TimeEntry.ended_at.isnot(None)).all())
    if date_from:
        start = _parse_dt(date_from, "date_from")
        rows = [e for e in rows if aware(e.started_at) >= start]
    if date_to:
        end = _parse_dt(date_to, "date_to")
        rows = [e for e in rows if aware(e.started_at) < end]

    def group(key_fn, label_fn):
        groups: dict = {}
        for e in rows:
            key = key_fn(e)
            row = groups.setdefault(key, {
                "key": key, "label": label_fn(e), "seconds": 0,
                "billable_seconds": 0, "billable_value_minor": 0,
                "cost_minor": 0, "currency": e.currency, "entries": 0})
            row["seconds"] += e.duration_seconds
            row["entries"] += 1
            row["cost_minor"] += e.duration_seconds * e.cost_rate_minor // 3600
            if e.billable:
                row["billable_seconds"] += e.duration_seconds
                row["billable_value_minor"] += \
                    e.duration_seconds * e.hourly_rate_minor // 3600
        for row in groups.values():
            row["minutes"] = row["seconds"] // 60
            row["hours"] = round(row["seconds"] / 3600, 2)
        return sorted(groups.values(), key=lambda r: -r["seconds"])

    def project_label(e):
        p = db.get(Project, e.project_id) if e.project_id else None
        return p.name if p else "No project"

    def contact_label(e):
        task = db.get(Task, e.task_id) if e.task_id else None
        cb_id = task.contact_business_id if task else None
        if not cb_id and e.project_id:
            project = db.get(Project, e.project_id)
            cb_id = project.contact_business_id if project else None
        cb = db.get(ContactBusiness, cb_id) if cb_id else None
        if cb and cb.contact:
            return f"{cb.contact.first_name} {cb.contact.last_name}".strip()
        return "No contact"

    def contact_key(e):
        task = db.get(Task, e.task_id) if e.task_id else None
        if task and task.contact_business_id:
            return task.contact_business_id
        if e.project_id:
            project = db.get(Project, e.project_id)
            if project:
                return project.contact_business_id or "none"
        return "none"

    total_seconds = sum(e.duration_seconds for e in rows)
    return {
        "total_seconds": total_seconds, "total_minutes": total_seconds // 60,
        "total_hours": round(total_seconds / 3600, 2),
        "billable_seconds": sum(e.duration_seconds for e in rows if e.billable),
        "by_project": group(lambda e: e.project_id or "none", project_label),
        "by_user": group(lambda e: e.user_id,
                         lambda e: user_name(db, e.user_id) or "Unknown"),
        "by_contact": group(contact_key, contact_label),
        "entries": [time_dict(db, e) for e in
                    sorted(rows, key=lambda x: aware(x.started_at), reverse=True)[:100]],
    }


@router.get(B + "/contacts/{contact_business_id}/projects")
def contact_projects(business_id: str, contact_business_id: str,
                     m: Membership = Depends(require_permission("projects.view")),
                     db: Session = Depends(get_db)):
    cb = db.query(ContactBusiness).filter_by(
        id=contact_business_id, business_id=business_id).first()
    if not cb:
        raise HTTPException(404, "Contact not found")
    projects = (db.query(Project).filter_by(
        business_id=business_id, contact_business_id=contact_business_id)
        .filter(Project.deleted_at.is_(None))
        .order_by(Project.created_at.desc()).all())
    tasks = (db.query(Task).filter_by(
        business_id=business_id, contact_business_id=contact_business_id)
        .filter(Task.deleted_at.is_(None))
        .order_by(Task.due_at.is_(None), Task.due_at).all())
    return {"projects": [project_dict(db, p) for p in projects],
            "tasks": [task_dict(db, t) for t in tasks]}
