"""MCP P2: idempotency records for write tools (docs/MCP.md 2.5).
One row per (credential, tool, idempotency_key); the stored response
replays on retry, a payload mismatch is a 409 conflict."""
from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mcp_idempotency_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), nullable=True),
        sa.Column("credential_key", sa.String(120), nullable=False),
        sa.Column("tool_name", sa.String(120), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("response_body", sa.Text(), nullable=False,
                  server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("credential_key", "tool_name",
                            "idempotency_key", name="uq_mcp_idempotency"),
    )
    for col in ("business_id", "credential_key", "tool_name",
                "idempotency_key", "created_at"):
        op.create_index(f"ix_mcp_idempotency_records_{col}",
                        "mcp_idempotency_records", [col])


def downgrade():
    op.drop_table("mcp_idempotency_records")
