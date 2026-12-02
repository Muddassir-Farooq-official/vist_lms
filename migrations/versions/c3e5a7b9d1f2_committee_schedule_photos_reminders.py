"""committees: regular schedule, meeting photos, "I will come" confirmations, reminder log

Production impact: one nullable column on committees (schedule) and one on committee_meetings (planned_on) -- no
default to fill, instant on PostgreSQL; three new, empty tables. Nothing existing changes until a committee is given a
regular schedule. Downgrade drops them.

Revision ID: c3e5a7b9d1f2
Revises: b2d4f6a8c0e3
Create Date: 2026-12-02 10:00:00

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = 'c3e5a7b9d1f2'
down_revision = 'b2d4f6a8c0e3'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('committees', sa.Column('schedule', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('committee_meetings', sa.Column('planned_on', sa.Date(), nullable=True))
    op.create_table(
        'committee_meeting_photos',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('meeting_id', sa.Uuid(), nullable=False),
        sa.Column('storage_key', sa.String(length=300), nullable=False),
        sa.Column('content_type', sa.String(length=60), nullable=False),
        sa.Column('caption', sa.String(length=200), nullable=True),
        sa.Column('uploaded_by', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['meeting_id'], ['committee_meetings.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['uploaded_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_committee_meeting_photos_meeting_id'), 'committee_meeting_photos', ['meeting_id'], unique=False)
    op.create_table(
        'committee_meeting_confirmations',
        sa.Column('meeting_id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('confirmed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['meeting_id'], ['committee_meetings.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('meeting_id', 'user_id'),
    )
    op.create_table(
        'committee_meeting_reminders',
        sa.Column('meeting_id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('slot', sa.String(length=16), nullable=False),
        sa.Column('sent_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['meeting_id'], ['committee_meetings.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('meeting_id', 'user_id', 'slot'),
    )


def downgrade() -> None:
    op.drop_table('committee_meeting_reminders')
    op.drop_table('committee_meeting_confirmations')
    op.drop_index(op.f('ix_committee_meeting_photos_meeting_id'), table_name='committee_meeting_photos')
    op.drop_table('committee_meeting_photos')
    op.drop_column('committee_meetings', 'planned_on')
    op.drop_column('committees', 'schedule')
