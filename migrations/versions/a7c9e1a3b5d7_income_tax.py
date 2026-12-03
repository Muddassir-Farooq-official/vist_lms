"""income tax on salary (optional): slabs table, per-employee tax mode, tax-free allowances

Production impact: creates one new table (income_tax_slabs) and fills it with the FBR salaried slabs for tax year 2027
(1 July 2026 - 30 June 2027, Finance Act 2026) as a starting point; adds two nullable columns to
employee_payroll_settings (tax_mode, tax_fixed) and one boolean column with a default of false to employee_pay_items
(tax_free). Instant; no existing row changes meaning. Nothing is deducted until income tax is turned on in
Settings -> Payroll (off by default). Downgrade drops the table and the three columns.

Revision ID: a7c9e1a3b5d7
Revises: f6b8d0f2a4c6
Create Date: 2026-12-03 21:00:00

"""
import uuid

from alembic import op
import sqlalchemy as sa


revision = 'a7c9e1a3b5d7'
down_revision = 'f6b8d0f2a4c6'
branch_labels = None
depends_on = None

# FBR salaried slabs, tax year 2027 (yearly taxable income from, fixed tax, % on the amount above)
SLABS = [(0, 0, 0), (600_000, 0, 1), (1_200_000, 6_000, 11), (2_200_000, 116_000, 20), (3_200_000, 316_000, 25),
         (4_100_000, 541_000, 29), (5_600_000, 976_000, 32), (7_000_000, 1_424_000, 35)]


def upgrade() -> None:
    t = op.create_table(
        'income_tax_slabs',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('from_amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('fixed_tax', sa.Numeric(14, 2), nullable=False),
        sa.Column('rate', sa.Numeric(5, 2), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('from_amount'),
    )
    op.bulk_insert(t, [{"id": uuid.uuid4(), "from_amount": a, "fixed_tax": f, "rate": r} for a, f, r in SLABS])
    op.add_column('employee_payroll_settings', sa.Column('tax_mode', sa.String(length=10), nullable=True))
    op.add_column('employee_payroll_settings', sa.Column('tax_fixed', sa.Numeric(12, 2), nullable=True))
    op.add_column('employee_pay_items', sa.Column('tax_free', sa.Boolean(), server_default='false', nullable=False))


def downgrade() -> None:
    op.drop_column('employee_pay_items', 'tax_free')
    op.drop_column('employee_payroll_settings', 'tax_fixed')
    op.drop_column('employee_payroll_settings', 'tax_mode')
    op.drop_table('income_tax_slabs')
