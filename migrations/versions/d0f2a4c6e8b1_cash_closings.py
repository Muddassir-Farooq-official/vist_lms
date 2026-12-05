"""cashier day-close

Production impact: creates one new, empty table (cash_closings). Nothing existing is changed or read differently.
Instant. Downgrade drops the table (any day-closes recorded are lost; the money records are untouched).

Revision ID: d0f2a4c6e8b1
Revises: c9e1a3b5d7f9
Create Date: 2026-12-05 12:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'd0f2a4c6e8b1'
down_revision = 'c9e1a3b5d7f9'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'cash_closings',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('cashier_id', sa.Uuid(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('expected', sa.Numeric(12, 2), nullable=False),
        sa.Column('counted', sa.Numeric(12, 2), nullable=False),
        sa.Column('difference', sa.Numeric(12, 2), nullable=False),
        sa.Column('note', sa.String(500), nullable=True),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('decided_by', sa.Uuid(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('decision_note', sa.String(500), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('cashier_id', 'day', name='uq_cash_closings_cashier_day'),
    )


def downgrade() -> None:
    op.drop_table('cash_closings')
