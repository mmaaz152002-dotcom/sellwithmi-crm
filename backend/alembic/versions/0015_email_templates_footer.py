"""Email templates visibility/purpose + business footer + user signature.

Existing templates become shared (current behavior preserved) with purpose
mapped from category. New tables: business_email_footers (one per business)
and user_business_signatures (one per business+user).
"""
import json
import re

from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

_PURPOSE_BY_CATEGORY = {
    "reply": "reply", "inbox": "reply", "inbox_reply": "reply",
    "campaign": "campaign", "cold_outreach": "campaign", "cold": "campaign",
    "sequence": "campaign", "marketing": "campaign", "newsletter": "campaign",
    "general": "general",
}
_VAR_RE = re.compile(r"\{\{\s*([a-zA-Z][a-zA-Z0-9_]*)(?:\|[^}]*)?\}\}")


def upgrade():
    with op.batch_alter_table("email_templates") as batch:
        batch.add_column(sa.Column("visibility", sa.String(20),
                                   server_default="shared", nullable=False))
        batch.add_column(sa.Column("purpose", sa.String(20),
                                   server_default="general", nullable=False))
        batch.add_column(sa.Column("variables", sa.Text(),
                                   server_default="[]", nullable=False))
    op.create_index("ix_email_templates_visibility", "email_templates", ["visibility"])
    op.create_index("ix_email_templates_purpose", "email_templates", ["purpose"])
    op.create_index("ix_email_templates_created_by_user_id", "email_templates",
                    ["created_by_user_id"])

    # Backfill purpose from category + extracted variable names.
    conn = op.get_bind()
    rows = conn.execute(sa.text(
        "SELECT id, category, subject, body_html, body_text FROM email_templates")).fetchall()
    for row in rows:
        purpose = _PURPOSE_BY_CATEGORY.get((row.category or "").strip().lower(), "general")
        variables = []
        for text in (row.subject, row.body_html, row.body_text):
            for name in _VAR_RE.findall(text or ""):
                if name not in variables:
                    variables.append(name)
        conn.execute(
            sa.text("UPDATE email_templates SET visibility='shared', purpose=:purpose, "
                    "variables=:variables WHERE id=:id"),
            {"purpose": purpose, "variables": json.dumps(variables), "id": row.id})

    op.create_table(
        "business_email_footers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("body_html", sa.Text(), server_default="", nullable=False),
        sa.Column("body_text", sa.Text(), server_default="", nullable=False),
        sa.Column("logo_url", sa.String(1000), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("links", sa.Text(), server_default="[]", nullable=False),
        sa.Column("legal_text", sa.Text(), nullable=True),
        sa.Column("updated_by_user_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("business_id", name="uq_business_email_footer_business"),
    )
    op.create_index("ix_business_email_footers_business_id",
                    "business_email_footers", ["business_id"])

    op.create_table(
        "user_business_signatures",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(36),
                  sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("body_html", sa.Text(), server_default="", nullable=False),
        sa.Column("body_text", sa.Text(), server_default="", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("business_id", "user_id",
                            name="uq_user_business_signature"),
    )
    op.create_index("ix_user_business_signatures_business_id",
                    "user_business_signatures", ["business_id"])
    op.create_index("ix_user_business_signatures_user_id",
                    "user_business_signatures", ["user_id"])


def downgrade():
    op.drop_index("ix_user_business_signatures_user_id",
                  table_name="user_business_signatures")
    op.drop_index("ix_user_business_signatures_business_id",
                  table_name="user_business_signatures")
    op.drop_table("user_business_signatures")
    op.drop_index("ix_business_email_footers_business_id",
                  table_name="business_email_footers")
    op.drop_table("business_email_footers")
    op.drop_index("ix_email_templates_created_by_user_id", table_name="email_templates")
    op.drop_index("ix_email_templates_purpose", table_name="email_templates")
    op.drop_index("ix_email_templates_visibility", table_name="email_templates")
    with op.batch_alter_table("email_templates") as batch:
        batch.drop_column("variables")
        batch.drop_column("purpose")
        batch.drop_column("visibility")
