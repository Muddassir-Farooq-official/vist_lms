"""staff timing periods: different times for a date range (e.g. Ramadan)

Production impact: creates one new, empty table (staff_timing_periods) with a foreign key to staff_timings (cascade on
delete) and an index on timing_id. No existing table or row changes; instant. Until a period is added, every timing
works exactly as before. Downgrade drops the table (any periods set are lost; days already marked keep their times).

Revision ID: f6b8d0f2a4c6
Revises: e5a7c9e1f3b5
Create Date: 2026-12-03 20:00:00

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = 'f6b8d0f2a4c6'
down_revision = 'e5a7c9e1f3b5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'staff_timing_periods',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('timing_id', sa.Uuid(), nullable=False),
        sa.Column('label', sa.String(length=60), nullable=False),
        sa.Column('start_date', sa.Date(), nullable=False),
        sa.Column('end_date', sa.Date(), nullable=False),
        sa.Column('in_time', sa.Time(), nullable=False),
        sa.Column('out_time', sa.Time(), nullable=False),
        sa.Column('day_times', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('everyone', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('created_by', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['timing_id'], ['staff_timings.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_staff_timing_periods_timing_id', 'staff_timing_periods', ['timing_id'])


def downgrade() -> None:
    op.drop_index('ix_staff_timing_periods_timing_id', table_name='staff_timing_periods')
    op.drop_table('staff_timing_periods')
