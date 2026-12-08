"""program intake limit (seats per admission intake)

Production impact: adds one nullable column (programs.intake_limit), empty for every program. Nothing changes until an
administrator sets a limit on a program. Instant (no table rewrite). Downgrade drops the column (limits set are lost;
students are untouched).

Revision ID: f2b4c6d8e0a1
Revises: e1a3b5c7d9f2
Create Date: 2026-12-08 21:40:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'f2b4c6d8e0a1'
down_revision = 'e1a3b5c7d9f2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('programs', sa.Column('intake_limit', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('programs', 'intake_limit')
