"""staff attendance: re-check unpaid months against each person's current relaxation (data only)

From 1.96.0 lateness and early leaving are counted from the end of the relaxation (9:00 start, 10 minutes' relaxation:
9:22 is 12 minutes late, not 22). This re-checks, once, every marked day in months whose payroll is not approved or
paid: it takes each person's current relaxation (their own timing, else their job role's, else the default) and works
out the late / early minutes again from the recorded arrival and leaving times. Start and end times are not changed.

Production impact: data only, no schema change. Updates late_minutes / early_minutes (and the relaxation stored on the
day) for days in unpaid months only; typically a few thousand rows, seconds. Approved and paid months are untouched,
so paid salaries are not affected. Payroll counts late *days*, which stay the same except for days that were marked
before the person's relaxation was set (those become on time). A draft payroll for such a month shows "attendance
changed - Recalculate". Downgrade does nothing (the earlier numbers are not kept).

Revision ID: e5a7c9e1f3b5
Revises: d4f6a8c0e2b4
Create Date: 2026-12-03 14:00:00

"""
from datetime import datetime
from zoneinfo import ZoneInfo

from alembic import op
import sqlalchemy as sa


revision = 'e5a7c9e1f3b5'
down_revision = 'd4f6a8c0e2b4'
branch_labels = None
depends_on = None

FALLBACK_IN, FALLBACK_OUT = 10, 0          # app/timekeeping/service.py FALLBACK, when no default timing was ever saved


def _minutes(a: datetime, b: datetime) -> int:
    return int((a - b).total_seconds() // 60)


def upgrade() -> None:
    from app.core.config import settings

    tz = ZoneInfo(settings.institute_timezone)
    bind = op.get_bind()
    locked = {r[0] for r in bind.execute(sa.text("SELECT month FROM payroll_runs WHERE status IN ('APPROVED', 'PAID')"))}
    timings = list(bind.execute(sa.text("SELECT scope, employee_id, job_role_id, grace_in_minutes, grace_out_minutes FROM staff_timings")))
    own = {t.employee_id: t for t in timings if t.scope == "EMPLOYEE"}
    by_role = {t.job_role_id: t for t in timings if t.scope == "JOB_ROLE"}
    default = next((t for t in timings if t.scope == "DEFAULT"), None)
    role_of = {r[0]: r[1] for r in bind.execute(sa.text("SELECT id, job_role_id FROM employees"))}

    def grace(emp_id):
        t = own.get(emp_id) or by_role.get(role_of.get(emp_id)) or default
        return (t.grace_in_minutes, t.grace_out_minutes) if t is not None else (FALLBACK_IN, FALLBACK_OUT)

    start = None
    if locked:
        last = max(locked)
        start = datetime(last.year + (last.month == 12), last.month % 12 + 1, 1).date()
    q = ("SELECT id, employee_id, work_date, expected_in, expected_out, check_in_at, check_out_at, is_working_day, excused, "
         "late_minutes, early_minutes, grace_in_minutes, grace_out_minutes FROM staff_attendance")
    rows = bind.execute(sa.text(q + (" WHERE work_date >= :s" if start else "")), {"s": start} if start else {})
    upd = sa.text("UPDATE staff_attendance SET late_minutes = :l, early_minutes = :e, grace_in_minutes = :gi, grace_out_minutes = :go WHERE id = :id")
    for r in list(rows):
        if r.work_date.replace(day=1) in locked:
            continue
        gi, go = grace(r.employee_id)
        late = early = 0
        if not r.excused and r.is_working_day:
            if r.check_in_at is not None and r.expected_in is not None:
                arrived = r.check_in_at.astimezone(tz).replace(tzinfo=None)
                late = max(0, _minutes(arrived, datetime.combine(arrived.date(), r.expected_in)) - gi)
            if r.check_out_at is not None and r.expected_out is not None:
                left = r.check_out_at.astimezone(tz).replace(tzinfo=None)
                early = max(0, _minutes(datetime.combine(left.date(), r.expected_out), left) - go)
        if (late, early, gi, go) != (r.late_minutes, r.early_minutes, r.grace_in_minutes, r.grace_out_minutes):
            bind.execute(upd, {"l": late, "e": early, "gi": gi, "go": go, "id": r.id})


def downgrade() -> None:
    pass
