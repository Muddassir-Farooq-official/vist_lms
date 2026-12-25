"""Every student has a section: A unless set (2.4.16).

Production impact: fills in students.section_label where it is empty, then makes it required with "A" as the default.
  * a student with no section whose current classes (ENROLLED) are all in one section gets that section's label
    (so someone already attending section B is not suddenly section A);
  * every other student with no section gets "A".
Students who already have a section are not touched. From then on the section rule applies to everyone: a first
attempt at a course is in the student's own section (the office can still enrol elsewhere; a retake may join any
section). One UPDATE pass over students; quick, no long lock. Downgrade makes the column optional again; the filled-in
sections stay (nothing records which were empty before).

Revision ID: b3c7d1e9f2a4
Revises: f6a7b8c9d0e3
"""
import sqlalchemy as sa
from alembic import op

revision = "b3c7d1e9f2a4"
down_revision = "f6a7b8c9d0e3"
branch_labels = None
depends_on = None

EMPTY = "(s.section_label IS NULL OR btrim(s.section_label) = '')"


def upgrade() -> None:
    op.execute(f"""
        UPDATE students s SET section_label = one.label
        FROM (SELECT e.student_id, min(btrim(o.section_label)) AS label
              FROM enrollments e JOIN course_offerings o ON o.id = e.course_offering_id
              WHERE e.status = 'ENROLLED' AND btrim(coalesce(o.section_label, '')) <> ''
              GROUP BY e.student_id
              HAVING count(DISTINCT lower(btrim(o.section_label))) = 1) one
        WHERE s.id = one.student_id AND {EMPTY}
    """)
    op.execute(f"UPDATE students s SET section_label = 'A' WHERE {EMPTY}")
    op.alter_column("students", "section_label", existing_type=sa.String(30), nullable=False, server_default="A")


def downgrade() -> None:
    op.alter_column("students", "section_label", existing_type=sa.String(30), nullable=True, server_default=None)
