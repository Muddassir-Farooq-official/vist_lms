"""staff timings: different times on some days (e.g. a short Friday)

Production impact: one nullable column on staff_timings (day_times) -- no default to fill, instant on PostgreSQL. Every
existing timing keeps working exactly as before until a day of its own is set. Downgrade drops the column (any day
times set are lost; days already marked keep the times they were marked with).

Revision ID: d4f6a8c0e2b4
Revises: c3e5a7b9d1f2
Create Date: 2026-12-02 23:00:00

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = 'd4f6a8c0e2b4'
down_revision = 'c3e5a7b9d1f2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('staff_timings', sa.Column('day_times', postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column('staff_timings', 'day_times')
