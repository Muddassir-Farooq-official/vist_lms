"""pay clearance: hold a salary until the month's duties are done

Production impact: additive only, and nothing happens until an administrator turns pay clearance on in Settings (off by default).
  * payslips.clearance_hold BOOLEAN NOT NULL DEFAULT false: every existing payslip gets false; holds the accounts office put on by
    hand are unchanged. Constant default -> no table rewrite in PostgreSQL 11+.
  * new empty table pay_clearance_excuses (+ one index).
Downgrade drops both.

Revision ID: c9d1e3f5a7b9
Revises: b8c0d2e4f6a8
Create Date: 2026-11-29 10:30:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'c9d1e3f5a7b9'
down_revision = 'b8c0d2e4f6a8'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('payslips', sa.Column('clearance_hold', sa.Boolean(), nullable=False, server_default='false'))
    op.create_table(
        'pay_clearance_excuses',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('employee_id', sa.Uuid(), sa.ForeignKey('employees.id', ondelete='CASCADE', name='fk_pay_clearance_excuses_employee_id_employees'), nullable=False),
        sa.Column('month', sa.Date(), nullable=False),
        sa.Column('reason', sa.String(length=300), nullable=False),
        sa.Column('excused_by', sa.Uuid(), sa.ForeignKey('users.id', ondelete='SET NULL', name='fk_pay_clearance_excuses_excused_by_users'), nullable=True),
        sa.Column('withdrawn_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('withdrawn_by', sa.Uuid(), sa.ForeignKey('users.id', ondelete='SET NULL', name='fk_pay_clearance_excuses_withdrawn_by_users'), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_pay_clearance_excuses'),
    )
    op.create_index('ix_pay_clearance_excuses_month', 'pay_clearance_excuses', ['month', 'employee_id'])


def downgrade() -> None:
    op.drop_index('ix_pay_clearance_excuses_month', table_name='pay_clearance_excuses')
    op.drop_table('pay_clearance_excuses')
    op.drop_column('payslips', 'clearance_hold')
