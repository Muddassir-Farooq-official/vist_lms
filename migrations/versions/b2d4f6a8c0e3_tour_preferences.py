"""guided tours remembered on the account: users.tour_pref and users.tours_seen

Production impact: two new nullable columns on users (no default to fill, so instant on PostgreSQL, no table rewrite).
Nothing else changes; everyone is asked once whether they want tours. Downgrade drops the two columns.

Revision ID: b2d4f6a8c0e3
Revises: a1c3e5a7b9d1
Create Date: 2026-12-01 14:00:00

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = 'b2d4f6a8c0e3'
down_revision = 'a1c3e5a7b9d1'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('tour_pref', sa.String(length=5), nullable=True))
    op.add_column('users', sa.Column('tours_seen', postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column('users', 'tours_seen')
    op.drop_column('users', 'tour_pref')
