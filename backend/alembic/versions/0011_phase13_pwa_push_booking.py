"""phase13 push subscriptions, notification prefs, booking pages/bookings"""
from alembic import op
import sqlalchemy as sa

revision = '0011'
down_revision = '0010'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('notifications') as b:
        b.add_column(sa.Column('link_url', sa.String(length=500), nullable=True))
        b.add_column(sa.Column('dedupe_key', sa.String(length=240), nullable=True))
    op.create_index('ix_notifications_dedupe_key', 'notifications', ['dedupe_key'], unique=True)
    op.create_table('push_subscriptions',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('user_id', sa.String(36), nullable=False),
        sa.Column('endpoint', sa.Text(), nullable=False),
        sa.Column('p256dh', sa.Text(), nullable=False),
        sa.Column('auth_key', sa.Text(), nullable=False),
        sa.Column('user_agent', sa.String(400), nullable=True),
        sa.Column('failure_count', sa.Integer(), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'), sa.UniqueConstraint('endpoint'))
    op.create_index('ix_push_subscriptions_user_id', 'push_subscriptions', ['user_id'])
    op.create_table('notification_preferences',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('user_id', sa.String(36), nullable=False),
        sa.Column('push_enabled', sa.Boolean(), nullable=False),
        sa.Column('replies', sa.Boolean(), nullable=False),
        sa.Column('tasks_due', sa.Boolean(), nullable=False),
        sa.Column('payment_failed', sa.Boolean(), nullable=False),
        sa.Column('trial_ending', sa.Boolean(), nullable=False),
        sa.Column('mentions', sa.Boolean(), nullable=False),
        sa.Column('email_digest', sa.String(20), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'), sa.UniqueConstraint('user_id'))
    op.create_table('booking_pages',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('business_id', sa.String(36), nullable=False),
        sa.Column('owner_user_id', sa.String(36), nullable=False),
        sa.Column('slug', sa.String(120), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('duration_minutes', sa.Integer(), nullable=False),
        sa.Column('buffer_minutes', sa.Integer(), nullable=False),
        sa.Column('timezone', sa.String(64), nullable=False),
        sa.Column('availability', sa.Text(), nullable=False),
        sa.Column('pipeline_id', sa.String(36), nullable=True),
        sa.Column('stage_id', sa.String(36), nullable=True),
        sa.Column('create_deal', sa.Boolean(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'), sa.UniqueConstraint('slug'))
    op.create_index('ix_booking_pages_business_id', 'booking_pages', ['business_id'])
    op.create_table('bookings',
        sa.Column('id', sa.String(36), nullable=False),
        sa.Column('business_id', sa.String(36), nullable=False),
        sa.Column('booking_page_id', sa.String(36), nullable=False),
        sa.Column('owner_user_id', sa.String(36), nullable=False),
        sa.Column('contact_business_id', sa.String(36), nullable=True),
        sa.Column('deal_id', sa.String(36), nullable=True),
        sa.Column('task_id', sa.String(36), nullable=True),
        sa.Column('invitee_name', sa.String(200), nullable=False),
        sa.Column('invitee_email', sa.String(320), nullable=False),
        sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('timezone', sa.String(64), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('manage_token_hash', sa.String(64), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['business_id'], ['businesses.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['booking_page_id'], ['booking_pages.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['contact_business_id'], ['contact_businesses.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['deal_id'], ['deals.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['task_id'], ['tasks.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'), sa.UniqueConstraint('manage_token_hash'))
    for col in ('business_id', 'booking_page_id', 'owner_user_id', 'starts_at', 'status'):
        op.create_index(f'ix_bookings_{col}', 'bookings', [col])


def downgrade():
    op.drop_table('bookings')
    op.drop_table('booking_pages')
    op.drop_table('notification_preferences')
    op.drop_table('push_subscriptions')
    op.drop_index('ix_notifications_dedupe_key', table_name='notifications')
    with op.batch_alter_table('notifications') as b:
        b.drop_column('dedupe_key')
        b.drop_column('link_url')
