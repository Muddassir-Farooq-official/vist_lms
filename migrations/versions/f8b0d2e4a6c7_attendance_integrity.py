"""attendance: late registers with a penalty, and suspicious changes for the principal

Production impact:
  * attendance_correction_requests: one new boolean column is_late (NOT NULL, server default false) -- instant on
    Postgres 11+, existing requests stay "not late".
  * two new, empty tables: attendance_late_penalties and attendance_flags.
No existing data changes. Downgrade drops the two tables and the column.

Revision ID: f8b0d2e4a6c7
Revises: e7a9c1d3f5b6
Create Date: 2026-12-10 18:30:00

"""
import sqlalchemy as sa
from alembic import op

revision = 'f8b0d2e4a6c7'
down_revision = 'e7a9c1d3f5b6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("attendance_correction_requests", sa.Column("is_late", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "attendance_late_penalties",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("class_session_id", sa.Uuid(), sa.ForeignKey("class_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("employee_id", sa.Uuid(), sa.ForeignKey("employees.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.Uuid(), sa.ForeignKey("attendance_correction_requests.id", ondelete="SET NULL"), nullable=True),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("days_late", sa.Integer(), nullable=False),
        sa.Column("on_date", sa.Date(), nullable=False),
        sa.Column("waived_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("waived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("waive_reason", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("class_session_id"),
    )
    op.create_index("ix_attendance_late_penalties_employee_id", "attendance_late_penalties", ["employee_id"])
    op.create_table(
        "attendance_flags",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("class_session_id", sa.Uuid(), sa.ForeignKey("class_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("student_id", sa.Uuid(), sa.ForeignKey("students.id", ondelete="CASCADE"), nullable=False),
        sa.Column("teacher_user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("applied_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kinds", sa.JSON(), nullable=False),
        sa.Column("from_status", sa.String(length=10), nullable=False),
        sa.Column("to_status", sa.String(length=10), nullable=False),
        sa.Column("detail", sa.String(length=300), nullable=True),
        sa.Column("checked_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_note", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    for c in ("class_session_id", "student_id", "teacher_user_id"):
        op.create_index(f"ix_attendance_flags_{c}", "attendance_flags", [c])
    op.create_index("ix_attendance_flags_open", "attendance_flags", ["checked_at", "created_at"])


def downgrade() -> None:
    op.drop_table("attendance_flags")
    op.drop_table("attendance_late_penalties")
    op.drop_column("attendance_correction_requests", "is_late")
