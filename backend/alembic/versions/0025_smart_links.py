"""Smart Links: smart_links + smart_link_clicks.

Per-business reusable links served at /s/<slug> (slug unique per business;
the signed click token carries business+link ids to disambiguate the same
slug across businesses). Clicks record human/bot/invalid-token hits with
the executed-action JSON log that doubles as the dedupe record.
"""
from alembic import op
import sqlalchemy as sa

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "smart_links",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("slug", sa.String(120), nullable=False),
        sa.Column("destination_url", sa.Text(), nullable=False),
        sa.Column("actions", sa.Text(), server_default="[]", nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(),
                  nullable=False),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("business_id", "slug",
                            name="uq_smart_link_business_slug"),
    )
    op.create_index("ix_smart_links_business_id", "smart_links",
                    ["business_id"])
    op.create_index("ix_smart_links_slug", "smart_links", ["slug"])
    op.create_index("ix_smart_links_is_active", "smart_links", ["is_active"])
    op.create_table(
        "smart_link_clicks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), nullable=False),
        sa.Column("smart_link_id", sa.String(36),
                  sa.ForeignKey("smart_links.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("contact_business_id", sa.String(36),
                  sa.ForeignKey("contact_businesses.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("contact_id", sa.String(36), nullable=True),
        sa.Column("source_type", sa.String(30), nullable=True),
        sa.Column("source_id", sa.String(36), nullable=True),
        sa.Column("email_send_id", sa.String(36), nullable=True),
        sa.Column("clicked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ip_hash", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(500), nullable=True),
        sa.Column("device", sa.String(30), server_default="unknown",
                  nullable=False),
        sa.Column("client", sa.String(60), server_default="unknown",
                  nullable=False),
        sa.Column("is_bot", sa.Boolean(), server_default=sa.false(),
                  nullable=False),
        sa.Column("bot_reason", sa.String(120), nullable=True),
        sa.Column("token_valid", sa.Boolean(), server_default=sa.false(),
                  nullable=False),
        sa.Column("actions_executed", sa.Text(), server_default="[]",
                  nullable=False),
        sa.Column("dedupe_key", sa.String(240), nullable=True),
        sa.Column("deduped", sa.Boolean(), server_default=sa.false(),
                  nullable=False),
    )
    for col in ("business_id", "smart_link_id", "contact_business_id",
                "contact_id", "source_type", "source_id", "email_send_id",
                "clicked_at", "is_bot", "dedupe_key"):
        op.create_index(f"ix_smart_link_clicks_{col}", "smart_link_clicks",
                        [col])


def downgrade():
    op.drop_table("smart_link_clicks")
    op.drop_table("smart_links")
