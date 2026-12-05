"""hostel / mess / transport challans: one bill a month per student

Production impact: creates two new, empty tables (charge_challans, charge_challan_items). Nothing existing is changed or
read differently. Challans are made only for months charged after this is deployed (when a hostel or transport month is
approved); charges already on students' dues stay as they are, payable at the counter as before. Instant. Downgrade drops
the two tables (the charges themselves, which are fines, are untouched).

Revision ID: c9e1a3b5d7f9
Revises: b8d0f2a4c6e8
Create Date: 2026-12-04 13:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'c9e1a3b5d7f9'
down_revision = 'b8d0f2a4c6e8'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'charge_challans',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('student_id', sa.Uuid(), sa.ForeignKey('students.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('month', sa.Date(), nullable=False),
        sa.Column('consumer_number', sa.String(30), nullable=False),
        sa.Column('amount', sa.Numeric(12, 2), nullable=False),
        sa.Column('due_date', sa.Date(), nullable=False),
        sa.Column('status', sa.String(10), nullable=False),
        sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('payment_reference', sa.String(80), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('consumer_number', name='uq_charge_challans_consumer_number'),
    )
    op.create_index('ix_charge_challans_student_month', 'charge_challans', ['student_id', 'month'])
    op.create_table(
        'charge_challan_items',
        sa.Column('challan_id', sa.Uuid(), sa.ForeignKey('charge_challans.id', ondelete='CASCADE'), nullable=False),
        sa.Column('fine_id', sa.Uuid(), sa.ForeignKey('fines.id', ondelete='CASCADE'), nullable=False),
        sa.PrimaryKeyConstraint('challan_id', 'fine_id'),
        sa.UniqueConstraint('fine_id'),
    )


def downgrade() -> None:
    op.drop_table('charge_challan_items')
    op.drop_index('ix_charge_challans_student_month', table_name='charge_challans')
    op.drop_table('charge_challans')
