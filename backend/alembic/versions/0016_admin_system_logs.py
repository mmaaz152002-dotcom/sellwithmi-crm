"""Admin system logs: system_logs + system_log_settings singleton.

Diagnostic error/warning/critical store for owner/admin, separate from
audit_logs. Deduped by unique fingerprint (occurrence_count/last_seen_at
updated on recurrence). user_id/business_id are plain strings (no FK) so
logs survive deletions and can be written sessionlessly during failures.
Settings singleton seeded: capture_warnings=true, retention 90 days,
max 10000 rows.
"""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "system_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("level", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("exception_type", sa.String(200), nullable=True),
        sa.Column("stack_trace", sa.Text(), nullable=True),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column("method", sa.String(10), nullable=True),
        sa.Column("path", sa.String(500), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("user_id", sa.String(36), nullable=True),
        sa.Column("business_id", sa.String(36), nullable=True),
        sa.Column("context", sa.JSON(), nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("occurrence_count", sa.Integer(),
                  server_default="1", nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("fingerprint", name="uq_system_logs_fingerprint"),
        sa.CheckConstraint("level IN ('error','warning','critical')",
                           name="ck_system_logs_level"),
        sa.CheckConstraint(
            "source IN ('api','worker','email','imap','automation','ai','system')",
            name="ck_system_logs_source"),
    )
    for column in ("level", "source", "request_id", "user_id", "business_id",
                   "fingerprint", "last_seen_at", "created_at"):
        op.create_index(f"ix_system_logs_{column}", "system_logs", [column])

    op.create_table(
        "system_log_settings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("capture_warnings", sa.Boolean(),
                  server_default=sa.true(), nullable=False),
        sa.Column("retention_days", sa.Integer(),
                  server_default="90", nullable=False),
        sa.Column("max_rows", sa.Integer(),
                  server_default="10000", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_system_log_settings_singleton"),
    )
    now = datetime.now(timezone.utc)
    op.bulk_insert(
        sa.table("system_log_settings",
                 sa.column("id", sa.Integer),
                 sa.column("capture_warnings", sa.Boolean),
                 sa.column("retention_days", sa.Integer),
                 sa.column("max_rows", sa.Integer),
                 sa.column("created_at", sa.DateTime(timezone=True)),
                 sa.column("updated_at", sa.DateTime(timezone=True))),
        [{"id": 1, "capture_warnings": True, "retention_days": 90,
          "max_rows": 10000, "created_at": now, "updated_at": now}])


def downgrade():
    op.drop_table("system_log_settings")
    for column in ("created_at", "last_seen_at", "fingerprint", "business_id",
                   "user_id", "request_id", "source", "level"):
        op.drop_index(f"ix_system_logs_{column}", table_name="system_logs")
    op.drop_table("system_logs")
