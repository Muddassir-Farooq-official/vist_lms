"""Programs: who awards the degree (printed on the Completion and Provisional certificates).

Production impact: adds one empty, nullable column to programs. No data changes, no locks beyond a brief ALTER.

Revision ID: c4d8e2f6a1b3
Revises: b3c7d1e9f2a4
"""
import sqlalchemy as sa
from alembic import op

revision = "c4d8e2f6a1b3"
down_revision = "b3c7d1e9f2a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("programs", sa.Column("degree_awarded_by", sa.String(length=150), nullable=True))


def downgrade() -> None:
    op.drop_column("programs", "degree_awarded_by")
