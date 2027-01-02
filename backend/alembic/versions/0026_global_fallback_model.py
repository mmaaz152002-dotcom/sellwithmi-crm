"""Global fallback model: ai_global_settings.fallback_model +
ai_business_settings.fallback_model (per-business override) +
ai_usage_logs.fallback_from/fallback_reason (which model answered
via fallback, and why)."""
from alembic import op
import sqlalchemy as sa

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ai_global_settings",
                  sa.Column("fallback_model", sa.String(160), nullable=True))
    op.add_column("ai_business_settings",
                  sa.Column("fallback_model", sa.String(160), nullable=True))
    op.add_column("ai_usage_logs",
                  sa.Column("fallback_from", sa.String(160), nullable=True))
    op.add_column("ai_usage_logs",
                  sa.Column("fallback_reason", sa.String(40), nullable=True))


def downgrade():
    op.drop_column("ai_usage_logs", "fallback_reason")
    op.drop_column("ai_usage_logs", "fallback_from")
    op.drop_column("ai_business_settings", "fallback_model")
    op.drop_column("ai_global_settings", "fallback_model")
