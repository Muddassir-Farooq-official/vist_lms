"""institute licence (owner console): plan, modules, expiry, read-only

Production impact: one new, empty table. With no row (every institute until the owner console sets one) nothing is
refused: every module stays on, there is no end date, and the portal is never read-only -- exactly as today.
Downgrade drops it.

Revision ID: d0e2f4a6b8c0
Revises: c9d1e3f5a7b9
Create Date: 2026-11-29 12:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'd0e2f4a6b8c0'
down_revision = 'c9d1e3f5a7b9'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'institute_licence',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('customer_name', sa.String(length=160), nullable=True),
        sa.Column('plan_code', sa.String(length=40), nullable=True),
        sa.Column('plan_name', sa.String(length=80), nullable=True),
        sa.Column('modules', sa.JSON(), nullable=True),
        sa.Column('expires_on', sa.Date(), nullable=True),
        sa.Column('warn_days', sa.Integer(), server_default='15', nullable=False),
        sa.Column('grace_days', sa.Integer(), server_default='14', nullable=False),
        sa.Column('read_only', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('read_only_reason', sa.String(length=300), nullable=True),
        sa.Column('contact', sa.String(length=200), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_institute_licence'),
    )


def downgrade() -> None:
    op.drop_table('institute_licence')
