"""speed: indexes on links the app searches often

Production impact: adds 27 indexes, no data changes. Each is built CONCURRENTLY (outside a transaction), so reads AND
writes on the table carry on while it is built; on tables this size each takes well under a second. IF NOT EXISTS makes
it safe to run again. If a build is interrupted, Postgres can leave an INVALID index behind: running the upgrade again
does not repair it (IF NOT EXISTS sees the name), so drop that index by name and run it again. Downgrade drops them
(CONCURRENTLY too). Nothing else changes.

Revision ID: a3c5e7f9b1d2
Revises: f2b4c6d8e0a1
Create Date: 2026-12-09 00:10:00

"""
from alembic import op


revision = 'a3c5e7f9b1d2'
down_revision = 'f2b4c6d8e0a1'
branch_labels = None
depends_on = None

# (table, column): foreign keys the app filters or joins by on everyday pages, which had no index starting with them.
INDEXES = (
    ("course_offerings", "assigned_teacher_id"),       # a teacher's courses (every teacher page)
    ("timetable_slots", "course_offering_id"),          # a course's timetable
    ("timetable_slots", "period_id"),
    ("timetable_draft_slots", "course_offering_id"),
    ("fee_assignments", "enrollment_id"),               # a course's fee (withdrawal, removal)
    ("fee_structures", "course_id"),
    ("fee_structures", "fee_type_id"),
    ("fee_ledger_entries", "scholarship_id"),
    ("payment_challans", "paid_entry_id"),
    ("student_marks", "offering_assessment_id"),        # marks by assessment (result sheets)
    ("offering_assessments", "assessment_type_id"),
    ("obe_item_marks", "enrollment_id"),
    ("self_assessment_marks", "enrollment_id"),
    ("supplementary_attempts", "offering_assessment_id"),
    ("attendance_shortfalls", "course_offering_id"),
    ("feedback_submissions", "course_offering_id"),
    ("exam_papers", "course_offering_id"),
    ("course_programs", "program_id"),                  # a program's curriculum
    ("academic_terms", "program_id"),
    ("parent_student_links", "student_id"),             # a student's parent logins
    ("user_roles", "role_id"),                          # who holds a role / right (approval notices, access control)
    ("role_permissions", "permission_id"),
    ("announcement_reads", "user_id"),
    ("email_outbox", "user_id"),
    ("login_attempts", "user_id"),
    ("top_banner_seen", "user_id"),
    ("stock_movements", "issue_id"),                    # returns of an issue
)


def _name(table: str, column: str) -> str:
    return f"ix_{table}_{column}"[:63]


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for table, column in INDEXES:
            op.execute(f'CREATE INDEX CONCURRENTLY IF NOT EXISTS {_name(table, column)} ON {table} ("{column}")')


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for table, column in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_name(table, column)}")
