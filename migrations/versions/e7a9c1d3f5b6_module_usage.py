"""module usage by day, for the owner console's Usage page

Production impact: creates one new, empty table (module_usage: a row per module per day, about 16 rows a day, kept
400 days). No existing table or data changes. Downgrade drops it.

Revision ID: e7a9c1d3f5b6
Revises: d6f8b0c2e4a5
Create Date: 2026-12-10 13:50:00

"""
import sqlalchemy as sa
from alembic import op

revision = 'e7a9c1d3f5b6'
down_revision = 'd6f8b0c2e4a5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "module_usage",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("module", sa.String(length=40), nullable=False),
        sa.Column("reads", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("writes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("blocked", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("day", "module"),
    )


def downgrade() -> None:
    op.drop_table("module_usage")
