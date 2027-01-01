"""Phase 10 projects/tasks domain helpers.

Templates, project/task creation shared by the projects router, automations
(create_next_action) and inbox one-click actions. All rows business-scoped;
callers check permissions. Local attachment storage lives in the router;
S3/MinIO can replace it behind storage_key later.
"""
import calendar
import json
import re
from datetime import datetime, timedelta, timezone

from .models import (Membership, Notification, Project, ProjectMember,
                     ProjectStage, ProjectTemplate, Task, TaskAssignee,
                     TaskChecklistItem, TimelineEvent)

DEFAULT_STAGES = [
    {"name": "To Do", "color": "#9CA3AF", "is_done": False},
    {"name": "In Progress", "color": "#3B82F6", "is_done": False},
    {"name": "Review", "color": "#F59E0B", "is_done": False},
    {"name": "Done", "color": "#00B14F", "is_done": True},
]

TEMPLATES = [
    {
        "key": "khutbif_mosque_onboarding", "name": "Khutbif Mosque Onboarding",
        "description": "Set up Khutbif AI display translation for a mosque.",
        "stages": DEFAULT_STAGES,
        "tasks": [
            {"title": "Kickoff call with mosque contact", "stage": "To Do",
             "due_offset_days": 1, "estimate_minutes": 30, "priority": "high",
             "checklist": ["Confirm khutbah language", "Confirm display/TV setup"]},
            {"title": "Create Organization account + choose plan", "stage": "To Do",
             "due_offset_days": 2, "estimate_minutes": 20, "priority": "high"},
            {"title": "Install/configure display device", "stage": "To Do",
             "due_offset_days": 5, "estimate_minutes": 60, "priority": "normal",
             "checklist": ["Device online", "Translation visible on display"]},
            {"title": "Test live translation during khutbah", "stage": "To Do",
             "due_offset_days": 7, "estimate_minutes": 45, "priority": "high"},
            {"title": "Train imam/admin + handover", "stage": "To Do",
             "due_offset_days": 10, "estimate_minutes": 30, "priority": "normal"},
        ],
    },
    {
        "key": "sellwithmi_store_setup", "name": "Sellwithmi Store Setup",
        "description": "Onboard a webshop to Sellwithmi.",
        "stages": DEFAULT_STAGES,
        "tasks": [
            {"title": "Kickoff + collect store access", "stage": "To Do",
             "due_offset_days": 1, "estimate_minutes": 30, "priority": "high"},
            {"title": "Connect catalog/products", "stage": "To Do",
             "due_offset_days": 3, "estimate_minutes": 90, "priority": "normal"},
            {"title": "Configure checkout + payments", "stage": "To Do",
             "due_offset_days": 5, "estimate_minutes": 60, "priority": "normal"},
            {"title": "Test order end-to-end", "stage": "To Do",
             "due_offset_days": 7, "estimate_minutes": 30, "priority": "high"},
            {"title": "Go-live + handover call", "stage": "To Do",
             "due_offset_days": 10, "estimate_minutes": 30, "priority": "normal"},
        ],
    },
    {
        "key": "agency_website_project", "name": "Agency Website Project",
        "description": "Website delivery for an agency client.",
        "stages": [
            {"name": "Backlog", "color": "#9CA3AF", "is_done": False},
            {"name": "Design", "color": "#8B5CF6", "is_done": False},
            {"name": "Development", "color": "#3B82F6", "is_done": False},
            {"name": "Review", "color": "#F59E0B", "is_done": False},
            {"name": "Done", "color": "#00B14F", "is_done": True},
        ],
        "tasks": [
            {"title": "Discovery + sitemap", "stage": "Backlog",
             "due_offset_days": 3, "estimate_minutes": 120, "priority": "high"},
            {"title": "Design homepage", "stage": "Backlog",
             "due_offset_days": 7, "estimate_minutes": 240, "priority": "normal"},
            {"title": "Build site", "stage": "Backlog",
             "due_offset_days": 14, "estimate_minutes": 480, "priority": "normal"},
            {"title": "Client review + revisions", "stage": "Backlog",
             "due_offset_days": 21, "estimate_minutes": 120, "priority": "normal"},
            {"title": "Launch + handover", "stage": "Backlog",
             "due_offset_days": 28, "estimate_minutes": 60, "priority": "high",
             "checklist": ["DNS pointed", "Analytics installed", "Backup scheduled"]},
        ],
    },
]


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt):
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def ensure_templates(db, business_id: str, actor_id: str | None = None):
    """Seed the 3 named templates for a business if missing (idempotent)."""
    out = []
    for t in TEMPLATES:
        row = db.query(ProjectTemplate).filter_by(
            business_id=business_id, template_key=t["key"]).first()
        if not row:
            row = ProjectTemplate(
                business_id=business_id, template_key=t["key"], name=t["name"],
                description=t["description"], stages=json.dumps(t["stages"]),
                tasks=json.dumps(t["tasks"]), source="sample_seed",
                created_by_user_id=actor_id)
            db.add(row)
            db.flush()
        out.append(row)
    return out


def create_stages(db, project: Project, stages: list[dict]):
    rows = []
    for idx, s in enumerate(stages or DEFAULT_STAGES):
        row = ProjectStage(
            business_id=project.business_id, project_id=project.id,
            name=str(s.get("name") or f"Stage {idx + 1}")[:160],
            color=str(s.get("color") or "#9CA3AF")[:7], sort_order=idx,
            is_done=bool(s.get("is_done")))
        db.add(row)
        rows.append(row)
    db.flush()
    return rows


def notify(db, business_id, user_id, ntype, title, body=None,
           entity_type="task", entity_id=None):
    if not user_id:
        return
    from .notification_service import create_notification
    link = "/projects" if entity_type == "task" else None
    create_notification(db, business_id=business_id, user_id=user_id,
                        notification_type=ntype, title=title, body=body,
                        entity_type=entity_type, entity_id=entity_id,
                        link_url=link)


def create_task_record(db, business_id: str, *, title: str, actor_id=None,
                       project_id=None, stage_id=None, parent_task_id=None,
                       contact_business_id=None, company_id=None, deal_id=None,
                       conversation_id=None, description=None, priority="normal",
                       start_at=None, due_at=None, estimate_minutes=0,
                       labels=None, custom_fields=None, recurring_rule=None,
                       assignee_ids=None, source=None, status="open",
                       sort_order=0) -> Task:
    """Create a task (+assignees, notifications, contact timeline). No commit."""
    if project_id and not stage_id:
        first = (db.query(ProjectStage).filter_by(project_id=project_id)
                 .order_by(ProjectStage.sort_order).first())
        stage_id = first.id if first else None
    task = Task(
        business_id=business_id, project_id=project_id, stage_id=stage_id,
        parent_task_id=parent_task_id, contact_business_id=contact_business_id,
        company_id=company_id, deal_id=deal_id,
        conversation_id=conversation_id, title=str(title)[:300],
        description=description, status=status, priority=priority,
        start_at=aware(start_at), due_at=aware(due_at),
        estimate_minutes=int(estimate_minutes or 0),
        labels=json.dumps(labels or []),
        custom_fields=json.dumps(custom_fields or {}),
        recurring_rule=json.dumps(recurring_rule) if recurring_rule else None,
        sort_order=sort_order, source=source, created_by_user_id=actor_id)
    db.add(task)
    db.flush()
    for uid_ in dict.fromkeys(assignee_ids or []):
        if db.query(Membership).filter_by(business_id=business_id, user_id=uid_).first():
            db.add(TaskAssignee(business_id=business_id, task_id=task.id, user_id=uid_))
            if uid_ != actor_id:
                notify(db, business_id, uid_, "task_assigned",
                       f"Task assigned: {task.title}", entity_id=task.id)
    if contact_business_id:
        db.add(TimelineEvent(business_id=business_id,
                             contact_business_id=contact_business_id,
                             actor_user_id=actor_id, event_type="task_created",
                             title=f"Task: {task.title}"[:300]))
    return task


def instantiate_template(db, business_id: str, template: ProjectTemplate, *,
                         name: str | None = None, actor_id=None,
                         contact_business_id=None, company_id=None,
                         deal_id=None, subscription_id=None,
                         owner_user_id=None, start_at=None,
                         source="template") -> Project:
    start = aware(start_at) or now()
    project = Project(
        business_id=business_id, contact_business_id=contact_business_id,
        company_id=company_id, deal_id=deal_id,
        subscription_id=subscription_id, template_id=template.id,
        owner_user_id=owner_user_id or actor_id,
        name=(name or template.name)[:240], description=template.description,
        status="active", start_at=start, source=source,
        created_by_user_id=actor_id)
    db.add(project)
    db.flush()
    stages = create_stages(db, project, json.loads(template.stages or "[]"))
    by_name = {s.name: s for s in stages}
    if project.owner_user_id:
        db.add(ProjectMember(business_id=business_id, project_id=project.id,
                             user_id=project.owner_user_id, role="owner"))
    for idx, t in enumerate(json.loads(template.tasks or "[]")):
        stage = by_name.get(t.get("stage")) or (stages[0] if stages else None)
        due = start + timedelta(days=float(t.get("due_offset_days") or 0)) \
            if t.get("due_offset_days") is not None else None
        task = create_task_record(
            db, business_id, title=t.get("title") or "Task", actor_id=actor_id,
            project_id=project.id, stage_id=stage.id if stage else None,
            contact_business_id=contact_business_id, company_id=company_id,
            deal_id=deal_id, description=t.get("description"),
            priority=t.get("priority") or "normal", due_at=due,
            estimate_minutes=t.get("estimate_minutes") or 0,
            labels=t.get("labels") or [],
            assignee_ids=[project.owner_user_id] if project.owner_user_id else [],
            source=source, sort_order=idx)
        for c_idx, item in enumerate(t.get("checklist") or []):
            db.add(TaskChecklistItem(business_id=business_id, task_id=task.id,
                                     title=str(item)[:300], sort_order=c_idx))
    if deal_id:
        from .models import Deal
        deal = db.get(Deal, deal_id)
        if deal and deal.business_id == business_id:
            deal.project_status = "created"
    db.flush()
    return project


def next_recurrence(base: datetime, rule: dict) -> datetime:
    freq = rule.get("freq")
    interval = max(1, int(rule.get("interval") or 1))
    base = aware(base)
    if freq == "daily":
        return base + timedelta(days=interval)
    if freq == "weekly":
        return base + timedelta(weeks=interval)
    if freq == "monthly":
        month = base.month - 1 + interval
        year = base.year + month // 12
        month = month % 12 + 1
        day = min(base.day, calendar.monthrange(year, month)[1])
        return base.replace(year=year, month=month, day=day)
    raise ValueError("recurring freq must be daily|weekly|monthly")


def spawn_recurring(db, task: Task, actor_id=None) -> Task | None:
    """On completion of a recurring task, create the next occurrence once."""
    if not task.recurring_rule:
        return None
    rule = json.loads(task.recurring_rule)
    base = aware(task.due_at) or now()
    due = next_recurrence(base, rule)
    # Idempotent: same recurrence parent + due date already spawned.
    parent_id = task.recurrence_parent_id or task.id
    existing = (db.query(Task).filter_by(business_id=task.business_id,
                                         recurrence_parent_id=parent_id,
                                         due_at=due)
                .filter(Task.deleted_at.is_(None)).first())
    if existing:
        return existing
    assignees = [a.user_id for a in db.query(TaskAssignee)
                 .filter_by(task_id=task.id).all()]
    nxt = create_task_record(
        db, task.business_id, title=task.title, actor_id=actor_id,
        project_id=task.project_id, stage_id=_first_stage_id(db, task),
        contact_business_id=task.contact_business_id,
        company_id=task.company_id, deal_id=task.deal_id,
        conversation_id=task.conversation_id, description=task.description,
        priority=task.priority, due_at=due,
        estimate_minutes=task.estimate_minutes,
        labels=json.loads(task.labels or "[]"),
        custom_fields=json.loads(task.custom_fields or "{}"),
        recurring_rule=rule, assignee_ids=assignees,
        source="recurring", sort_order=task.sort_order)
    nxt.recurrence_parent_id = parent_id
    db.flush()
    return nxt


def _first_stage_id(db, task: Task):
    if not task.project_id:
        return None
    first = (db.query(ProjectStage).filter_by(project_id=task.project_id)
             .order_by(ProjectStage.sort_order).first())
    return first.id if first else None


MENTION_RE = re.compile(r"@\[([0-9a-fA-F-]{36})\]|@([\w.+-]+@[\w-]+\.[\w.]+)")


def parse_mentions(db, business_id: str, body: str, explicit_ids=None) -> list[str]:
    """Resolve @[user-id] and @email mentions to business members only."""
    found = list(explicit_ids or [])
    from .models import User
    for uid_match, email_match in MENTION_RE.findall(body or ""):
        if uid_match:
            found.append(uid_match)
        elif email_match:
            user = db.query(User).filter_by(email=email_match.lower()).first()
            if user:
                found.append(user.id)
    valid = []
    for uid_ in dict.fromkeys(found):
        if db.query(Membership).filter_by(business_id=business_id, user_id=uid_).first():
            valid.append(uid_)
    return valid


def scan_overdue_tasks(db, business_id: str | None = None) -> dict:
    """Notify assignees of overdue open tasks once per task (flag on task)."""
    moment = now()
    q = (db.query(Task).filter(Task.status.in_(["open", "in_progress"]))
         .filter(Task.due_at.isnot(None), Task.due_at < moment,
                 Task.overdue_notified_at.is_(None),
                 Task.deleted_at.is_(None)))
    if business_id:
        q = q.filter_by(business_id=business_id)
    tasks = q.all()
    notified = 0
    for task in tasks:
        assignees = [a.user_id for a in db.query(TaskAssignee)
                     .filter_by(task_id=task.id).all()]
        for uid_ in assignees:
            notify(db, task.business_id, uid_, "task_overdue",
                   f"Overdue task: {task.title}", entity_id=task.id)
            notified += 1
        task.overdue_notified_at = moment
    db.commit()
    return {"overdue_tasks": len(tasks), "notifications": notified}
