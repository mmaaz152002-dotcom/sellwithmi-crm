"""Remove seeded sample data. Usage: python -m app.remove_sample_data [--yes]
Deletes rows with source='sample_seed' in FK-safe order. Keeps businesses,
owner, pipelines/stages/products/templates/automation templates (useful
defaults), exit reasons, tags/lists created by seed are kept unless empty.
"""
import sys
from sqlalchemy import text
from .db import SessionLocal

# (table, where) in child-first order; tables without source handled by joins.
STEPS = [
    ("automation_enrollments", "contact_business_id IN (SELECT id FROM contact_businesses WHERE source='sample_seed')"),
    ("inbox_messages", "conversation_id IN (SELECT id FROM conversations WHERE source='sample_seed')"),
    ("conversations", "source='sample_seed'"),
    ("mailboxes", "source='sample_seed'"),
    ("email_sends", "campaign_id IN (SELECT id FROM email_campaigns WHERE source='sample_seed') OR sequence_id IN (SELECT id FROM email_sequences WHERE source='sample_seed')"),
    ("sequence_enrollments", "sequence_id IN (SELECT id FROM email_sequences WHERE source='sample_seed') OR contact_business_id IN (SELECT id FROM contact_businesses WHERE source='sample_seed')"),
    ("sequence_steps", "sequence_id IN (SELECT id FROM email_sequences WHERE source='sample_seed')"),
    ("email_sequences", "source='sample_seed'"),
    ("email_campaigns", "source='sample_seed'"),
    ("email_templates", "source='sample_seed'"),
    ("sending_accounts", "source='sample_seed'"),
    ("sending_domains", "domain LIKE '%.example'"),
    ("time_entries", "task_id IN (SELECT id FROM tasks WHERE source='sample_seed')"),
    ("task_comments", "task_id IN (SELECT id FROM tasks WHERE source='sample_seed')"),
    ("task_attachments", "task_id IN (SELECT id FROM tasks WHERE source='sample_seed')"),
    ("tasks", "source='sample_seed' OR project_id IN (SELECT id FROM projects WHERE source='sample_seed')"),
    ("project_stages", "project_id IN (SELECT id FROM projects WHERE source='sample_seed')"),
    ("projects", "source='sample_seed'"),
    ("payments", "source='sample_seed'"),
    ("invoice_line_items", "invoice_id IN (SELECT id FROM invoices WHERE source='sample_seed')"),
    ("invoices", "source='sample_seed'"),
    ("subscription_events", "subscription_id IN (SELECT id FROM subscriptions WHERE source='sample_seed')"),
    ("subscriptions", "source='sample_seed'"),
    ("expenses", "source='sample_seed'"),
    ("deal_exits", "deal_id IN (SELECT id FROM deals WHERE source='sample_seed')"),
    ("deal_stage_history", "deal_id IN (SELECT id FROM deals WHERE source='sample_seed')"),
    ("deal_line_items", "deal_id IN (SELECT id FROM deals WHERE source='sample_seed')"),
    ("deal_activities", "deal_id IN (SELECT id FROM deals WHERE source='sample_seed')"),
    ("deals", "source='sample_seed'"),
    ("notes", "contact_business_id IN (SELECT id FROM contact_businesses WHERE source='sample_seed')"),
    ("timeline_events", "contact_business_id IN (SELECT id FROM contact_businesses WHERE source='sample_seed')"),
    ("contact_businesses", "source='sample_seed'"),
    ("companies", "name LIKE '%(sample)%'"),
]

def main():
    if "--yes" not in sys.argv:
        print("Dry run. Re-run with --yes to delete sample_seed data.")
    db = SessionLocal(); total = 0
    try:
        for table, where in STEPS:
            try:
                n = db.execute(text(f"SELECT COUNT(*) FROM {table} WHERE {where}")).scalar() or 0
            except Exception as e:
                db.rollback(); print(f"skip {table}: {e.__class__.__name__}"); continue
            if n:
                print(f"{table}: {n} sample rows")
                total += n
                if "--yes" in sys.argv:
                    db.execute(text(f"DELETE FROM {table} WHERE {where}"))
        # orphan sample persons (no remaining business relationship)
        n = db.execute(text("SELECT COUNT(*) FROM contacts c WHERE c.email LIKE '%.example' "
                            "AND NOT EXISTS (SELECT 1 FROM contact_businesses cb WHERE cb.contact_id=c.id)")).scalar() or 0
        if n:
            print(f"contacts (orphan sample persons): {n}"); total += n
            if "--yes" in sys.argv:
                db.execute(text("DELETE FROM contacts WHERE email LIKE '%.example' "
                                "AND id NOT IN (SELECT contact_id FROM contact_businesses)"))
        if "--yes" in sys.argv: db.commit()
        print(f"{'Deleted' if '--yes' in sys.argv else 'Would delete'} {total} sample rows. "
              "Businesses, owner, pipelines, products and templates kept.")
    finally:
        db.close()

if __name__ == "__main__":
    main()
