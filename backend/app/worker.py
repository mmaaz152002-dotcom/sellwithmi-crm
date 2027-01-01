"""Worker: polls DB email job queue (Phase 7). Run: python -m app.worker

DB-backed queue for now (idempotent dedupe keys); Redis/ARQ can replace the
transport later without changing job handlers in app.email_service.
"""
import logging, signal, time
from .db import SessionLocal
from .email_service import process_due_jobs
from .inbox_service import process_scheduled_replies, sync_all_mailboxes
from .automation_service import process_due_automations, run_scheduled_scans
from .project_service import scan_overdue_tasks
from .api_service import process_webhook_deliveries
from .notification_service import scan_trial_ending

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("worker")

def run_once(limit: int = 50):
    db = SessionLocal()
    try:
        results = process_due_jobs(db, limit=limit)
        if results: log.info("processed %s email jobs", len(results))
        scheduled = process_scheduled_replies(db)
        if scheduled: log.info("sent %s scheduled inbox replies", len(scheduled))
        synced = sync_all_mailboxes(db)
        if synced: log.info("synced %s mailboxes", len(synced))
        due = process_due_automations(db)
        scans = run_scheduled_scans(db)
        if due or scans:
            db.commit(); log.info("automations due=%s scans=%s", len(due), len(scans))
        webhooks = process_webhook_deliveries(db)
        if webhooks:
            db.commit(); log.info("webhook deliveries %s", webhooks)
        trials = scan_trial_ending(db)
        if trials["notifications"]:
            db.commit(); log.info("trial ending notifications %s", trials)
        overdue = scan_overdue_tasks(db)
        if overdue["overdue_tasks"]: log.info("overdue task notifications %s", overdue)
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
        except Exception: log.exception("worker loop error")
        for _ in range(30):
            if _stop: break
            time.sleep(1)
    log.info("agency-crm worker stopped cleanly")
