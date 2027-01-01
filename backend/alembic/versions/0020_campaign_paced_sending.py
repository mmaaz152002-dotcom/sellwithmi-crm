"""Professional campaigns + paced sending: audience builder JSON/mode,
pace plan on email_campaigns, campaign_recipients queue (scheduled_for),
email_events (top links / device / client), suppression campaign
attribution, send scheduled/delivered/bounced timestamps."""
from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

CAMPAIGN_COLUMNS = [
    ("audience_json", sa.Text(), "{}"),
    ("audience_mode", sa.String(20), "snapshot"),
    ("audience_count", sa.Integer(), "0"),
    ("audience_snapshot_at", sa.DateTime(timezone=True), None),
    ("send_mode", sa.String(20), "immediate"),
    ("pace_per_day", sa.Integer(), None),
    ("pace_start_date", sa.String(10), None),
    ("pace_time", sa.String(5), "09:00"),
    ("pace_timezone", sa.String(64), "Europe/Budapest"),
    ("pace_weekdays_only", sa.Boolean(), sa.false()),
    ("pace_spread_hours", sa.Float(), "0"),
    ("pace_ramp_amount", sa.Integer(), "0"),
    ("pace_ramp_percent", sa.Integer(), "0"),
    ("pace_cap", sa.Integer(), None),
    ("launched_at", sa.DateTime(timezone=True), None),
    ("completed_at", sa.DateTime(timezone=True), None),
    ("archived_at", sa.DateTime(timezone=True), None),
    ("test_sent_at", sa.DateTime(timezone=True), None),
    ("test_sent_to", sa.String(320), None),
]


def upgrade():
    for name, type_, default in CAMPAIGN_COLUMNS:
        op.add_column("email_campaigns", sa.Column(
            name, type_, nullable=True, server_default=default))
    # Existing scheduled campaigns keep their meaning.
    op.execute("UPDATE email_campaigns SET send_mode='scheduled' "
               "WHERE scheduled_at IS NOT NULL AND status IN ('draft','scheduled')")
    op.execute("UPDATE email_campaigns SET audience_json='{}' "
               "WHERE audience_json IS NULL")
    op.add_column("email_suppressions",
                  sa.Column("campaign_id", sa.String(36), nullable=True))
    op.create_index("ix_email_suppressions_campaign_id",
                    "email_suppressions", ["campaign_id"])
    for name in ("scheduled_for", "delivered_at", "bounced_at"):
        op.add_column("email_sends",
                      sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_email_sends_scheduled_for", "email_sends", ["scheduled_for"])

    op.create_table(
        "campaign_recipients",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), nullable=False),
        sa.Column("campaign_id", sa.String(36),
                  sa.ForeignKey("email_campaigns.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("contact_business_id", sa.String(36),
                  sa.ForeignKey("contact_businesses.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("name", sa.String(240), nullable=False, server_default=""),
        sa.Column("status", sa.String(30), nullable=False, server_default="pending"),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("variant", sa.String(1), nullable=False, server_default="A"),
        sa.Column("email_send_id", sa.String(36), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(500), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("campaign_id", "contact_business_id",
                            name="uq_campaign_recipient_contact"),
        sa.UniqueConstraint("campaign_id", "email",
                            name="uq_campaign_recipient_email"),
    )
    for name, cols in [
            ("ix_campaign_recipients_business_id", ["business_id"]),
            ("ix_campaign_recipients_campaign_id", ["campaign_id"]),
            ("ix_campaign_recipients_contact_business_id", ["contact_business_id"]),
            ("ix_campaign_recipients_email", ["email"]),
            ("ix_campaign_recipients_status", ["status"]),
            ("ix_campaign_recipients_scheduled_for", ["scheduled_for"]),
            ("ix_campaign_recipients_position", ["position"]),
            ("ix_campaign_recipients_email_send_id", ["email_send_id"]),
            ("ix_campaign_recipients_sent_at", ["sent_at"]),
            ("ix_campaign_recipients_campaign_status_sched",
             ["campaign_id", "status", "scheduled_for"]),
            ("ix_campaign_recipients_business_status_sched",
             ["business_id", "status", "scheduled_for"])]:
        op.create_index(name, "campaign_recipients", cols)

    op.create_table(
        "email_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36), nullable=False),
        sa.Column("campaign_id", sa.String(36), nullable=True),
        sa.Column("email_send_id", sa.String(36), nullable=True),
        sa.Column("contact_business_id", sa.String(36), nullable=True),
        sa.Column("event_type", sa.String(20), nullable=False),
        sa.Column("url", sa.String(2000), nullable=True),
        sa.Column("user_agent", sa.String(500), nullable=True),
        sa.Column("device", sa.String(30), nullable=False, server_default="unknown"),
        sa.Column("client", sa.String(60), nullable=False, server_default="unknown"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    for name, cols in [
            ("ix_email_events_business_id", ["business_id"]),
            ("ix_email_events_campaign_id", ["campaign_id"]),
            ("ix_email_events_email_send_id", ["email_send_id"]),
            ("ix_email_events_contact_business_id", ["contact_business_id"]),
            ("ix_email_events_event_type", ["event_type"]),
            ("ix_email_events_device", ["device"]),
            ("ix_email_events_client", ["client"]),
            ("ix_email_events_created_at", ["created_at"]),
            ("ix_email_events_campaign_type_created",
             ["campaign_id", "event_type", "created_at"])]:
        op.create_index(name, "email_events", cols)


def downgrade():
    op.drop_table("email_events")
    op.drop_table("campaign_recipients")
    op.drop_index("ix_email_sends_scheduled_for", table_name="email_sends")
    for name in ("bounced_at", "delivered_at", "scheduled_for"):
        op.drop_column("email_sends", name)
    op.drop_index("ix_email_suppressions_campaign_id",
                  table_name="email_suppressions")
    op.drop_column("email_suppressions", "campaign_id")
    for name, _type, _default in reversed(CAMPAIGN_COLUMNS):
        op.drop_column("email_campaigns", name)
