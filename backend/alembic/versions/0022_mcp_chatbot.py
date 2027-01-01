"""MCP P0 foundation + in-CRM chatbot: master/channel settings (master
default OFF), per-business channel overrides, tool/group toggle+tier
settings, per-call usage log (external MCP + chatbot), chat
conversations/messages. No secrets in any of these tables."""
from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mcp_settings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("singleton_key", sa.String(20), nullable=False,
                  server_default="global"),
        sa.Column("enabled", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.Column("external_enabled", sa.Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column("chatbot_enabled", sa.Boolean(), nullable=False,
                  server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("singleton_key",
                            name="uq_mcp_settings_singleton_key"),
    )
    op.create_table(
        "mcp_business_settings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("external_enabled", sa.Boolean(), nullable=True),
        sa.Column("chatbot_enabled", sa.Boolean(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("business_id",
                            name="uq_mcp_business_settings_business"),
    )
    op.create_index("ix_mcp_business_settings_business_id",
                    "mcp_business_settings", ["business_id"])
    op.create_table(
        "mcp_tool_settings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("scope_key", sa.String(160), nullable=False),
        sa.Column("tool_name", sa.String(120), nullable=True),
        sa.Column("group_name", sa.String(60), nullable=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"),
                  nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("approval_tier", sa.String(20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("scope_key",
                            name="uq_mcp_tool_settings_scope_key"),
    )
    op.create_index("ix_mcp_tool_settings_scope_key", "mcp_tool_settings",
                    ["scope_key"])
    op.create_index("ix_mcp_tool_settings_tool_name", "mcp_tool_settings",
                    ["tool_name"])
    op.create_index("ix_mcp_tool_settings_group_name", "mcp_tool_settings",
                    ["group_name"])
    op.create_index("ix_mcp_tool_settings_business_id", "mcp_tool_settings",
                    ["business_id"])
    op.create_table(
        "mcp_call_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("tool_name", sa.String(120), nullable=False),
        sa.Column("group_name", sa.String(60), nullable=True),
        sa.Column("business_id", sa.String(36), nullable=True),
        sa.Column("user_id", sa.String(36), nullable=True),
        sa.Column("api_key_id", sa.String(36), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False,
                  server_default=sa.false()),
        sa.Column("error_code", sa.String(60), nullable=True),
        sa.Column("approval_tier", sa.String(20), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False,
                  server_default="0"),
        sa.Column("args_summary", sa.Text(), nullable=False,
                  server_default="{}"),
        sa.Column("request_id", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ("source", "tool_name", "group_name", "business_id",
                "user_id", "api_key_id", "success", "error_code",
                "created_at"):
        op.create_index(f"ix_mcp_call_logs_{col}", "mcp_call_logs", [col])
    op.create_table(
        "chat_conversations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("title", sa.String(200), nullable=False,
                  server_default=""),
        sa.Column("status", sa.String(30), nullable=False,
                  server_default="active"),
        sa.Column("pending_confirmation", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_chat_conversations_user_id", "chat_conversations",
                    ["user_id"])
    op.create_index("ix_chat_conversations_business_id",
                    "chat_conversations", ["business_id"])
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("conversation_id", sa.String(36),
                  sa.ForeignKey("chat_conversations.id",
                                ondelete="CASCADE"),
                  nullable=False),
        sa.Column("business_id", sa.String(36), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=True),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        sa.Column("tool_calls", sa.Text(), nullable=False,
                  server_default="[]"),
        sa.Column("tool_call_id", sa.String(120), nullable=True),
        sa.Column("model", sa.String(160), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False,
                  server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False,
                  server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False,
                  server_default="0"),
        sa.Column("cost_microusd", sa.Integer(), nullable=False,
                  server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for col in ("conversation_id", "business_id", "user_id", "role",
                "created_at"):
        op.create_index(f"ix_chat_messages_{col}", "chat_messages", [col])


def downgrade():
    op.drop_table("chat_messages")
    op.drop_table("chat_conversations")
    op.drop_table("mcp_call_logs")
    op.drop_table("mcp_tool_settings")
    op.drop_table("mcp_business_settings")
    op.drop_table("mcp_settings")
