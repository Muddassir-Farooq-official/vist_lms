"""part-day leave: half day (morning / afternoon) and short leave

Production impact: adds three nullable columns to leave_requests (part, short_from, short_to) and three nullable
columns to staff_attendance (half_off, short_from, short_to). Adding nullable columns with no default is instant in
Postgres (no table rewrite, a very brief lock). Every existing row reads as before (full-day leave, a normal day), so
nothing about attendance or pay changes until someone applies for a half day or short leave. Downgrade drops the six
columns (any half-day / short leave recorded is then lost).

Revision ID: b8d0f2a4c6e8
Revises: a7c9e1a3b5d7
Create Date: 2026-12-04 12:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'b8d0f2a4c6e8'
down_revision = 'a7c9e1a3b5d7'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('leave_requests', sa.Column('part', sa.String(5), nullable=True))
    op.add_column('leave_requests', sa.Column('short_from', sa.Time(), nullable=True))
    op.add_column('leave_requests', sa.Column('short_to', sa.Time(), nullable=True))
    op.add_column('staff_attendance', sa.Column('half_off', sa.String(2), nullable=True))
    op.add_column('staff_attendance', sa.Column('short_from', sa.Time(), nullable=True))
    op.add_column('staff_attendance', sa.Column('short_to', sa.Time(), nullable=True))


def downgrade() -> None:
    for t, c in (('staff_attendance', 'short_to'), ('staff_attendance', 'short_from'), ('staff_attendance', 'half_off'),
                 ('leave_requests', 'short_to'), ('leave_requests', 'short_from'), ('leave_requests', 'part')):
        op.drop_column(t, c)
