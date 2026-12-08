"""expense budgets (budget vs actual)

Production impact: creates one new, empty table (expense_budgets). Nothing existing is changed or read differently;
until a budget is set for a category, recording expenses works exactly as before. Instant. Downgrade drops the table
(budgets set are lost; expenses are untouched).

Revision ID: e1a3b5c7d9f2
Revises: d0f2a4c6e8b1
Create Date: 2026-12-05 14:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'e1a3b5c7d9f2'
down_revision = 'd0f2a4c6e8b1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'expense_budgets',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('category_id', sa.Uuid(), sa.ForeignKey('account_categories.id', ondelete='CASCADE'), nullable=False),
        sa.Column('fy_start', sa.Date(), nullable=False),
        sa.Column('amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('note', sa.String(300), nullable=True),
        sa.Column('set_by', sa.Uuid(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('category_id', 'fy_start', name='uq_expense_budgets_category_year'),
    )


def downgrade() -> None:
    op.drop_table('expense_budgets')
