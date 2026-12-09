"""activity records: remember which reminders were sent

Production impact: adds 3 empty (NULL) date columns to the activities table. No data is changed; the ALTER is
instant on Postgres (nullable, no default) and the table is new and small. Downgrade drops the 3 columns (so a
reminder already sent might be sent once more after a later upgrade).

Revision ID: c5e7a9b1d3f4
Revises: b4d6f8a0c2e3
Create Date: 2026-12-09 23:40:00

"""
import sqlalchemy as sa
from alembic import op

revision = 'c5e7a9b1d3f4'
down_revision = 'b4d6f8a0c2e3'
branch_labels = None
depends_on = None

COLUMNS = ("reminded_on", "escalated_on", "approval_reminded_on")


def upgrade() -> None:
    for c in COLUMNS:
        op.add_column("activities", sa.Column(c, sa.Date(), nullable=True))


def downgrade() -> None:
    for c in COLUMNS:
        op.drop_column("activities", c)
