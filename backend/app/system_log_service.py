"""Admin system logs: central capture for errors/warnings (migration 0016).

Separate from AuditLog (who-did-what, tamper-resistant): system logs are
diagnostics for owner/admin — deduped by fingerprint, retention-pruned,
deletable from the Admin Logs UI.

`log_system_event` NEVER breaks the caller: any failure (DB down, table
missing pre-migration, bad context) falls back to one redacted stdout
line. Secrets are redacted from message, context and stack trace before
storage. Warnings are stored only when settings.capture_warnings is on.

Transaction semantics:
- db given: row is flushed inside a SAVEPOINT in the caller's
  transaction; the caller's commit persists it (a caller rollback also
  rolls the log back — background handlers commit, so this is the norm).
- db None (sessionless): own session, committed immediately. Used by
  API exception handlers / middleware / worker loop where no healthy
  caller transaction exists.
"""
import hashlib
import re
import sys
import threading
import time
import traceback
from datetime import timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import SystemLog, SystemLogSettings, now

LEVELS = ("error", "warning", "critical")
SOURCES = ("api", "worker", "email", "imap", "automation", "ai", "system")
DEFAULT_CAPTURE_WARNINGS = True
DEFAULT_RETENTION_DAYS = 90
DEFAULT_MAX_ROWS = 10000
MAX_MESSAGE_CHARS = 2000
MAX_STACK_CHARS = 20000
_CLEANUP_THROTTLE_SECONDS = 300

_local = threading.local()
_last_cleanup_at = 0.0

# ---------------------------------------------------------------- redaction
_SENSITIVE_KEY = re.compile(
    r"(password|passwd|pwd|token|secret|authorization|credential|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|cookie|(?:^|[_-])session(?:$|[_-])|"
    r"(?:^|[_-])auth(?:$|[_-])|bearer|signature|"
    r"encryption[_-]?key|webhook[_-]?secret)", re.IGNORECASE)
# key=value / key: value / "key": "value" for sensitive keys
_KV_RE = re.compile(
    r"""(?i)\b(password|passwd|pwd|token|secret|authorization|credentials?|
        api[_-]?key|access[_-]?key|private[_-]?key|cookie|session[_-]?id|
        auth|bearer|signature|encryption[_-]?key|webhook[_-]?secret|
        access[_-]?token|refresh[_-]?token|totp[_-]?secret)
        (["']?\s*[:=]\s*)(?:(?:Bearer|Basic)\s+\S+|"[^"]*"|'[^']*'|[^\s,;}\]]+)""", re.VERBOSE)
_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._\-+/=]{4,}")
_URL_CREDS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)[^/@\s:]+:[^/@\s]+@")
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|password|secret|api[_-]?key|access[_-]?token|"
    r"refresh[_-]?token|signature|auth)=)[^&\s\"']+")
_KNOWN_TOKEN_RES = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}"),                 # OpenAI/OpenRouter-style
    re.compile(r"\bcrm_[A-Za-z0-9_\-]{8,}"),                # our API keys
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                    # AWS access key id
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),            # GitHub tokens
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}"),         # Slack tokens
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}"),  # JWT
]
REDACTED = "[REDACTED]"


def redact_text(text) -> str:
    """Strip secrets from free text (message / stack trace / context str)."""
    out = "" if text is None else str(text)
    out = _KV_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out)
    out = _BEARER_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", out)
    out = _URL_CREDS_RE.sub(rf"\1{REDACTED}@", out)
    out = _QUERY_SECRET_RE.sub(rf"\1{REDACTED}", out)
    for pattern in _KNOWN_TOKEN_RES:
        out = pattern.sub(REDACTED, out)
    return out


def redact_context(value, _depth: int = 0):
    """Recursively redact + bound a context value for JSON storage."""
    if _depth > 4:
        return "[truncated]"
    if isinstance(value, dict):
        out = {}
        for key, item in list(value.items())[:50]:
            key = str(key)[:100]
            out[key] = REDACTED if _SENSITIVE_KEY.search(key) \
                else redact_context(item, _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_context(item, _depth + 1) for item in list(value)[:50]]
    if isinstance(value, str):
        return redact_text(value)[:1000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return redact_text(str(value))[:1000]


# ------------------------------------------------------------------ settings
def get_or_create_settings(db: Session) -> SystemLogSettings:
    row = db.get(SystemLogSettings, 1)
    if row is None:
        row = SystemLogSettings(
            id=1, capture_warnings=DEFAULT_CAPTURE_WARNINGS,
            retention_days=DEFAULT_RETENTION_DAYS, max_rows=DEFAULT_MAX_ROWS)
        db.add(row)
        try:
            db.flush()
        except IntegrityError:  # concurrent creator won
            db.rollback()
            row = db.get(SystemLogSettings, 1)
    return row


def settings_dict(row: SystemLogSettings) -> dict:
    return {"capture_warnings": bool(row.capture_warnings),
            "retention_days": int(row.retention_days),
            "max_rows": int(row.max_rows)}


# ------------------------------------------------------------------- cleanup
def cleanup_system_logs(db: Session, settings: SystemLogSettings | None = None,
                        force: bool = False) -> int:
    """Retention: drop rows unseen for retention_days, then oldest rows
    beyond max_rows. Caller commits (or we are inside log write). Throttled
    unless force=True. Returns deleted count; never raises to log callers
    is handled by log_system_event — direct callers may see DB errors."""
    global _last_cleanup_at
    monotonic = time.monotonic()
    if not force and monotonic - _last_cleanup_at < _CLEANUP_THROTTLE_SECONDS:
        return 0
    _last_cleanup_at = monotonic
    settings = settings or get_or_create_settings(db)
    deleted = 0
    if settings.retention_days and settings.retention_days > 0:
        cutoff = now() - timedelta(days=int(settings.retention_days))
        deleted += (db.query(SystemLog)
                    .filter(SystemLog.last_seen_at < cutoff)
                    .delete(synchronize_session=False))
    if settings.max_rows and settings.max_rows > 0:
        total = db.query(SystemLog).count()
        excess = total - int(settings.max_rows)
        if excess > 0:
            oldest_ids = [row_id for (row_id,) in (
                db.query(SystemLog.id)
                .order_by(SystemLog.last_seen_at.asc(), SystemLog.created_at.asc())
                .limit(excess).all())]
            if oldest_ids:
                deleted += (db.query(SystemLog)
                            .filter(SystemLog.id.in_(oldest_ids))
                            .delete(synchronize_session=False))
    return deleted


# ------------------------------------------------------------------- capture
def _normalize_for_fingerprint(message: str) -> str:
    text = message.lower()
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                  "<uuid>", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<email>", text)
    text = re.sub(r"\b[0-9a-f]{16,}\b", "<hex>", text)
    text = re.sub(r"\d+", "<n>", text)
    return re.sub(r"\s+", " ", text).strip()[:500]


def fingerprint_for(*, level: str, source: str, message: str,
                    exception_type: str | None, path: str | None,
                    business_id: str | None) -> str:
    raw = "|".join([level, source, exception_type or "",
                    _normalize_for_fingerprint(message), path or "",
                    business_id or ""])
    return hashlib.sha256(raw.encode()).hexdigest()


def _fallback_stdout(level: str, source: str, message: str) -> None:
    try:
        print(f"system-log-fallback level={level} source={source} "
              f"message={redact_text(message)[:500]}", file=sys.stdout, flush=True)
    except Exception:
        pass


def _write(db: Session, *, level, source, message, exception_type, stack_trace,
           request_id, method, path, status_code, user_id, business_id,
           context) -> str | None:
    settings = get_or_create_settings(db)
    if level == "warning" and not settings.capture_warnings:
        return None
    fingerprint = fingerprint_for(level=level, source=source, message=message,
                                  exception_type=exception_type, path=path,
                                  business_id=business_id)
    seen_at = now()
    row = db.query(SystemLog).filter_by(fingerprint=fingerprint).first()
    if row is None:
        row = SystemLog(
            level=level, source=source, message=message,
            exception_type=exception_type, stack_trace=stack_trace,
            request_id=request_id, method=method, path=path,
            status_code=status_code, user_id=user_id, business_id=business_id,
            context=context, fingerprint=fingerprint, occurrence_count=1,
            first_seen_at=seen_at, last_seen_at=seen_at, created_at=seen_at)
        db.add(row)
    else:
        row.occurrence_count = (row.occurrence_count or 0) + 1
        row.last_seen_at = seen_at
        # Latest occurrence wins for diagnostic fields; first_seen/created stay.
        row.message = message
        row.exception_type = exception_type or row.exception_type
        row.stack_trace = stack_trace or row.stack_trace
        row.request_id = request_id or row.request_id
        row.method = method or row.method
        row.path = path or row.path
        row.status_code = status_code if status_code is not None else row.status_code
        row.user_id = user_id or row.user_id
        row.context = context if context is not None else row.context
    db.flush()
    cleanup_system_logs(db, settings=settings)  # throttled
    return row.id


def log_system_event(db: Session | None = None, *, level: str = "error",
                     source: str = "system", message: str = "",
                     exc: BaseException | None = None,
                     context: dict | None = None,
                     request_id: str | None = None,
                     method: str | None = None, path: str | None = None,
                     status_code: int | None = None,
                     user_id: str | None = None,
                     business_id: str | None = None) -> str | None:
    """Record one error/warning/critical event; returns log id or None
    (warning capture off, or storage failed -> stdout fallback).
    Never raises, never recurses."""
    level = level if level in LEVELS else "error"
    source = source if source in SOURCES else "system"
    if not message and exc is not None:
        message = str(exc) or type(exc).__name__
    message = redact_text(message or "(no message)")[:MAX_MESSAGE_CHARS]
    if getattr(_local, "active", False):
        _fallback_stdout(level, source, message)
        return None
    exception_type = type(exc).__name__ if exc is not None else None
    stack_trace = None
    if exc is not None and exc.__traceback__ is not None:
        try:
            stack_trace = redact_text("".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__))
            )[:MAX_STACK_CHARS]
        except Exception:
            stack_trace = None
    safe_context = redact_context(context) if context is not None else None
    kwargs = dict(level=level, source=source, message=message,
                  exception_type=exception_type, stack_trace=stack_trace,
                  request_id=(str(request_id)[:64] if request_id else None),
                  method=(str(method)[:10].upper() if method else None),
                  path=(redact_text(path)[:500] if path else None),
                  status_code=status_code,
                  user_id=(str(user_id)[:36] if user_id else None),
                  business_id=(str(business_id)[:36] if business_id else None),
                  context=safe_context)
    _local.active = True
    try:
        if db is not None:
            try:
                with db.begin_nested():  # SAVEPOINT: isolate log failures
                    return _write(db, **kwargs)
            except Exception:
                _fallback_stdout(level, source, message)
                return None
        from .db import SessionLocal
        session = SessionLocal()
        try:
            log_id = _write(session, **kwargs)
            session.commit()
            return log_id
        except Exception:
            try:
                session.rollback()
            except Exception:
                pass
            _fallback_stdout(level, source, message)
            return None
        finally:
            session.close()
    finally:
        _local.active = False


def log_warning(db: Session | None = None, *, source: str = "system",
                message: str = "", **kwargs) -> str | None:
    """Meaningful-warning shortcut (stored only if capture_warnings on)."""
    return log_system_event(db, level="warning", source=source,
                            message=message, **kwargs)
