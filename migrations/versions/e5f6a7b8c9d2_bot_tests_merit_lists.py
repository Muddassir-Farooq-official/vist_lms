"""admission bot: entry tests, interviews, merit lists with offers, and reminder emails

Production impact:
  * Two new, empty tables: admission_bot_merit_lists, admission_bot_offers.
  * New columns on admission_bot_applications, each nullable or with a constant default, so PostgreSQL 11+ adds them
    instantly (no table rewrite): matric_pct, inter_pct, quota, roll_no, test_slot, test_score, test_absent,
    interview_slot, interview_result, reminders JSON '{}'. One small index on roll_no.
  * Existing applications are unchanged (no test, no quota, no reminders sent).
Downgrade drops the two tables and the new columns.

Revision ID: e5f6a7b8c9d2
Revises: d4e5f6a7b8c1
Create Date: 2026-12-16 09:30:00

"""
import sqlalchemy as sa
from alembic import op

revision = "e5f6a7b8c9d2"
down_revision = "d4e5f6a7b8c1"
branch_labels = None
depends_on = None

COLS = ("reminders", "interview_result", "interview_slot", "test_absent", "test_score", "test_slot", "roll_no", "quota", "inter_pct", "matric_pct")


def _stamps() -> list:
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    for col in (sa.Column("matric_pct", sa.Float(), nullable=True), sa.Column("inter_pct", sa.Float(), nullable=True),
                sa.Column("quota", sa.String(30), nullable=False, server_default=""),
                sa.Column("roll_no", sa.String(20), nullable=False, server_default=""),
                sa.Column("test_slot", sa.String(20), nullable=False, server_default=""),
                sa.Column("test_score", sa.Float(), nullable=True),
                sa.Column("test_absent", sa.Boolean(), nullable=False, server_default=sa.false()),
                sa.Column("interview_slot", sa.String(20), nullable=False, server_default=""),
                sa.Column("interview_result", sa.String(8), nullable=False, server_default=""),
                sa.Column("reminders", sa.JSON(), nullable=False, server_default=sa.text("'{}'"))):
        op.add_column("admission_bot_applications", col)
    op.create_index("ix_admission_bot_applications_roll_no", "admission_bot_applications", ["roll_no"])
    op.create_table(
        "admission_bot_merit_lists",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("program", sa.String(200), nullable=False, index=True),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("accept_by", sa.Date(), nullable=False),
        sa.Column("seats", sa.JSON(), nullable=False),
        sa.Column("published_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        *_stamps(),
    )
    op.create_table(
        "admission_bot_offers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("list_id", sa.Uuid(), sa.ForeignKey("admission_bot_merit_lists.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("application_id", sa.Uuid(), sa.ForeignKey("admission_bot_applications.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("quota", sa.String(30), nullable=False, server_default=""),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("aggregate", sa.Float(), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="OFFERED", index=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
    )


def downgrade() -> None:
    op.drop_table("admission_bot_offers")
    op.drop_table("admission_bot_merit_lists")
    op.drop_index("ix_admission_bot_applications_roll_no", table_name="admission_bot_applications")
    for c in COLS:
        op.drop_column("admission_bot_applications", c)
