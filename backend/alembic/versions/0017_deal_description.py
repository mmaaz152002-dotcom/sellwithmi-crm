"""Deal description: deals.description Text nullable.

Inbox add-to-pipeline (and the normal deal form) can store a free-text
description / AI summary on the deal; existing rows stay NULL.
"""
from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("deals", sa.Column("description", sa.Text(), nullable=True))


def downgrade():
    # SQLite needs batch mode to drop a column on older versions.
    with op.batch_alter_table("deals") as batch:
        batch.drop_column("description")
