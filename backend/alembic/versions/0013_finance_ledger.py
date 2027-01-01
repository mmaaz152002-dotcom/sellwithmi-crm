"""Finance ledger: payment category/account/counterparty/recurring,
expense title/status/due_date/paid_at/account/method, managed
finance_categories table. Backfills existing rows; categories themselves
are lazy-seeded per business by the app (defaults, not sample data)."""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("payments", sa.Column("category", sa.String(120), nullable=True))
    op.add_column("payments", sa.Column("account", sa.String(200), nullable=True))
    op.add_column("payments", sa.Column("counterparty", sa.String(200), nullable=True))
    op.add_column("payments", sa.Column(
        "recurring_interval", sa.String(20), server_default="none", nullable=False))
    op.create_index("ix_payments_category", "payments", ["category"])
    op.create_index("ix_payments_account", "payments", ["account"])

    op.add_column("expenses", sa.Column("title", sa.String(500), nullable=True))
    op.add_column("expenses", sa.Column("account", sa.String(200), nullable=True))
    op.add_column("expenses", sa.Column(
        "status", sa.String(20), server_default="paid", nullable=False))
    op.add_column("expenses", sa.Column("due_date", sa.DateTime(timezone=True), nullable=True))
    op.add_column("expenses", sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("expenses", sa.Column("method", sa.String(30), nullable=True))
    op.create_index("ix_expenses_account", "expenses", ["account"])
    op.create_index("ix_expenses_status", "expenses", ["status"])

    op.create_table(
        "finance_categories",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("business_id", sa.String(36),
                  sa.ForeignKey("businesses.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("name_normalized", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("color", sa.String(7), nullable=True),
        sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("source", sa.String(60), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("business_id", "kind", "name_normalized",
                            name="uq_finance_category_business_kind_name"),
    )
    op.create_index("ix_finance_categories_business_id", "finance_categories", ["business_id"])
    op.create_index("ix_finance_categories_name_normalized", "finance_categories", ["name_normalized"])
    op.create_index("ix_finance_categories_kind", "finance_categories", ["kind"])
    op.create_index("ix_finance_categories_source", "finance_categories", ["source"])

    # Backfill: subscription payments -> Subscriptions, invoice -> Services.
    op.execute(
        "UPDATE payments SET category = CASE "
        "WHEN subscription_id IS NOT NULL THEN 'Subscriptions' "
        "WHEN invoice_id IS NOT NULL THEN 'Services' "
        "ELSE 'Other income' END WHERE category IS NULL")
    op.execute(
        "UPDATE expenses SET title = COALESCE(vendor, category) WHERE title IS NULL")
    op.execute("UPDATE expenses SET status = 'paid' WHERE status IS NULL")
    op.execute("UPDATE expenses SET paid_at = expense_date WHERE paid_at IS NULL")


def downgrade():
    op.drop_table("finance_categories")
    op.drop_index("ix_expenses_status", table_name="expenses")
    op.drop_index("ix_expenses_account", table_name="expenses")
    for column in ("method", "paid_at", "due_date", "status", "account", "title"):
        op.drop_column("expenses", column)
    op.drop_index("ix_payments_account", table_name="payments")
    op.drop_index("ix_payments_category", table_name="payments")
    for column in ("recurring_interval", "counterparty", "account", "category"):
        op.drop_column("payments", column)
