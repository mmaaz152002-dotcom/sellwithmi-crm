"""Won-deal Paid: deals.payment_status/payment_method/paid_at +
payments.deal_id.

Existing deals (won included) backfill to payment_status='unpaid' via the
server default, so already-won deals show in the won-unpaid list until
someone marks them paid. No Payment rows are created by the migration:
collected revenue only moves when a user marks a deal paid.
"""
from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("deals", sa.Column(
        "payment_status", sa.String(20), server_default="unpaid", nullable=False))
    op.add_column("deals", sa.Column(
        "payment_method", sa.String(30), nullable=True))
    op.add_column("deals", sa.Column(
        "paid_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_deals_payment_status", "deals", ["payment_status"])
    # Backfill is the server default above; make it explicit for any row a
    # concurrent writer inserted without the column.
    op.execute("UPDATE deals SET payment_status = 'unpaid' "
               "WHERE payment_status IS NULL")
    with op.batch_alter_table("payments") as batch:
        batch.add_column(sa.Column(
            "deal_id", sa.String(36),
            sa.ForeignKey("deals.id", ondelete="SET NULL",
                          name="fk_payments_deal_id_deals"), nullable=True))
    op.create_index("ix_payments_deal_id", "payments", ["deal_id"])


def downgrade():
    op.drop_index("ix_payments_deal_id", table_name="payments")
    with op.batch_alter_table("payments") as batch:
        batch.drop_column("deal_id")
    op.drop_index("ix_deals_payment_status", table_name="deals")
    with op.batch_alter_table("deals") as batch:
        batch.drop_column("paid_at")
        batch.drop_column("payment_method")
        batch.drop_column("payment_status")
