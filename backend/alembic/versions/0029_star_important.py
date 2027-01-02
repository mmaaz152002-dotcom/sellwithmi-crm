"""Star / important emails (per-user) + auto-star rules.

- conversation_user_states.is_starred/starred_at: my star on a shared
  mailbox is mine only (conversations.is_starred stays as legacy).
- inbox_settings.auto_star_categories/auto_star_senders: JSON rules;
  matching inbound mail is starred for users with mailbox access.
"""
from alembic import op
import sqlalchemy as sa

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversation_user_states",
                  sa.Column("is_starred", sa.Boolean(),
                            server_default=sa.false(), nullable=False))
    op.add_column("conversation_user_states",
                  sa.Column("starred_at", sa.DateTime(timezone=True),
                            nullable=True))
    op.add_column("conversation_user_states",
                  sa.Column("read_tracked", sa.Boolean(),
                            server_default=sa.true(), nullable=False))
    op.create_index("ix_conversation_user_states_is_starred",
                    "conversation_user_states", ["is_starred"])
    op.add_column("inbox_settings",
                  sa.Column("auto_star_categories", sa.Text(),
                            server_default="[]", nullable=False))
    op.add_column("inbox_settings",
                  sa.Column("auto_star_senders", sa.Text(),
                            server_default="[]", nullable=False))


def downgrade():
    op.drop_column("inbox_settings", "auto_star_senders")
    op.drop_column("inbox_settings", "auto_star_categories")
    op.drop_index("ix_conversation_user_states_is_starred",
                  table_name="conversation_user_states")
    op.drop_column("conversation_user_states", "read_tracked")
    op.drop_column("conversation_user_states", "starred_at")
    op.drop_column("conversation_user_states", "is_starred")
