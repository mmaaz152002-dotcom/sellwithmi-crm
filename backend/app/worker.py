"""Worker: polls DB email job queue (Phase 7). Run: python -m app.worker

DB-backed queue for now (idempotent dedupe keys); Redis/ARQ can replace the
transport later without changing job handlers in app.email_service.
Each stage is isolated: a failure is recorded in Admin Logs (source=worker)
and never stops the remaining stages. Retention cleanup for system logs
runs here too (throttled inside cleanup_system_logs).
"""
import logging, signal, time
from .db import SessionLocal
from .email_service import process_due_jobs
from .inbox_service import process_scheduled_replies, sync_all_mailboxes
from .automation_service import process_due_automations, run_scheduled_scans
from .project_service import scan_overdue_tasks
from .api_service import process_webhook_deliveries
from .notification_service import scan_trial_ending
from .system_log_service import cleanup_system_logs, log_system_event
from .contact_import import process_pending_imports
from .inbox_segmentation import archive_old_newsletters

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("worker")

def _stage(db, name, fn):
    """Run one worker stage; log + rollback on failure, keep going."""
    try:
        return fn()
    except Exception as exc:
        log.exception("worker stage %s failed", name)
        try: db.rollback()
        except Exception: pass
        log_system_event(level="error", source="worker",
                         message=f"Worker stage {name} failed: {exc}",
                         exc=exc, context={"stage": name})
        return None

def run_once(limit: int = 50):
    db = SessionLocal()
    try:
        results = _stage(db, "email_jobs",
                         lambda: process_due_jobs(db, limit=limit)) or []
        if results: log.info("processed %s email jobs", len(results))
        scheduled = _stage(db, "scheduled_replies",
                           lambda: process_scheduled_replies(db))
        if scheduled: log.info("sent %s scheduled inbox replies", len(scheduled))
        synced = _stage(db, "imap_sync", lambda: sync_all_mailboxes(db))
        def _archive_newsletters():
            n = archive_old_newsletters(db)
            if n: db.commit(); log.info("auto-archived %s newsletters", n)
        _stage(db, "newsletter_archive", _archive_newsletters)
        if synced: log.info("synced %s mailboxes", len(synced))
        def _automations():
            due = process_due_automations(db)
            scans = run_scheduled_scans(db)
            if due or scans:
                db.commit(); log.info("automations due=%s scans=%s", len(due), len(scans))
        _stage(db, "automations", _automations)
        def _webhooks():
            webhooks = process_webhook_deliveries(db)
            if webhooks:
                db.commit(); log.info("webhook deliveries %s", webhooks)
        _stage(db, "webhooks", _webhooks)
        def _trials():
            trials = scan_trial_ending(db)
            if trials["notifications"]:
                db.commit(); log.info("trial ending notifications %s", trials)
        _stage(db, "trial_scan", _trials)
        def _overdue():
            overdue = scan_overdue_tasks(db)
            if overdue["overdue_tasks"]:
                log.info("overdue task notifications %s", overdue)
        _stage(db, "overdue_scan", _overdue)
        def _cleanup():
            deleted = cleanup_system_logs(db)  # throttled
            if deleted:
                db.commit(); log.info("system log retention deleted %s", deleted)
        _stage(db, "system_log_cleanup", _cleanup)
        def _imports():
            done = process_pending_imports(db)
            if done: log.info("processed %s queued contact import job(s)", done)
        _stage(db, "contact_imports", _imports)
        return results
    finally:
        db.close()

_stop = False
def _handle(sig, frame):
    global _stop; _stop = True; log.info("worker shutdown requested (signal %s)", sig)

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _handle); signal.signal(signal.SIGINT, _handle)
    log.info("agency-crm worker started (polling every 30s)")
    while not _stop:
        try: run_once()
        except Exception as exc:
            log.exception("worker loop error")
            log_system_event(level="critical", source="worker",
                             message=f"Worker loop error: {exc}", exc=exc)
        for _ in range(30):
            if _stop: break
            time.sleep(1)
    log.info("agency-crm worker stopped cleanly")
