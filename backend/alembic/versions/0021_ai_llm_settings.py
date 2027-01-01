"""LLM configuration: global ai_global_settings singleton (default model,
per-task configs, budget alert percent) + per-business task_configs and
budget_alert_percent on ai_business_settings. No secrets: the OpenRouter
key stays in backend env only."""
from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ai_global_settings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("singleton_key", sa.String(20), nullable=False,
                  server_default="global"),
        sa.Column("default_model", sa.String(160), nullable=True),
        sa.Column("task_configs", sa.Text(), nullable=False,
                  server_default="{}"),
        sa.Column("budget_alert_percent", sa.Integer(), nullable=False,
                  server_default="80"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("singleton_key",
                            name="uq_ai_global_settings_singleton_key"),
    )
    op.add_column("ai_business_settings",
                  sa.Column("task_configs", sa.Text(), nullable=False,
                            server_default="{}"))
    op.add_column("ai_business_settings",
                  sa.Column("budget_alert_percent", sa.Integer(),
                            nullable=True))


def downgrade():
    op.drop_column("ai_business_settings", "budget_alert_percent")
    op.drop_column("ai_business_settings", "task_configs")
    op.drop_table("ai_global_settings")
