"""Email block editor: design_json/preheader on templates, campaigns,
sequence steps, footer, signature + email_media, business_brand_kits,
email_saved_blocks, email_design_versions. body_html/body_text stay the
compiled output so sending is unchanged."""
from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

COLUMNS = [
    ("email_templates", "design_json", sa.Text()),
    ("email_templates", "preheader", sa.String(200)),
    ("email_campaigns", "design_json", sa.Text()),
    ("email_campaigns", "preheader", sa.String(200)),
    ("sequence_steps", "design_json", sa.Text()),
    ("sequence_steps", "design_json_b", sa.Text()),
    ("sequence_steps", "preheader", sa.String(200)),
    ("business_email_footers", "design_json", sa.Text()),
    ("user_business_signatures", "design_json", sa.Text()),
]


def upgrade():
    for table, name, type_ in COLUMNS:
        op.add_column(table, sa.Column(name, type_, nullable=True))
    op.create_table(
        "email_media",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.String(300), nullable=False, server_default=""),
        sa.Column("storage_key", sa.String(500), nullable=False),
        sa.Column("content_type", sa.String(60), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("alt_text", sa.String(300), nullable=False, server_default=""),
        sa.Column("uploaded_by_user_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_email_media_business_id", "email_media", ["business_id"])
    op.create_table(
        "business_brand_kits",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("logo_url", sa.String(1000), nullable=True),
        sa.Column("logo_alt", sa.String(300), nullable=True),
        sa.Column("primary_color", sa.String(7), nullable=False, server_default="#007A38"),
        sa.Column("secondary_color", sa.String(7), nullable=False, server_default="#2E2E2E"),
        sa.Column("background_color", sa.String(7), nullable=False, server_default="#F7F7F7"),
        sa.Column("text_color", sa.String(7), nullable=False, server_default="#2E2E2E"),
        sa.Column("link_color", sa.String(7), nullable=False, server_default="#007A38"),
        sa.Column("font_family", sa.String(40), nullable=False, server_default="arial"),
        sa.Column("button_background", sa.String(7), nullable=False, server_default="#007A38"),
        sa.Column("button_color", sa.String(7), nullable=False, server_default="#ffffff"),
        sa.Column("button_radius", sa.Integer(), nullable=False, server_default="8"),
        sa.Column("updated_by_user_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("business_id", name="uq_business_brand_kit_business"),
    )
    op.create_index("ix_business_brand_kits_business_id", "business_brand_kits", ["business_id"])
    op.create_table(
        "email_saved_blocks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("block_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_email_saved_blocks_business_id", "email_saved_blocks", ["business_id"])
    op.create_table(
        "email_design_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), nullable=False),
        sa.Column("entity_type", sa.String(40), nullable=False),
        sa.Column("entity_id", sa.String(36), nullable=False),
        sa.Column("subject", sa.String(500), nullable=False, server_default=""),
        sa.Column("design_json", sa.Text(), nullable=True),
        sa.Column("body_html", sa.Text(), nullable=False, server_default=""),
        sa.Column("body_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by_user_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_email_design_versions_business_id", "email_design_versions", ["business_id"])
    op.create_index("ix_email_design_versions_entity_type", "email_design_versions", ["entity_type"])
    op.create_index("ix_email_design_versions_entity_id", "email_design_versions", ["entity_id"])
    op.create_index("ix_email_design_versions_created_at", "email_design_versions", ["created_at"])


def downgrade():
    op.drop_table("email_design_versions")
    op.drop_table("email_saved_blocks")
    op.drop_table("business_brand_kits")
    op.drop_table("email_media")
    for table, name, _ in reversed(COLUMNS):
        op.drop_column(table, name)
