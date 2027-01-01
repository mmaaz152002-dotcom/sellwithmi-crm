"""One-time fresh-start reset. Usage: python -m app.reset_fresh [--yes]

Manual console command ONLY — never run by deployment/entrypoint/compose.
Wipes ALL business data (contacts, companies, deals, finance, email, inbox,
automations, projects, logs, credentials, ...) while preserving users/login,
businesses, memberships/roles and essential defaults (pipelines/stages,
exit reasons, finance categories, system-log settings, sessions).
Dry-run by default: prints row counts, deletes nothing without --yes.
"""
import sys

from sqlalchemy import func, inspect, select, update

from .db import SessionLocal
from .models import Base

# Preserved: identity/login, businesses, memberships, essential defaults.
KEEP_TABLES = {
    "users", "businesses", "memberships",
    "pipelines", "pipeline_stages", "exit_reasons", "finance_categories",
    "system_log_settings", "refresh_tokens", "notification_preferences",
    "push_subscriptions",
}

# Self-referential FKs nulled before bulk delete (Postgres-safe).
_NULL_FIRST = [("payments", "refund_of_payment_id"), ("tasks", "parent_task_id")]


def wipe_tables():
    """Tables to wipe, child-first (reverse FK dependency order)."""
    return [t for t in reversed(Base.metadata.sorted_tables) if t.name not in KEEP_TABLES]


def counts(db) -> dict[str, int]:
    existing = set(inspect(db.get_bind()).get_table_names())
    out = {}
    for table in wipe_tables():
        if table.name not in existing:
            continue
        n = db.execute(select(func.count()).select_from(table)).scalar() or 0
        if n:
            out[table.name] = n
    return out


def reset(db) -> dict[str, int]:
    """Delete all business data in one transaction; caller commits."""
    deleted = counts(db)
    tables = {t.name: t for t in Base.metadata.sorted_tables}
    for table_name, column in _NULL_FIRST:
        table = tables.get(table_name)
        if table is not None and column in table.c:
            db.execute(update(table).values({column: None}))
    existing = set(inspect(db.get_bind()).get_table_names())
    for table in wipe_tables():
        if table.name in existing:
            db.execute(table.delete())
    # Re-ensure essential defaults in case they were missing.
    from .bootstrap import ensure_defaults
    from .models import Business
    for business in db.query(Business).all():
        ensure_defaults(db, business)
    return deleted


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    confirmed = "--yes" in argv
    db = SessionLocal()
    try:
        rows = counts(db)
        total = sum(rows.values())
        for name, n in rows.items():
            print(f"{name}: {n} rows")
        if not confirmed:
            print(f"Dry run: would delete {total} rows across {len(rows)} tables. "
                  "Users, businesses, memberships, pipelines/stages, exit reasons "
                  "and finance categories are kept. Re-run with --yes to delete.")
            return
        reset(db)
        db.commit()
        print(f"Deleted {total} rows across {len(rows)} tables. Fresh start: "
              "owner login, businesses, memberships and defaults kept.")
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
