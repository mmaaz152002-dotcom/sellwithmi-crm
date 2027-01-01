"""20k scalability hardening: import_jobs + composite hot-path indexes
+ Postgres pg_trgm trigram search indexes (guarded; SQLite skips them
and falls back to LIKE scans over the business slice).

Composite list mirrors app.models.COMPOSITE_INDEXES so create_all
(tests/load test) and migrated databases agree.
"""
from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

COMPOSITE_INDEXES = [
    ('ix_cb_business_deleted_created', 'contact_businesses', ['business_id', 'deleted_at', 'created_at']),
    ('ix_cb_business_lifecycle_deleted', 'contact_businesses', ['business_id', 'lifecycle_stage', 'deleted_at']),
    ('ix_cb_business_email_status_deleted', 'contact_businesses', ['business_id', 'email_status', 'deleted_at']),
    ('ix_cb_business_owner_deleted', 'contact_businesses', ['business_id', 'owner_user_id', 'deleted_at']),
    ('ix_cb_business_company_deleted', 'contact_businesses', ['business_id', 'company_id', 'deleted_at']),
    ('ix_companies_business_deleted_name', 'companies', ['business_id', 'deleted_at', 'name']),
    ('ix_contact_tags_business_tag_cb', 'contact_tags', ['business_id', 'tag_id', 'contact_business_id']),
    ('ix_contact_list_members_business_list_cb', 'contact_list_members', ['business_id', 'list_id', 'contact_business_id']),
    ('ix_deals_business_pipeline_stage_created', 'deals', ['business_id', 'pipeline_id', 'stage_id', 'deleted_at', 'created_at']),
    ('ix_deals_business_status_next_action', 'deals', ['business_id', 'status', 'deleted_at', 'next_action_date']),
    ('ix_deals_business_owner_status', 'deals', ['business_id', 'owner_user_id', 'status', 'deleted_at']),
    ('ix_deals_business_contact_deleted', 'deals', ['business_id', 'contact_business_id', 'deleted_at']),
    ('ix_deal_history_business_pipeline_stage_created', 'deal_stage_history', ['business_id', 'pipeline_id', 'to_stage_id', 'created_at']),
    ('ix_deal_history_deal_created', 'deal_stage_history', ['deal_id', 'created_at']),
    ('ix_deal_exits_business_created_type', 'deal_exits', ['business_id', 'created_at', 'exit_type']),
    ('ix_conversations_business_status_last', 'conversations', ['business_id', 'status', 'deleted_at', 'last_message_at']),
    ('ix_conversations_business_class_last', 'conversations', ['business_id', 'classification', 'last_message_at']),
    ('ix_conversations_business_assigned_last', 'conversations', ['business_id', 'assigned_user_id', 'last_message_at']),
    ('ix_conversations_business_needs_reply_last', 'conversations', ['business_id', 'needs_reply', 'last_message_at']),
    ('ix_inbox_messages_conv_direction_created', 'inbox_messages', ['conversation_id', 'direction', 'created_at']),
    ('ix_email_sends_business_status_sent', 'email_sends', ['business_id', 'status', 'sent_at']),
    ('ix_email_sends_campaign_status', 'email_sends', ['campaign_id', 'status']),
    ('ix_timeline_business_contact_created', 'timeline_events', ['business_id', 'contact_business_id', 'created_at']),
    ('ix_timeline_business_created', 'timeline_events', ['business_id', 'created_at']),
    ('ix_payments_business_status_paid', 'payments', ['business_id', 'status', 'deleted_at', 'paid_at']),
    ('ix_expenses_business_status_date', 'expenses', ['business_id', 'status', 'deleted_at', 'expense_date']),
    ('ix_subscriptions_business_status_deleted', 'subscriptions', ['business_id', 'status', 'deleted_at']),
    ('ix_invoices_business_status_deleted', 'invoices', ['business_id', 'status', 'deleted_at']),
    ('ix_suppressions_business_email', 'email_suppressions', ['business_id', 'email']),
    ('ix_automations_business_status_trigger', 'automations', ['business_id', 'status', 'trigger_type', 'deleted_at']),
    ('ix_automation_enrollments_business_status_due', 'automation_enrollments', ['business_id', 'status', 'due_at']),
    ('ix_email_jobs_status_run_at', 'email_jobs', ['status', 'run_at']),
    ('ix_import_jobs_business_status_created', 'import_jobs', ['business_id', 'status', 'created_at']),
    ('ix_tasks_business_status_due', 'tasks', ['business_id', 'status', 'deleted_at', 'due_at']),
]

# (index name, table, expression) — Postgres only.
TRIGRAM_INDEXES = [
    ("ix_contacts_first_name_trgm", "contacts", "lower(first_name)"),
    ("ix_contacts_last_name_trgm", "contacts", "lower(last_name)"),
    ("ix_contacts_full_name_trgm", "contacts", "lower(first_name || ' ' || last_name)"),
    ("ix_contacts_email_trgm", "contacts", "lower(email)"),
    ("ix_companies_name_trgm", "companies", "lower(name)"),
    ("ix_companies_domain_trgm", "companies", "lower(domain)"),
    ("ix_deals_title_trgm", "deals", "lower(title)"),
    ("ix_deals_description_trgm", "deals", "lower(description)"),
    ("ix_conversations_subject_trgm", "conversations", "lower(subject)"),
    ("ix_conversations_participant_email_trgm", "conversations",
     "lower(participant_email)"),
    ("ix_conversations_participant_name_trgm", "conversations",
     "lower(participant_name)"),
]


def upgrade():
    op.create_table(
        "import_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("actor_user_id", sa.String(36), nullable=True),
        sa.Column("kind", sa.String(30), nullable=False, server_default="contacts_csv"),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("file_path", sa.String(500), nullable=False),
        sa.Column("options", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("total_rows", sa.Integer(), nullable=True),
        sa.Column("processed_rows", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("errors", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_import_jobs_business_id", "import_jobs", ["business_id"])
    op.create_index("ix_import_jobs_status", "import_jobs", ["status"])
    op.create_index("ix_import_jobs_created_at", "import_jobs", ["created_at"])
    for name, table, cols in COMPOSITE_INDEXES:
        op.create_index(name, table, cols)
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
        for name, table, expr in TRIGRAM_INDEXES:
            op.execute(
                f"CREATE INDEX IF NOT EXISTS {name} ON {table} "
                f"USING gin (({expr}) gin_trgm_ops)")


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        for name, _table, _expr in TRIGRAM_INDEXES:
            op.execute(f"DROP INDEX IF EXISTS {name}")
    for name, table, _cols in reversed(COMPOSITE_INDEXES):
        op.drop_index(name, table_name=table)
    op.drop_index("ix_import_jobs_created_at", table_name="import_jobs")
    op.drop_index("ix_import_jobs_status", table_name="import_jobs")
    op.drop_index("ix_import_jobs_business_id", table_name="import_jobs")
    op.drop_table("import_jobs")
