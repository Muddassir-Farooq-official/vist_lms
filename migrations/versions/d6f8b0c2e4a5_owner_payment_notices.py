"""top bars: a pop-up once per sign-in (the owner console's payment notices)

Production impact: adds one boolean column (NOT NULL, server default false) to top_banners and one nullable timestamp
column to top_banner_seen. Both tables are small; on Postgres 11+ adding a column with a constant default is instant
(no table rewrite). No data changes. Downgrade drops the two columns.

Revision ID: d6f8b0c2e4a5
Revises: c5e7a9b1d3f4
Create Date: 2026-12-10 12:40:00

"""
import sqlalchemy as sa
from alembic import op

revision = 'd6f8b0c2e4a5'
down_revision = 'c5e7a9b1d3f4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("top_banners", sa.Column("popup", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("top_banner_seen", sa.Column("popup_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("top_banner_seen", "popup_at")
    op.drop_column("top_banners", "popup")
