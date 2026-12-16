"""Remove School & College: drop the school tables, the school columns of programs and the school / edition settings

The school and college product is now a separate system. This removes what the school code (app/school, removed) kept:
18 tables, four columns of `programs` (school_level, school_stage, stream, promotes_to_id), four enum types, and the
saved settings for school mode and the edition.

SAFETY: nothing is dropped while the portal has REAL school use: any row in a school table that holds classes, students
or money (sections, roll calls, homework, meetings, marks, report cards, promotions, fee plans, vouchers, transport,
class subjects, an exam's subjects) or any program set up as a school class. Then the upgrade stops with a list of what
was found and changes nothing (the deploy keeps the previous version).

A portal where school mode was only switched on to try it has just switches and setup: the school mode and edition
settings, the default skill ratings (made by themselves when school mode is on) and exams with no subjects or marks.
Those are cleared with the rest. The deploy's own check (scripts/check_migration_path.py) also stops at
this migration until its id is listed in ALLOW_DESTRUCTIVE_MIGRATIONS, after a backup.

Downgrade re-creates the tables, columns and types empty (the data is not brought back; restore a backup for that).

Revision ID: f6a7b8c9d0e3
Revises: e5f6a7b8c9d2
Create Date: 2026-12-16
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "f6a7b8c9d0e3"
down_revision = "e5f6a7b8c9d2"
branch_labels = None
depends_on = None

# children first, so foreign keys between them never get in the way
TABLES = ["school_vouchers", "school_student_transport", "school_fee_plans", "school_transport_routes",
          "school_report_publications", "school_report_notes", "school_marks", "school_exam_subjects", "school_promotions",
          "school_exams", "school_skills",
          "school_roll_call_cover", "school_ptm_slots", "school_homework", "school_daily_attendance", "school_ptm_days",
          "school_sections", "class_subjects"]
TRIAL_ONLY = {"school_skills", "school_exams"}     # setup made by trying school mode; no class, student or money in them
TYPES = ["school_voucher_kind", "school_exam_kind", "school_promotion_decision", "school_day_status"]
PROGRAM_COLUMNS = ["school_level", "school_stage", "stream", "promotes_to_id"]
SETTINGS = ["school_mode", "sms_on_school_absence", "sms_on_homework", "sms_on_ptm", "school_weight_first_term", "school_weight_mid_term",
            "school_weight_final", "school_pass_percent", "school_subject_pass_percent", "school_fee_due_day", "school_late_fine",
            "school_sibling_discount_second", "school_sibling_discount_third", "school_admission_due_days", "sms_on_school_fee",
            "homework_digest_hour", "edition.kind", "edition.product"]


def _found_school_data(bind) -> list[str]:
    """Real school use: rows that hold classes, students or money. Switches and trial setup don't count."""
    insp = sa.inspect(bind)
    found = []
    for t in TABLES:
        if t in TRIAL_ONLY:
            continue
        if insp.has_table(t):
            n = bind.execute(sa.text(f'SELECT count(*) FROM "{t}"')).scalar_one()
            if n:
                found.append(f"{t}: {n} row(s)")
    cols = {c["name"] for c in insp.get_columns("programs")}
    for c in PROGRAM_COLUMNS:
        if c in cols:
            n = bind.execute(sa.text(f'SELECT count(*) FROM programs WHERE "{c}" IS NOT NULL')).scalar_one()
            if n:
                found.append(f"programs.{c}: {n} program(s) set")
    return found


def upgrade() -> None:
    bind = op.get_bind()
    found = _found_school_data(bind)
    if found:
        raise RuntimeError("Not removing School & College: this portal is used as a school. Move it to the school system first.\n  - "
                           + "\n  - ".join(found))
    insp = sa.inspect(bind)
    for t in TABLES:
        if insp.has_table(t):
            op.drop_table(t)
    for name in TYPES:
        op.execute(f"DROP TYPE IF EXISTS {name}")
    cols = {c["name"] for c in insp.get_columns("programs")}
    if "promotes_to_id" in cols:
        op.execute("ALTER TABLE programs DROP CONSTRAINT IF EXISTS fk_programs_promotes_to_id_programs")
    for c in PROGRAM_COLUMNS:
        if c in cols:
            op.drop_column("programs", c)
    if insp.has_table("policy_settings"):
        keys = ", ".join(f"'{k}'" for k in SETTINGS)
        op.execute(f"DELETE FROM policy_settings WHERE key IN ({keys})")


def _old(name: str):
    path = Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location(f"_old_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def downgrade() -> None:
    """Empty school tables and columns again, by re-running the migrations that first made them."""
    _old("d1f3b5c7e9a1_school_classes_and_sections.py").upgrade()
    _old("f3b5d7f9a1c3_school_daily_roll_call_homework_ptm.py").upgrade()
    _old("a4c6e8a0b2d4_school_exams_report_cards_promotion.py").upgrade()
    fees = _old("b5d7f9b1c3e5_school_fees.py")
    real_add = op.add_column                                      # fee_structures.late_fee_once was kept: don't add it twice

    def add_column(table, column, *a, **k):
        if table == "fee_structures" and column.name == "late_fee_once":
            return None
        return real_add(table, column, *a, **k)

    op.add_column = add_column
    try:
        fees.upgrade()
    finally:
        op.add_column = real_add
