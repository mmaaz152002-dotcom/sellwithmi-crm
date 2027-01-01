"""phase11 ai openrouter"""
from alembic import op
import sqlalchemy as sa

revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('conversations', sa.Column('ai_extracted', sa.Text(), nullable=True))
    op.add_column('conversations', sa.Column('ai_classified_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table('ai_business_settings',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('business_id', sa.String(length=36), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.Column('monthly_budget_microusd', sa.Integer(), nullable=False),
        sa.Column('auto_classify', sa.Boolean(), nullable=False),
        sa.Column('suggested_replies', sa.Boolean(), nullable=False),
        sa.Column('model_overrides', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('business_id'))
    op.create_index('ix_ai_business_settings_business_id', 'ai_business_settings', ['business_id'])
    op.create_table('ai_usage_logs',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('business_id', sa.String(length=36), nullable=False),
        sa.Column('user_id', sa.String(length=36), nullable=True),
        sa.Column('task', sa.String(length=40), nullable=False),
        sa.Column('model', sa.String(length=160), nullable=False),
        sa.Column('prompt_tokens', sa.Integer(), nullable=False),
        sa.Column('completion_tokens', sa.Integer(), nullable=False),
        sa.Column('total_tokens', sa.Integer(), nullable=False),
        sa.Column('cost_microusd', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('latency_ms', sa.Integer(), nullable=False),
        sa.Column('error', sa.String(length=300), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'))
    for col in ('business_id', 'user_id', 'task', 'status', 'created_at'):
        op.create_index(f'ix_ai_usage_logs_{col}', 'ai_usage_logs', [col])
    op.create_table('ai_cache',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('business_id', sa.String(length=36), nullable=False),
        sa.Column('cache_key', sa.String(length=200), nullable=False),
        sa.Column('kind', sa.String(length=40), nullable=False),
        sa.Column('payload', sa.Text(), nullable=False),
        sa.Column('created_by_user_id', sa.String(length=36), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('business_id', 'cache_key', name='uq_ai_cache_business_key'))
    for col in ('business_id', 'cache_key', 'kind'):
        op.create_index(f'ix_ai_cache_{col}', 'ai_cache', [col])


def downgrade():
    op.drop_table('ai_cache')
    op.drop_table('ai_usage_logs')
    op.drop_table('ai_business_settings')
    op.drop_column('conversations', 'ai_classified_at')
    op.drop_column('conversations', 'ai_extracted')
