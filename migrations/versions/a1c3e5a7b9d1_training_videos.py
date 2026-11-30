"""training videos: the portal provider's videos (unlisted YouTube links) and who sees each one

Production impact: one new, empty table. Nothing changes until the provider adds videos. Downgrade drops it.

Revision ID: a1c3e5a7b9d1
Revises: f2a4b6c8d0e2
Create Date: 2026-11-30 08:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'a1c3e5a7b9d1'
down_revision = 'f2a4b6c8d0e2'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'training_videos',
        sa.Column('id', sa.Integer(), autoincrement=False, nullable=False),
        sa.Column('title', sa.String(length=160), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('youtube_id', sa.String(length=11), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('roles', sa.JSON(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id', name='pk_training_videos'),
    )


def downgrade() -> None:
    op.drop_table('training_videos')
