"""console billing: the owner's invoices to this institute, as sent by the owner console

Production impact: one new, empty table. Nothing reads it until the owner console sends invoices; until then the portal
looks and works exactly as today. Downgrade drops it.

Revision ID: e1f3a5b7c9d1
Revises: d0e2f4a6b8c0
Create Date: 2026-11-29 13:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'e1f3a5b7c9d1'
down_revision = 'd0e2f4a6b8c0'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'console_billing',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('data', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_console_billing'),
    )


def downgrade() -> None:
    op.drop_table('console_billing')
