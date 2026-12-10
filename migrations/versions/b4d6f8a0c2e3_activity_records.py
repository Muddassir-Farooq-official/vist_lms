"""activity records: activities with photos, files, links, guests, coordinators and participants; types and evidence kinds

Production impact: creates 9 NEW tables and fills two of them with defaults (12 evidence kinds, 13 activity types).
No existing table or row is changed; nothing is locked except the new tables. Downgrade drops the 9 tables (and any
activities recorded in them, with their photo/file records: the files themselves stay on disk under activities/).

Revision ID: b4d6f8a0c2e3
Revises: a3c5e7f9b1d2
Create Date: 2026-12-09 23:30:00

"""
import uuid

import sqlalchemy as sa
from alembic import op

revision = 'b4d6f8a0c2e3'
down_revision = 'a3c5e7f9b1d2'
branch_labels = None
depends_on = None


def _ts():
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())]


def upgrade() -> None:
    from app.activities.evidence import BUILT_IN, DEFAULT_TYPES

    kinds = op.create_table(
        "activity_evidence_kinds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("code", sa.String(40), nullable=False, unique=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("built_in", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="100"),
    )
    types = op.create_table(
        "activity_types",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(60), nullable=False, unique=True),
        sa.Column("checklist", sa.JSON(), nullable=False),
        sa.Column("min_photos", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("needs_approval", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("on_portal", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="100"),
        *_ts(),
    )
    op.create_table(
        "activities",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("number", sa.String(20), nullable=False, unique=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("type_id", sa.Uuid(), sa.ForeignKey("activity_types.id", ondelete="RESTRICT"), nullable=False, index=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=True),
        sa.Column("end_time", sa.Time(), nullable=True),
        sa.Column("off_campus", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("venue", sa.String(200), nullable=True),
        sa.Column("department", sa.String(100), nullable=True),
        sa.Column("committee_id", sa.Uuid(), sa.ForeignKey("committees.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("audience", sa.JSON(), nullable=False),
        sa.Column("students_count", sa.Integer(), nullable=True),
        sa.Column("staff_count", sa.Integer(), nullable=True),
        sa.Column("guests_count", sa.Integer(), nullable=True),
        sa.Column("about", sa.Text(), nullable=True),
        sa.Column("report", sa.Text(), nullable=True),
        sa.Column("budget", sa.Numeric(12, 2), nullable=True),
        sa.Column("spent", sa.Numeric(12, 2), nullable=True),
        sa.Column("expense_ref", sa.String(60), nullable=True),
        sa.Column("record_students", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("show_on_portal", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("calendar_event_id", sa.Uuid(), sa.ForeignKey("calendar_events.id", ondelete="SET NULL"), nullable=True),
        sa.Column("transport", sa.String(150), nullable=True),
        sa.Column("timings", sa.String(100), nullable=True),
        sa.Column("emergency_contact", sa.String(150), nullable=True),
        sa.Column("parents_consent", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("proposed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(500), nullable=True),
        sa.Column("held_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("verified_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_reason", sa.String(300), nullable=True),
        *_ts(),
    )
    op.create_index("ix_activities_start_date", "activities", ["start_date"])
    op.create_index("ix_activities_status", "activities", ["status"])
    op.create_table(
        "activity_coordinators",
        sa.Column("activity_id", sa.Uuid(), sa.ForeignKey("activities.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("employee_id", sa.Uuid(), sa.ForeignKey("employees.id", ondelete="CASCADE"), primary_key=True, index=True),
    )
    op.create_table(
        "activity_guests",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("activity_id", sa.Uuid(), sa.ForeignKey("activities.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("designation", sa.String(120), nullable=True),
        sa.Column("organisation", sa.String(150), nullable=True),
        sa.Column("phone", sa.String(30), nullable=True),
    )
    op.create_table(
        "activity_photos",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("activity_id", sa.Uuid(), sa.ForeignKey("activities.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("storage_key", sa.String(300), nullable=False),
        sa.Column("content_type", sa.String(60), nullable=False),
        sa.Column("caption", sa.String(200), nullable=True),
        sa.Column("is_cover", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("uploaded_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "activity_files",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("activity_id", sa.Uuid(), sa.ForeignKey("activities.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("storage_key", sa.String(300), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(120), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("uploaded_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "activity_links",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("activity_id", sa.Uuid(), sa.ForeignKey("activities.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("url", sa.String(500), nullable=False),
        sa.Column("label", sa.String(150), nullable=True),
        sa.Column("added_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "activity_participants",
        sa.Column("activity_id", sa.Uuid(), sa.ForeignKey("activities.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("student_id", sa.Uuid(), sa.ForeignKey("students.id", ondelete="CASCADE"), primary_key=True, index=True),
        sa.Column("role", sa.String(12), nullable=False),
    )
    op.bulk_insert(kinds, [{"id": uuid.uuid4(), "code": c, "label": lb, "built_in": True, "sort": i * 10} for i, (c, lb) in enumerate(BUILT_IN)])
    op.bulk_insert(types, [{"id": uuid.uuid4(), "name": n, "checklist": list(cl), "min_photos": mp, "needs_approval": na, "on_portal": op_,
                            "active": True, "sort": i * 10} for i, (n, cl, mp, na, op_) in enumerate(DEFAULT_TYPES)])


def downgrade() -> None:
    for t in ("activity_participants", "activity_links", "activity_files", "activity_photos", "activity_guests", "activity_coordinators"):
        op.drop_table(t)
    op.drop_index("ix_activities_status", table_name="activities")
    op.drop_index("ix_activities_start_date", table_name="activities")
    op.drop_table("activities")
    op.drop_table("activity_types")
    op.drop_table("activity_evidence_kinds")
