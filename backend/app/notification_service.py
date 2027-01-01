"""Phase 13: notification preferences + web-push delivery.

In-app notifications are always the record of truth. Push is best-effort:
not configured (no VAPID keys) or a dead endpoint never breaks the action
that created the notification. The sender is injectable for tests; the
default uses pywebpush when installed + configured.
"""
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from .config import get_settings
from .system_log_service import log_warning
from .models import (Membership, Notification, NotificationPreference,
                     PushSubscription, Subscription, now)

log = logging.getLogger("notifications")

# notification_type -> preference field (None = always in-app, push if enabled)
PREF_BY_TYPE = {
    "new_reply": "replies", "positive_reply": "replies",
    "task_assigned": "tasks_due", "task_overdue": "tasks_due",
    "task_due": "tasks_due", "automation_task": "tasks_due",
    "payment_failed": "payment_failed",
    "trial_ending": "trial_ending",
    "mention": "mentions", "task_mention": "mentions",
}
PREF_FIELDS = ["push_enabled", "replies", "tasks_due", "payment_failed",
               "trial_ending", "mentions", "email_digest"]

# Injectable for tests: callable(subscription, payload_dict) -> None (raise on failure)
push_sender = None


def get_prefs(db: Session, user_id: str) -> NotificationPreference:
    prefs = db.query(NotificationPreference).filter_by(user_id=user_id).first()
    if not prefs:
        prefs = NotificationPreference(user_id=user_id)
        db.add(prefs)
        db.flush()
    return prefs


def prefs_dict(prefs: NotificationPreference) -> dict:
    return {f: getattr(prefs, f) for f in PREF_FIELDS}


def push_configured() -> bool:
    s = get_settings()
    return bool(s.vapid_public_key and s.vapid_private_key)


def _default_sender(sub: PushSubscription, payload: dict) -> None:
    from pywebpush import webpush  # optional dep, only when configured
    s = get_settings()
    webpush(subscription_info={
                "endpoint": sub.endpoint,
                "keys": {"p256dh": sub.p256dh, "auth": sub.auth_key}},
            data=json.dumps(payload),
            vapid_private_key=s.vapid_private_key,
            vapid_claims={"sub": s.vapid_subject})


def send_push(db: Session, user_id: str, title: str, body: str | None,
              link_url: str | None) -> dict:
    """Best-effort push to every device of a user. Returns counts; never raises."""
    if push_sender is None and not push_configured():
        return {"sent": 0, "failed": 0, "configured": False}
    sender = push_sender or _default_sender
    sent = failed = 0
    subs = db.query(PushSubscription).filter_by(user_id=user_id).all()
    for sub in subs:
        try:
            sender(sub, {"title": title, "body": body or "",
                         "url": link_url or "/", "tag": "agency-crm"})
            sub.failure_count = 0
            sent += 1
        except Exception as exc:  # dead endpoint etc: count, prune after 5
            failed += 1
            sub.failure_count = (sub.failure_count or 0) + 1
            log.warning("push failed user=%s err=%s", user_id, type(exc).__name__)
            log_warning(db, source="system",
                        message=f"Push notification failed: {exc}",
                        exc=exc, user_id=user_id,
                        context={"subscription_id": sub.id,
                                 "failure_count": sub.failure_count})
            if sub.failure_count >= 5:
                db.delete(sub)
    return {"sent": sent, "failed": failed, "configured": True}


def create_notification(db: Session, *, business_id: str, user_id: str,
                        notification_type: str, title: str, body: str | None = None,
                        entity_type: str | None = None, entity_id: str | None = None,
                        link_url: str | None = None, dedupe_key: str | None = None,
                        push: bool = True) -> Notification | None:
    """Create (deduped) in-app notification + optional push. Caller commits.

    Returns None when the user disabled this category or it already exists.
    Membership is rechecked so notifications never cross businesses.
    """
    if not user_id:
        return None
    if business_id and not db.query(Membership).filter_by(
            business_id=business_id, user_id=user_id).first():
        return None
    if dedupe_key and db.query(Notification).filter_by(
            dedupe_key=dedupe_key).first():
        return None
    prefs = get_prefs(db, user_id)
    field = PREF_BY_TYPE.get(notification_type)
    if field and not getattr(prefs, field):
        return None
    note = Notification(
        business_id=business_id, user_id=user_id,
        notification_type=notification_type, title=title[:300],
        body=(body or "")[:500] or None, entity_type=entity_type,
        entity_id=entity_id, link_url=link_url, dedupe_key=dedupe_key)
    db.add(note)
    db.flush()
    if push and prefs.push_enabled:
        send_push(db, user_id, note.title, note.body, link_url)
    return note


def notify_business_role(db: Session, business_id: str, roles: set[str], **kw) -> int:
    """Notify every member whose role is in `roles` (owner always included)."""
    count = 0
    for m in db.query(Membership).filter_by(business_id=business_id).all():
        if m.role in roles or m.role == "owner":
            if create_notification(db, business_id=business_id,
                                   user_id=m.user_id, **kw):
                count += 1
    return count


def scan_trial_ending(db: Session, within_days: int = 3) -> dict:
    """Notify owner/manager/finance once per trial ending soon. Caller commits."""
    horizon = now() + timedelta(days=within_days)
    subs = (db.query(Subscription)
            .filter(Subscription.status == "trial",
                    Subscription.trial_end_at.isnot(None),
                    Subscription.trial_end_at >= now(),
                    Subscription.trial_end_at <= horizon,
                    Subscription.deleted_at.is_(None)).all())
    created = 0
    for sub in subs:
        created += notify_business_role(
            db, sub.business_id, {"manager", "finance"},
            notification_type="trial_ending",
            title=f"Trial ending soon: {sub.name}",
            body=f"Trial ends {sub.trial_end_at.date().isoformat()}",
            entity_type="subscription", entity_id=sub.id,
            link_url="/finance",
            dedupe_key=f"trial-ending:{sub.id}:{sub.trial_end_at.date().isoformat()}")
    return {"trials": len(subs), "notifications": created}
