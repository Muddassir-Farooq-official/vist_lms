"""admission bot: notes on call-back requests (what was said on the phone, when to call again)

Production impact:
  * one new column admission_bot_callbacks.notes, TEXT NOT NULL DEFAULT ''. On PostgreSQL 11+ adding a column with a
    constant default is instant (no table rewrite, no long lock); existing call-backs get an empty note.
Downgrade drops the column (and any notes written).

Revision ID: c3d4e5f6a7b0
Revises: b2c3d4e5f6a9
Create Date: 2026-12-15 20:45:00

"""
import sqlalchemy as sa
from alembic import op

revision = "c3d4e5f6a7b0"
down_revision = "b2c3d4e5f6a9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("admission_bot_callbacks", sa.Column("notes", sa.Text(), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("admission_bot_callbacks", "notes")
