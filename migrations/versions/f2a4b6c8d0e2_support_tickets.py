"""support tickets: an institute's administrators report a problem to their portal provider

Production impact: one new, empty table. Nothing changes until an administrator reports a problem. Downgrade drops it.

Revision ID: f2a4b6c8d0e2
Revises: e1f3a5b7c9d1
Create Date: 2026-11-29 23:00:00

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = 'f2a4b6c8d0e2'
down_revision = 'e1f3a5b7c9d1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'support_tickets',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('number', sa.Integer(), nullable=False),
        sa.Column('subject', sa.String(length=160), nullable=False),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('page', sa.String(length=300), nullable=True),
        sa.Column('browser', sa.String(length=300), nullable=True),
        sa.Column('screenshot', sa.Text(), nullable=True),
        sa.Column('messages', sa.JSON(), nullable=False),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], name='fk_support_tickets_created_by_users', ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id', name='pk_support_tickets'),
        sa.UniqueConstraint('number', name='uq_support_tickets_number'),
    )


def downgrade() -> None:
    op.drop_table('support_tickets')
