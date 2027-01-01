"""Admin Logs API: owner/admin (of any business) only.

Diagnostic system logs (errors/warnings/critical), separate from the
per-business AuditLog. Contract:
  GET    /api/v1/admin/logs            paginated list + counts + settings
  GET    /api/v1/admin/logs/{id}       detail incl. stack_trace/context
  DELETE /api/v1/admin/logs/{id}       delete one
  DELETE /api/v1/admin/logs            delete filtered (or all)
  GET|PUT /api/v1/admin/logs/settings  capture_warnings/retention/max_rows

Counts respect source/business/date/search filters but ignore
level/include_warnings so level tabs stay stable. Date filters apply to
last_seen_at (a recurring deduped error stays in range). Deletes and
settings changes are audited (counts/values only, never log content).
"""
from datetime import datetime, time, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..audit import audit
from ..db import get_db
from ..deps import current_user
from ..models import Business, Membership, SystemLog, User
from ..system_log_service import (LEVELS, SOURCES, cleanup_system_logs,
                                  get_or_create_settings, settings_dict)

router = APIRouter(prefix="/api/v1/admin/logs", tags=["admin-logs"])
PAGE_SIZES = (10, 50, 100)


def require_owner_admin(user: User = Depends(current_user),
                        db: Session = Depends(get_db)) -> User:
    """Owner/admin of ANY (non-deleted) business; everyone else 403."""
    member = (db.query(Membership)
              .join(Business, Business.id == Membership.business_id)
              .filter(Membership.user_id == user.id,
                      Membership.role.in_(("owner", "admin")),
                      Business.deleted_at.is_(None)).first())
    if member is None:
        raise HTTPException(403, "Admin logs are available to owner/admin only")
    return user


class SettingsIn(BaseModel):
    capture_warnings: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=3650)
    max_rows: int | None = Field(default=None, ge=100, le=1000000)


def _parse_date(value: str | None, *, end_of_day: bool) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, f"Invalid date: {value}")
    if len(text) == 10:  # date only
        parsed = datetime.combine(parsed.date(),
                                  time.max if end_of_day else time.min)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _validate_filters(level, source):
    if level and level not in LEVELS:
        raise HTTPException(422, f"level must be one of {', '.join(LEVELS)}")
    if source and source not in SOURCES:
        raise HTTPException(422, f"source must be one of {', '.join(SOURCES)}")


def _filtered_query(db, *, level=None, source=None, business_id=None,
                    date_from=None, date_to=None, search=None,
                    include_warnings=True):
    query = db.query(SystemLog)
    if level:
        query = query.filter(SystemLog.level == level)
    if not include_warnings:
        query = query.filter(SystemLog.level != "warning")
    if source:
        query = query.filter(SystemLog.source == source)
    if business_id:
        query = query.filter(SystemLog.business_id == business_id)
    if date_from:
        query = query.filter(SystemLog.last_seen_at >= date_from)
    if date_to:
        query = query.filter(SystemLog.last_seen_at <= date_to)
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%") \
                              .replace("_", "\\_") + "%"
        query = query.filter(or_(
            SystemLog.message.ilike(pattern, escape="\\"),
            SystemLog.exception_type.ilike(pattern, escape="\\"),
            SystemLog.path.ilike(pattern, escape="\\"),
            SystemLog.request_id.ilike(pattern, escape="\\"),
            SystemLog.source.ilike(pattern, escape="\\"),
            SystemLog.level.ilike(pattern, escape="\\")))
    return query


def _names(db, rows):
    user_ids = {r.user_id for r in rows if r.user_id}
    business_ids = {r.business_id for r in rows if r.business_id}
    users = {u.id: u.name for u in db.query(User)
             .filter(User.id.in_(user_ids)).all()} if user_ids else {}
    businesses = {b.id: b.name for b in db.query(Business)
                  .filter(Business.id.in_(business_ids)).all()} \
        if business_ids else {}
    return users, businesses


def _iso(value):
    return value.isoformat() if value else None


def _item(row, users, businesses):
    return {
        "id": row.id, "level": row.level, "source": row.source,
        "message": row.message, "exception_type": row.exception_type,
        "request_id": row.request_id, "method": row.method,
        "path": row.path, "status_code": row.status_code,
        "user_id": row.user_id,
        "user_name": users.get(row.user_id) if row.user_id else None,
        "business_id": row.business_id,
        "business_name": businesses.get(row.business_id)
        if row.business_id else None,
        "occurrence_count": row.occurrence_count,
        "first_seen_at": _iso(row.first_seen_at),
        "last_seen_at": _iso(row.last_seen_at),
        "created_at": _iso(row.created_at),
    }


@router.get("")
def list_logs(page: int = Query(default=1, ge=1),
              page_size: int = Query(default=10),
              level: str | None = None, source: str | None = None,
              business_id: str | None = None,
              date_from: str | None = None, date_to: str | None = None,
              search: str | None = Query(default=None, max_length=200),
              include_warnings: bool = True,
              user: User = Depends(require_owner_admin),
              db: Session = Depends(get_db)):
    if page_size not in PAGE_SIZES:
        raise HTTPException(422, "page_size must be one of 10, 50, 100")
    _validate_filters(level, source)
    start = _parse_date(date_from, end_of_day=False)
    end = _parse_date(date_to, end_of_day=True)
    settings = get_or_create_settings(db)
    cleanup_system_logs(db, settings=settings, force=True)
    db.commit()

    base = dict(source=source, business_id=business_id, date_from=start,
                date_to=end, search=(search or "").strip() or None)
    query = _filtered_query(db, level=level,
                            include_warnings=include_warnings, **base)
    total = query.count()
    rows = (query.order_by(SystemLog.last_seen_at.desc(),
                           SystemLog.created_at.desc())
            .offset((page - 1) * page_size).limit(page_size).all())
    users, businesses = _names(db, rows)

    counts_query = _filtered_query(db, include_warnings=True, **base)
    per_level = dict(counts_query.with_entities(
        SystemLog.level, func.count(SystemLog.id))
        .group_by(SystemLog.level).all())
    counts = {"error": per_level.get("error", 0),
              "warning": per_level.get("warning", 0),
              "critical": per_level.get("critical", 0)}
    counts["total"] = sum(counts.values())
    return {"items": [_item(r, users, businesses) for r in rows],
            "total": total, "page": page, "page_size": page_size,
            "counts": counts, "settings": settings_dict(settings)}


@router.get("/settings")
def get_settings(user: User = Depends(require_owner_admin),
                 db: Session = Depends(get_db)):
    settings = get_or_create_settings(db)
    db.commit()
    return settings_dict(settings)


@router.put("/settings")
def put_settings(body: SettingsIn,
                 user: User = Depends(require_owner_admin),
                 db: Session = Depends(get_db)):
    settings = get_or_create_settings(db)
    if body.capture_warnings is not None:
        settings.capture_warnings = body.capture_warnings
    if body.retention_days is not None:
        settings.retention_days = body.retention_days
    if body.max_rows is not None:
        settings.max_rows = body.max_rows
    db.flush()
    cleanup_system_logs(db, settings=settings, force=True)
    audit(db, actor_id=user.id, action="admin_logs.settings_update",
          entity_type="system_log_settings", entity_id="1",
          details=settings_dict(settings))
    db.commit()
    return settings_dict(settings)


@router.get("/{log_id}")
def get_log(log_id: str, user: User = Depends(require_owner_admin),
            db: Session = Depends(get_db)):
    row = db.get(SystemLog, log_id)
    if row is None:
        raise HTTPException(404, "Log not found")
    users, businesses = _names(db, [row])
    return {**_item(row, users, businesses),
            "stack_trace": row.stack_trace,
            "context": row.context or {},
            "fingerprint": row.fingerprint}


@router.delete("/{log_id}")
def delete_log(log_id: str, user: User = Depends(require_owner_admin),
               db: Session = Depends(get_db)):
    row = db.get(SystemLog, log_id)
    if row is None:
        raise HTTPException(404, "Log not found")
    db.delete(row)
    audit(db, actor_id=user.id, action="admin_logs.deleted",
          entity_type="system_log", entity_id=log_id,
          details={"deleted": 1})
    db.commit()
    return {"deleted": 1}


@router.delete("")
def delete_logs(level: str | None = None, source: str | None = None,
                business_id: str | None = None,
                search: str | None = Query(default=None, max_length=200),
                include_warnings: bool = True,
                user: User = Depends(require_owner_admin),
                db: Session = Depends(get_db)):
    """Delete filtered logs; no filters = all errors+warnings(+critical)."""
    _validate_filters(level, source)
    query = _filtered_query(db, level=level, source=source,
                            business_id=business_id,
                            search=(search or "").strip() or None,
                            include_warnings=include_warnings)
    deleted = query.delete(synchronize_session=False)
    audit(db, actor_id=user.id, action="admin_logs.deleted",
          entity_type="system_log",
          details={"deleted": deleted, "level": level, "source": source,
                   "business_id": business_id,
                   "include_warnings": include_warnings,
                   "filtered": bool(level or source or business_id or search)})
    db.commit()
    return {"deleted": deleted}
