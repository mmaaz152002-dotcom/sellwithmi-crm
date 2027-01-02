"""Omni inbox + AI segmentation.

- conversations.category/confidence/reason/source/categorized_at
- mailboxes.color, email_identities.color (badge segregation)
- conversation_user_states (per-user read state on shared mailboxes)
- inbox_sender_rules (manual correction -> sender rule)
- inbox_settings (notify categories, newsletter auto-archive, AI toggle)
- Merge legacy per-user mailbox shadows into one shared mailbox per
  business+identity (repoint conversations/messages, soft-delete dupes).
"""
from alembic import op
import sqlalchemy as sa

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversations", sa.Column("category", sa.String(30), nullable=True))
    op.add_column("conversations", sa.Column("category_confidence", sa.Integer(), nullable=True))
    op.add_column("conversations", sa.Column("category_reason", sa.String(300), nullable=True))
    op.add_column("conversations", sa.Column("category_source", sa.String(20), nullable=True))
    op.add_column("conversations", sa.Column("categorized_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_conversations_category", "conversations", ["category"])
    op.add_column("mailboxes", sa.Column("color", sa.String(20), nullable=True))
    op.add_column("email_identities", sa.Column("color", sa.String(20), nullable=True))
    op.create_table(
        "conversation_user_states",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36),
                  sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("conversation_id", "user_id", name="uq_conv_user_state"),
    )
    op.create_index("ix_conversation_user_states_conversation_id",
                    "conversation_user_states", ["conversation_id"])
    op.create_index("ix_conversation_user_states_user_id",
                    "conversation_user_states", ["user_id"])
    op.create_table(
        "inbox_sender_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sender_email", sa.String(320), nullable=False),
        sa.Column("category", sa.String(30), nullable=False),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("business_id", "sender_email", name="uq_inbox_sender_rule"),
    )
    op.create_index("ix_inbox_sender_rules_business_id", "inbox_sender_rules", ["business_id"])
    op.create_index("ix_inbox_sender_rules_sender_email", "inbox_sender_rules", ["sender_email"])
    op.create_table(
        "inbox_settings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("notify_categories", sa.Text(), nullable=False,
                  server_default='["customer_lead", "support"]'),
        sa.Column("auto_archive_newsletters_days", sa.Integer(), nullable=True),
        sa.Column("ai_segmentation", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("business_id", name="uq_inbox_settings_business"),
    )
    op.create_index("ix_inbox_settings_business_id", "inbox_settings", ["business_id"])
    # Merge duplicate per-user mailbox shadows (same business+identity).
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        "SELECT id, business_id, email_identity_id, created_at FROM mailboxes "
        "WHERE email_identity_id IS NOT NULL AND deleted_at IS NULL "
        "ORDER BY business_id, email_identity_id, created_at")).fetchall()
    groups = {}
    for row in rows:
        groups.setdefault((row[1], row[2]), []).append(row[0])
    for (_bid, _ident), ids in groups.items():
        canonical = ids[0]
        bind.execute(sa.text(
            "UPDATE mailboxes SET assignment_user_id = NULL WHERE id = :id"),
            {"id": canonical})
        for dup in ids[1:]:
            bind.execute(sa.text(
                "UPDATE conversations SET mailbox_id = :c WHERE mailbox_id = :d"),
                {"c": canonical, "d": dup})
            bind.execute(sa.text(
                "UPDATE inbox_messages SET mailbox_id = :c WHERE mailbox_id = :d"),
                {"c": canonical, "d": dup})
            bind.execute(sa.text(
                "UPDATE mailboxes SET is_active = :f, deleted_at = CURRENT_TIMESTAMP "
                "WHERE id = :d"), {"f": False, "d": dup})


def downgrade():
    op.drop_table("inbox_settings")
    op.drop_table("inbox_sender_rules")
    op.drop_table("conversation_user_states")
    op.drop_column("email_identities", "color")
    op.drop_column("mailboxes", "color")
    op.drop_index("ix_conversations_category", table_name="conversations")
    for col in ("categorized_at", "category_source", "category_reason",
                "category_confidence", "category"):
        op.drop_column("conversations", col)
