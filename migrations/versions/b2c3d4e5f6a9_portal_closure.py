"""portal closure: the owner console can close the portal with a message

Production impact:
  * one new, empty table portal_closure. No existing table or row changes; the portal stays open (no row = open).
Downgrade drops the table (an open portal).

Revision ID: b2c3d4e5f6a9
Revises: a1b2c3d4e5f8
Create Date: 2026-12-15 15:00:00

"""
import sqlalchemy as sa
from alembic import op

revision = "b2c3d4e5f6a9"
down_revision = "a1b2c3d4e5f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "portal_closure",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("closed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("admins_may_enter", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("portal_closure")
