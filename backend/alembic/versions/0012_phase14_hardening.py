"""Phase 14: TOTP 2FA fields + session metadata."""
from alembic import op
import sqlalchemy as sa
revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None
def upgrade():
    op.add_column("users", sa.Column("totp_secret_encrypted", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("totp_enabled", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("users", sa.Column("totp_recovery_hashes", sa.Text(), nullable=True))
    op.add_column("refresh_tokens", sa.Column("user_agent", sa.String(300), nullable=True))
    op.add_column("refresh_tokens", sa.Column("ip_address", sa.String(64), nullable=True))
    op.add_column("refresh_tokens", sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True))
def downgrade():
    op.drop_column("refresh_tokens", "last_used_at")
    op.drop_column("refresh_tokens", "ip_address")
    op.drop_column("refresh_tokens", "user_agent")
    op.drop_column("users", "totp_recovery_hashes")
    op.drop_column("users", "totp_enabled")
    op.drop_column("users", "totp_secret_encrypted")
