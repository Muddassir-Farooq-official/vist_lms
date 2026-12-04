"""Staff timekeeping: timings, marking in and out, corrections, holidays, CSV import and the monthly summary payroll uses."""
from __future__ import annotations

from app.core.timefmt import hm12

import calendar
import csv
import io
import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.config import settings
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError
from app.employees.models import Employee, EmployeeStatus, JobRole
from app.timekeeping import rules
from app.timekeeping.models import StaffAttendance, StaffTiming, StaffTimingPeriod
from app.core.csvtext import decode_csv

ACTIVE = (EmployeeStatus.ACTIVE, EmployeeStatus.ON_LEAVE)
UNDO_MINUTES = 10
FALLBACK = {"in_time": time(9, 0), "out_time": time(17, 0), "grace_in_minutes": 10, "grace_out_minutes": 0, "working_days": "0,1,2,3,4,5"}


def tz() -> ZoneInfo:
    return ZoneInfo(settings.institute_timezone)


def now_local() -> datetime:
    return datetime.now(tz())


def local(dt: datetime | None) -> datetime | None:
    return dt.astimezone(tz()) if dt else None


def at_local(day: date, clock: time) -> datetime:
    return datetime(day.year, day.month, day.day, clock.hour, clock.minute, tzinfo=tz())


def month_bounds(month: date) -> tuple[date, date]:
    first = month.replace(day=1)
    return first, first.replace(day=calendar.monthrange(first.year, first.month)[1])


class Timing:
    """The timing that applies to one employee, and where it came from."""

    def __init__(self, row: StaffTiming | None, source: str):
        data = {k: getattr(row, k) for k in FALLBACK} if row is not None else dict(FALLBACK)
        self.in_time: time = data["in_time"]
        self.out_time: time = data["out_time"]
        self.grace_in: int = data["grace_in_minutes"]
        self.grace_out: int = data["grace_out_minutes"]
        self.days: set[int] = rules.parse_days(data["working_days"])
        self.day_times: dict[int, tuple[time, time]] = {}
        for k, v in ((getattr(row, "day_times", None) or {}) if row is not None else {}).items():
            try:
                self.day_times[int(k)] = (time.fromisoformat(v[0]), time.fromisoformat(v[1]))
            except (TypeError, ValueError, IndexError):
                continue
        self.source = source
        self.periods: list[StaffTimingPeriod] = []          # date ranges with other times, the one that wins first

    def times(self, day: date) -> tuple[time, time]:
        """Arrival and leaving time on that day: a period's times (e.g. Ramadan) if one covers the day, else the day's own
        times (e.g. a short Friday), else the usual ones."""
        for p in self.periods:
            if p.start_date <= day <= p.end_date:
                own = _day_times(p.day_times)
                return own.get(day.weekday(), (p.in_time, p.out_time))
        return self.day_times.get(day.weekday(), (self.in_time, self.out_time))

    def period_on(self, day: date) -> StaffTimingPeriod | None:
        return next((p for p in self.periods if p.start_date <= day <= p.end_date), None)

    def out(self, day: date | None = None) -> dict:
        """With a day: in_time / out_time are that day's times (the board, today). days_label names the days with their own times."""
        tin, tout = self.times(day) if day is not None else (self.in_time, self.out_time)
        special = {d: v for d, v in sorted(self.day_times.items()) if d in self.days}
        label = rules.describe_days(self.days) + "".join(f" · {rules.DAY_NAMES[d]} {a:%H:%M}–{b:%H:%M}" for d, (a, b) in special.items())
        return {"in_time": tin.strftime("%H:%M"), "out_time": tout.strftime("%H:%M"), "grace_in_minutes": self.grace_in,
                "grace_out_minutes": self.grace_out, "working_days": sorted(self.days), "days_label": label, "source": self.source,
                "usual_in_time": self.in_time.strftime("%H:%M"), "usual_out_time": self.out_time.strftime("%H:%M"),
                "day_times": {str(d): [a.strftime("%H:%M"), b.strftime("%H:%M")] for d, (a, b) in special.items()},
                "period": (lambda p: {"label": p.label, "start_date": p.start_date, "end_date": p.end_date} if p else None)(self.period_on(day) if day is not None else None)}


def _day_times(raw: dict | None) -> dict[int, tuple[time, time]]:
    out = {}
    for k, v in (raw or {}).items():
        try:
            out[int(k)] = (time.fromisoformat(v[0]), time.fromisoformat(v[1]))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def _period_out(p: StaffTimingPeriod) -> dict:
    return {"id": p.id, "label": p.label, "start_date": p.start_date, "end_date": p.end_date, "in_time": p.in_time.strftime("%H:%M"),
            "out_time": p.out_time.strftime("%H:%M"), "day_times": {str(d): [a.strftime("%H:%M"), b.strftime("%H:%M")] for d, (a, b) in sorted(_day_times(p.day_times).items())},
            "everyone": p.everyone}


def _timing_row_out(t: StaffTiming) -> dict:
    return {"id": t.id, "scope": t.scope, "job_role_id": t.job_role_id, "employee_id": t.employee_id, **Timing(t, t.scope).out()}


class TimekeepingService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    # ------------------------------------------------------------------ timings
    async def _default_row(self) -> StaffTiming | None:
        return (await self.session.execute(select(StaffTiming).where(StaffTiming.scope == "DEFAULT"))).scalars().first()

    async def timings_for(self, employees: list[Employee]) -> dict[uuid.UUID, Timing]:
        """The timing for each employee: their own, else their job role's, else the default."""
        ids = [e.id for e in employees]
        roles = {e.job_role_id for e in employees}
        own = {t.employee_id: t for t in (await self.session.execute(select(StaffTiming).where(StaffTiming.employee_id.in_(ids or [uuid.uuid4()])))).scalars()}
        by_role = {t.job_role_id: t for t in (await self.session.execute(select(StaffTiming).where(StaffTiming.job_role_id.in_(roles or {uuid.uuid4()})))).scalars()}
        default = await self._default_row()
        rows = [*own.values(), *by_role.values(), *([default] if default is not None else [])]
        periods: dict[uuid.UUID, list[StaffTimingPeriod]] = {}
        if rows:
            for pr in (await self.session.execute(select(StaffTimingPeriod).where(StaffTimingPeriod.timing_id.in_([r.id for r in rows]))
                                                  .order_by(StaffTimingPeriod.start_date))).scalars():
                periods.setdefault(pr.timing_id, []).append(pr)
        for_all = [pr for pr in periods.get(default.id, []) if pr.everyone] if default is not None else []
        out = {}
        for e in employees:
            if e.id in own:
                t = out[e.id] = Timing(own[e.id], "EMPLOYEE")
                t.periods = periods.get(own[e.id].id, []) + for_all
            elif e.job_role_id in by_role:
                t = out[e.id] = Timing(by_role[e.job_role_id], "JOB_ROLE")
                t.periods = periods.get(by_role[e.job_role_id].id, []) + for_all
            else:
                t = out[e.id] = Timing(default, "DEFAULT")
                t.periods = list(periods.get(default.id, [])) if default is not None else []
        return out

    async def timings(self) -> dict:
        default = await self._default_row()
        roles = (await self.session.execute(select(JobRole).where(JobRole.is_active.is_(True)).order_by(JobRole.title))).scalars().all()
        role_rows = {t.job_role_id: t for t in (await self.session.execute(select(StaffTiming).where(StaffTiming.scope == "JOB_ROLE"))).scalars()}
        emp_rows = (await self.session.execute(select(StaffTiming, Employee).join(Employee, Employee.id == StaffTiming.employee_id)
                                               .where(StaffTiming.scope == "EMPLOYEE").order_by(Employee.first_name))).all()
        ids = [t.id for t in role_rows.values()] + [t.id for t, _ in emp_rows] + ([default.id] if default is not None else [])
        periods: dict[uuid.UUID, list[dict]] = {}
        if ids:
            for pr in (await self.session.execute(select(StaffTimingPeriod).where(StaffTimingPeriod.timing_id.in_(ids)).order_by(StaffTimingPeriod.start_date))).scalars():
                periods.setdefault(pr.timing_id, []).append(_period_out(pr))
        return {"default": {**Timing(default, "DEFAULT").out(), "periods": periods.get(default.id, []) if default is not None else []},
                "job_roles": [{"job_role_id": r.id, "title": r.title, "is_teacher": r.default_role_code == "TEACHER",
                               "timing": {**_timing_row_out(role_rows[r.id]), "periods": periods.get(role_rows[r.id].id, [])} if r.id in role_rows else None} for r in roles],
                "employees": [{"employee_id": e.id, "name": f"{e.first_name} {e.last_name}", "employee_code": e.employee_code,
                               "timing": {**_timing_row_out(t), "periods": periods.get(t.id, [])}} for t, e in emp_rows]}

    # ------------------------------------------------------------------ date-range timings (e.g. Ramadan)
    async def _timing_row(self, scope: str, target_id: uuid.UUID | None, *, create: bool) -> StaffTiming | None:
        if scope == "DEFAULT":
            row = await self._default_row()
            if row is None and create:                      # never saved: start from the built-in default
                row = StaffTiming(scope="DEFAULT", **FALLBACK)
                self.session.add(row)
                await self.session.flush()
            return row
        col = StaffTiming.job_role_id if scope == "JOB_ROLE" else StaffTiming.employee_id
        return (await self.session.execute(select(StaffTiming).where(col == target_id))).scalars().first()

    async def add_period(self, scope: str, target_id: uuid.UUID | None, data: dict, *, actor_id: uuid.UUID) -> dict:
        """Other arrival / leaving times for a date range on a timing (only the times change; relaxation and working days
        stay). Applies to marks made from now on, like any timing change. A job role / person needs their own timing first."""
        row = await self._timing_row(scope, target_id, create=True)
        if row is None:
            raise BusinessRuleViolationError("Set this timing first; a date range changes the times of an existing timing.")
        start, end = data["start_date"], data["end_date"]
        if end < start:
            raise BusinessRuleViolationError("The last day must be on or after the first day.")
        if (end - start).days > 120:
            raise BusinessRuleViolationError("A date range can be at most 4 months; for a lasting change, change the timing itself.")
        label = (data.get("label") or "").strip()
        if not label:
            raise BusinessRuleViolationError("Give the date range a name, e.g. Ramadan timing.")
        clean = self._clean({"in_time": data["in_time"], "out_time": data["out_time"], "working_days": list(range(7)), "day_times": data.get("day_times")})
        clash = (await self.session.execute(select(StaffTimingPeriod).where(
            StaffTimingPeriod.timing_id == row.id, StaffTimingPeriod.start_date <= end, StaffTimingPeriod.end_date >= start))).scalars().first()
        if clash is not None:
            raise BusinessRuleViolationError(f"It overlaps \u201c{clash.label}\u201d ({clash.start_date:%d %b} \u2013 {clash.end_date:%d %b %Y}). Change or remove that one first.")
        p = StaffTimingPeriod(timing_id=row.id, label=label[:60], start_date=start, end_date=end, in_time=clean["in_time"], out_time=clean["out_time"],
                              day_times=clean["day_times"], everyone=bool(data.get("everyone")) and scope == "DEFAULT", created_by=actor_id)
        self.session.add(p)
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="timekeeping.timing_period_added", entity_type="staff_timing", entity_id=row.id,
                             metadata={"scope": scope, "period": {k: str(v) for k, v in _period_out(p).items()}})
        return _period_out(p)

    async def remove_period(self, period_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
        p = await self.session.get(StaffTimingPeriod, period_id)
        if p is None:
            raise ResourceNotFoundError("Date range not found.")
        before = {k: str(v) for k, v in _period_out(p).items()}
        await self.session.delete(p)
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="timekeeping.timing_period_removed", entity_type="staff_timing", entity_id=p.timing_id, before=before)

    @staticmethod
    def _clean(data: dict) -> dict:
        try:
            tin = data["in_time"] if isinstance(data["in_time"], time) else time.fromisoformat(str(data["in_time"])[:5])
            tout = data["out_time"] if isinstance(data["out_time"], time) else time.fromisoformat(str(data["out_time"])[:5])
        except (KeyError, ValueError):
            raise BusinessRuleViolationError("Enter the arrival and leaving times as HH:MM.") from None
        if tout <= tin:
            raise BusinessRuleViolationError("The leaving time must be after the arrival time.")
        wd = data.get("working_days")
        days = rules.parse_days(wd) if isinstance(wd, str) else {int(x) for x in (wd or []) if 0 <= int(x) <= 6}
        if not days:
            raise BusinessRuleViolationError("Choose at least one working day.")
        gi, go = int(data.get("grace_in_minutes") or 0), int(data.get("grace_out_minutes") or 0)
        if not (0 <= gi <= 180 and 0 <= go <= 180):
            raise BusinessRuleViolationError("Relaxation must be between 0 and 180 minutes.")
        special = {}
        for k, v in (data.get("day_times") or {}).items():
            try:
                d = int(k)
                a = v[0] if isinstance(v[0], time) else time.fromisoformat(str(v[0])[:5])
                b = v[1] if isinstance(v[1], time) else time.fromisoformat(str(v[1])[:5])
            except (TypeError, ValueError, IndexError):
                raise BusinessRuleViolationError("Enter each day's own arrival and leaving times as HH:MM.") from None
            if not 0 <= d <= 6:
                raise BusinessRuleViolationError("Unknown day.")
            if b <= a:
                raise BusinessRuleViolationError(f"{rules.DAY_NAMES[d]}: the leaving time must be after the arrival time.")
            if d in days and (a, b) != (tin, tout):
                special[str(d)] = [a.strftime("%H:%M"), b.strftime("%H:%M")]
        return {"in_time": tin, "out_time": tout, "grace_in_minutes": gi, "grace_out_minutes": go, "working_days": rules.format_days(days),
                "day_times": special or None}

    async def set_timing(self, scope: str, target_id: uuid.UUID | None, data: dict | None, *, actor_id: uuid.UUID) -> int:
        """Set (or, with data=None, remove) the default, a job role's or an employee's timing. With apply_to_marked in
        data, the new arrival / leaving times are also applied to days already marked (not in approved / paid months)."""
        apply_times = bool(data.pop("apply_to_marked", False)) if data else False
        if scope == "DEFAULT":
            row = await self._default_row()
        elif scope == "JOB_ROLE":
            if await self.session.get(JobRole, target_id) is None:
                raise ResourceNotFoundError("Job role not found.")
            row = (await self.session.execute(select(StaffTiming).where(StaffTiming.job_role_id == target_id))).scalars().first()
        elif scope == "EMPLOYEE":
            if await self.session.get(Employee, target_id) is None:
                raise ResourceNotFoundError("Employee not found.")
            row = (await self.session.execute(select(StaffTiming).where(StaffTiming.employee_id == target_id))).scalars().first()
        else:
            raise BusinessRuleViolationError("Unknown timing level.")
        before = Timing(row, scope).out() if row else None
        if data is None:
            if scope == "DEFAULT":
                raise BusinessRuleViolationError("The default timing cannot be removed, only changed.")
            if row is not None:
                await self.session.delete(row)
        else:
            clean = self._clean(data)
            if row is None:
                row = StaffTiming(scope=scope, job_role_id=target_id if scope == "JOB_ROLE" else None, employee_id=target_id if scope == "EMPLOYEE" else None, **clean)
                self.session.add(row)
            else:
                for k, v in clean.items():
                    setattr(row, k, v)
        await self.session.flush()
        changed = await self._reapply_relaxation(scope, target_id, times=apply_times)
        await self.audit.log(actor_user_id=actor_id, action="timekeeping.timing_set" if data else "timekeeping.timing_removed", entity_type="staff_timing",
                             entity_id=target_id, before=before, metadata={"scope": scope, "after": {k: str(v) for k, v in (data or {}).items()},
                                                                            "earlier_days_updated": changed})
        return changed

    async def _reapply_relaxation(self, scope: str, target_id: uuid.UUID | None, *, times: bool = False) -> int:
        """A new relaxation (arrival / leaving minutes) also counts for days already marked, so someone given relaxation is
        not left counted late / early for earlier days. Only the relaxation is re-applied (the start and end times stay as
        they were when marked), and never in a month whose payroll is approved or paid. Returns how many days changed."""
        from app.payroll.models import PayrollRun, PayrollStatus

        q = select(Employee)
        if scope == "EMPLOYEE":
            q = q.where(Employee.id == target_id)
        elif scope == "JOB_ROLE":
            q = q.where(Employee.job_role_id == target_id)
        people = list((await self.session.execute(q)).scalars())
        if not people:
            return 0
        locked = {m for (m,) in (await self.session.execute(select(PayrollRun.month).where(
            PayrollRun.status.in_((PayrollStatus.APPROVED, PayrollStatus.PAID))))).all()}
        start = (max(locked).replace(day=28) + timedelta(days=4)).replace(day=1) if locked else None
        timing = await self.timings_for(people)
        q = select(StaffAttendance).where(StaffAttendance.employee_id.in_([e.id for e in people]))
        if start is not None:
            q = q.where(StaffAttendance.work_date >= start)
        changed = 0
        for row in (await self.session.execute(q)).scalars():
            t = timing[row.employee_id]
            if row.work_date.replace(day=1) in locked:
                continue
            tin, tout = rules.leave_times(*t.times(row.work_date), row.half_off, row.short_from, row.short_to)   # part-day leave kept
            same_times = not times or not row.is_working_day or (row.expected_in == tin and row.expected_out == tout)
            if same_times and row.grace_in_minutes == t.grace_in and row.grace_out_minutes == t.grace_out:
                continue
            row.grace_in_minutes, row.grace_out_minutes = t.grace_in, t.grace_out
            if not same_times:                              # asked for: the new arrival / leaving times for days already marked
                row.expected_in, row.expected_out = tin, tout
            self._recompute(row)
            changed += 1
        if changed:
            await self.session.flush()
        return changed

    # ------------------------------------------------------------------ the day's rows
    async def _employee(self, employee_id: uuid.UUID) -> Employee:
        e = await self.session.get(Employee, employee_id)
        if e is None:
            raise ResourceNotFoundError("Employee not found.")
        return e

    async def _row(self, employee_id: uuid.UUID, day: date) -> StaffAttendance | None:
        return (await self.session.execute(select(StaffAttendance).where(StaffAttendance.employee_id == employee_id, StaffAttendance.work_date == day))).scalars().first()

    @staticmethod
    def _recompute(row: StaffAttendance) -> None:
        if row.excused:
            row.late_minutes = row.early_minutes = 0
            return
        row.late_minutes = rules.late_minutes(local(row.check_in_at), row.expected_in, row.grace_in_minutes, row.is_working_day) if row.check_in_at else 0
        row.early_minutes = rules.early_minutes(local(row.check_out_at), row.expected_out, row.grace_out_minutes, row.is_working_day) if row.check_out_at else 0

    async def _new_row(self, emp: Employee, day: date) -> StaffAttendance:
        t = (await self.timings_for([emp]))[emp.id]
        working = day.weekday() in t.days
        tin, tout = t.times(day)
        row = StaffAttendance(employee_id=emp.id, work_date=day, expected_in=tin, expected_out=tout, grace_in_minutes=t.grace_in,
                              grace_out_minutes=t.grace_out, is_working_day=working, late_minutes=0, early_minutes=0, excused=False, source="MARKED")
        self.session.add(row)
        return row

    async def mark(self, employee_id: uuid.UUID, action: str, *, actor_id: uuid.UUID) -> dict:
        """The guard / office marks someone in or out NOW."""
        emp = await self._employee(employee_id)
        if emp.status not in ACTIVE:
            raise BusinessRuleViolationError(f"{emp.first_name} {emp.last_name} is not a current member of staff.")
        moment = now_local()
        today = moment.date()
        row = await self._row(emp.id, today)
        if action == "IN":
            if row is not None and row.check_in_at is not None:
                raise BusinessRuleViolationError(f"Already marked in at {hm12(local(row.check_in_at))}.")
            if row is None:
                row = await self._new_row(emp, today)
            row.check_in_at, row.in_marked_by = moment.astimezone(timezone.utc), actor_id
        elif action == "OUT":
            if row is None or row.check_in_at is None:
                raise BusinessRuleViolationError("Mark them in first (or ask the administration to enter the arrival time).")
            if row.check_out_at is not None:
                raise BusinessRuleViolationError(f"Already marked out at {hm12(local(row.check_out_at))}.")
            row.check_out_at, row.out_marked_by = moment.astimezone(timezone.utc), actor_id
        else:
            raise BusinessRuleViolationError("Choose in or out.")
        was = (row.late_minutes or 0, row.early_minutes or 0)
        self._recompute(row)
        await self.session.flush()
        await self._late_alert(emp, row, was)
        await self.audit.log(actor_user_id=actor_id, action=f"timekeeping.marked_{action.lower()}", entity_type="staff_attendance", entity_id=row.id,
                             metadata={"employee": emp.employee_code, "at": moment.strftime("%Y-%m-%d %H:%M"), "late_minutes": row.late_minutes, "early_minutes": row.early_minutes})
        return (await self.board(day=today, q=None, employee_ids=[emp.id]))[0]

    async def _late_alert(self, emp: Employee, row: StaffAttendance, was: tuple[int, int]) -> None:
        """Tell the person the same day they were marked late or left early (not for earlier days, e.g. a month's
        biometric file), with how many late / early marks they have this month and what that costs."""
        if row.work_date != now_local().date() or emp.user_id is None:
            return
        late = (row.late_minutes or 0) > 0 and was[0] == 0
        early = (row.early_minutes or 0) > 0 and was[1] == 0
        if not (late or early):
            return
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification

        first = row.work_date.replace(day=1)
        marks = (await self.session.execute(select(func.count()).select_from(StaffAttendance).where(
            StaffAttendance.employee_id == emp.id, StaffAttendance.work_date >= first, StaffAttendance.work_date <= row.work_date,
            StaffAttendance.excused.is_(False), (StaffAttendance.late_minutes > 0) | (StaffAttendance.early_minutes > 0)))).scalar_one()
        what = f"late today ({row.late_minutes} min)" if late else f"leaving early today ({row.early_minutes} min)"
        per = int(settings.payroll_late_marks_per_day or 0)
        rule = (f" Every {per} late / early marks cost one day's pay ({marks % per or per} of {per} towards the next)."
                if per and settings.payroll_attendance_deductions else "")
        await create_notification(self.session, user_id=emp.user_id, category=NotificationCategory.PAYROLL,
                                  title=f"Marked {what}", message=f"{marks} late / early mark{'s' if marks != 1 else ''} this month.{rule} "
                                  "If this is wrong, ask the administration to correct it.", link=await self._pay_link(emp.user_id))

    async def _pay_link(self, user_id) -> str:
        from app.payroll.service import PayrollService

        return await PayrollService(self.session)._link_for(user_id)

    async def undo(self, employee_id: uuid.UUID, *, actor_id: uuid.UUID, admin: bool) -> dict:
        """Take back today's latest mark: your own within 10 minutes (the administration any time)."""
        today = now_local().date()
        row = await self._row(employee_id, today)
        if row is None or row.check_in_at is None:
            raise BusinessRuleViolationError("Nothing to take back today.")
        field, by = ("check_out_at", "out_marked_by") if row.check_out_at else ("check_in_at", "in_marked_by")
        if not admin and (getattr(row, by) != actor_id or now_local() - local(getattr(row, field)) > timedelta(minutes=UNDO_MINUTES)):
            raise BusinessRuleViolationError(f"You can only take back your own mark within {UNDO_MINUTES} minutes. Ask the administration to correct it.")
        setattr(row, field, None)
        setattr(row, by, None)
        self._recompute(row)
        if row.check_in_at is None and not row.excused:
            await self.session.delete(row)
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="timekeeping.mark_undone", entity_type="staff_attendance", entity_id=employee_id, metadata={"field": field})
        return (await self.board(day=today, q=None, employee_ids=[employee_id]))[0]

    async def correct(self, employee_id: uuid.UUID, day: date, data: dict, *, actor_id: uuid.UUID) -> dict:
        """Administration: set the arrival / leaving time for any day, excuse the day, or clear it."""
        emp = await self._employee(employee_id)
        if day > now_local().date():
            raise BusinessRuleViolationError("You cannot record a day in the future.")
        row = await self._row(emp.id, day)
        before = self._audit_view(row)
        if data.get("clear"):
            if row is not None:
                await self.session.delete(row)
            await self.session.flush()
            await self.audit.log(actor_user_id=actor_id, action="timekeeping.day_cleared", entity_type="staff_attendance", entity_id=emp.id, before=before,
                                 metadata={"day": str(day), "reason": data.get("note")})
            return (await self.board(day=day, q=None, employee_ids=[emp.id]))[0]
        if row is None:
            row = await self._new_row(emp, day)
        tin, tout = data.get("check_in"), data.get("check_out")
        if "check_in" in data:
            row.check_in_at = at_local(day, tin).astimezone(timezone.utc) if tin else None
        if "check_out" in data:
            row.check_out_at = at_local(day, tout).astimezone(timezone.utc) if tout else None
        if row.check_out_at and not row.check_in_at:
            raise BusinessRuleViolationError("Enter the arrival time as well.")
        if row.check_in_at and row.check_out_at and row.check_out_at <= row.check_in_at:
            raise BusinessRuleViolationError("The leaving time must be after the arrival time.")
        if "excused" in data and data["excused"] is not None:
            row.excused = bool(data["excused"])
            row.excuse_reason = (data.get("excuse_reason") or "").strip() or None if row.excused else None
            if row.excused and not row.excuse_reason:
                raise BusinessRuleViolationError("Say why the day is excused (official duty, approved leave, holiday...).")
        if data.get("note") is not None:
            row.note = data["note"].strip() or None
        row.source = "CORRECTED"
        was = (row.late_minutes or 0, row.early_minutes or 0)
        self._recompute(row)
        await self.session.flush()
        await self._late_alert(emp, row, was)
        await self.audit.log(actor_user_id=actor_id, action="timekeeping.day_corrected", entity_type="staff_attendance", entity_id=row.id, before=before,
                             after=self._audit_view(row), metadata={"employee": emp.employee_code, "day": str(day)})
        return (await self.board(day=day, q=None, employee_ids=[emp.id]))[0]

    async def holiday(self, day: date, reason: str, *, actor_id: uuid.UUID) -> int:
        """Excuse a whole day for every current employee (a public holiday, a closure). Already-marked arrivals are kept."""
        reason = (reason or "").strip()
        if len(reason) < 3:
            raise BusinessRuleViolationError("Name the holiday or the reason.")
        emps = (await self.session.execute(select(Employee).where(Employee.status.in_(ACTIVE)))).scalars().all()
        count = 0
        for e in emps:
            row = await self._row(e.id, day) or await self._new_row(e, day)
            row.excused, row.excuse_reason, row.source = True, reason[:200], "CORRECTED"
            self._recompute(row)
            count += 1
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="timekeeping.holiday", entity_type="staff_attendance", entity_id=None, metadata={"day": str(day), "reason": reason, "employees": count})
        return count

    async def unholiday(self, day: date, reason: str) -> int:
        """A holiday removed from the calendar: the day is a working day again for everyone it excused (nobody else's
        excuse, e.g. approved leave, is touched)."""
        rows = (await self.session.execute(select(StaffAttendance).where(
            StaffAttendance.work_date == day, StaffAttendance.excused.is_(True), StaffAttendance.excuse_reason == reason[:200]))).scalars().all()
        for row in rows:
            row.excused, row.excuse_reason = False, None
            self._recompute(row)
        await self.session.flush()
        return len(rows)

    async def excuse_range(self, employee_id: uuid.UUID, first: date, last: date, reason: str, *, actor_id: uuid.UUID) -> int:
        """Approved leave: every day from `first` to `last` is excused for this employee (no absence, no late marks). Marks already made are kept."""
        emp = await self._employee(employee_id)
        reason = (reason or "").strip() or "Approved leave"
        if last < first:
            first, last = last, first
        if (last - first).days > 120:
            raise BusinessRuleViolationError("Leave of more than 120 days cannot be recorded in one go.")
        day, count = first, 0
        while day <= last:
            row = await self._row(emp.id, day) or await self._new_row(emp, day)
            row.excused, row.excuse_reason, row.source = True, reason[:200], "CORRECTED"
            self._recompute(row)
            count += 1
            day += timedelta(days=1)
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="timekeeping.leave_excused", entity_type="staff_attendance", entity_id=emp.id,
                             metadata={"from": str(first), "to": str(last), "days": count, "reason": reason})
        return count

    async def part_day(self, employee_id: uuid.UUID, day: date, *, half_off: str | None = None, short: tuple[time, time] | None = None,
                       clear: bool = False) -> StaffAttendance:
        """Approved part-day leave on one day (or taken off again with clear): half a day off (AM / PM) moves the arrival or
        leaving time to the middle of the day; short leave at the start or end of the day moves it to the end / start of the
        short leave. Late / early minutes are worked out again; marks already made are kept."""
        emp = await self._employee(employee_id)
        row = await self._row(emp.id, day) or await self._new_row(emp, day)
        if clear:
            row.half_off, row.short_from, row.short_to = None, None, None
        else:
            if half_off is not None:
                row.half_off = half_off
            if short is not None:
                row.short_from, row.short_to = short
        t = (await self.timings_for([emp]))[emp.id]
        if row.is_working_day:
            row.expected_in, row.expected_out = rules.leave_times(*t.times(day), row.half_off, row.short_from, row.short_to)
        self._recompute(row)
        await self.session.flush()
        return row

    async def my_month(self, user_id: uuid.UUID, month: date) -> dict:
        emp = (await self.session.execute(select(Employee).where(Employee.user_id == user_id))).scalars().first()
        if emp is None:
            raise BusinessRuleViolationError("You are not a member of staff, so there is no attendance for you.")
        return await self.employee_month(emp.id, month)

    async def import_csv(self, raw: bytes, *, dry_run: bool, actor_id: uuid.UUID) -> dict:
        """employee_code,date,check_in,check_out (times HH:MM, date YYYY-MM-DD) -- e.g. exported from a biometric machine."""
        try:
            text = decode_csv(raw)
        except UnicodeDecodeError:
            raise BusinessRuleViolationError("Save the file as CSV (UTF-8).") from None
        reader = csv.DictReader(io.StringIO(text))
        need = {"employee_code", "date", "check_in", "check_out"}
        if not reader.fieldnames or not need <= {h.strip().lower() for h in reader.fieldnames}:
            raise BusinessRuleViolationError("The first row must be: employee_code,date,check_in,check_out")
        codes = {e.employee_code.upper(): e for e in (await self.session.execute(select(Employee))).scalars()}
        errors, ok = [], 0
        today = now_local().date()
        for n, raw_row in enumerate(reader, start=2):
            r = {k.strip().lower(): (v or "").strip() for k, v in raw_row.items() if k}
            if not any(r.values()):
                continue
            emp = codes.get(r["employee_code"].upper())
            try:
                day = date.fromisoformat(r["date"])
                tin = time.fromisoformat(r["check_in"][:5]) if r["check_in"] else None
                tout = time.fromisoformat(r["check_out"][:5]) if r["check_out"] else None
            except ValueError:
                errors.append({"row": n, "message": "Date must be YYYY-MM-DD and times HH:MM."})
                continue
            if emp is None:
                errors.append({"row": n, "message": f"No employee with code {r['employee_code']}."})
                continue
            if day > today:
                errors.append({"row": n, "message": "The date is in the future."})
                continue
            if tin is None:
                errors.append({"row": n, "message": "The arrival time is missing."})
                continue
            if tout is not None and tout <= tin:
                errors.append({"row": n, "message": "Leaving is before arrival."})
                continue
            ok += 1
            if not dry_run:
                row = await self._row(emp.id, day) or await self._new_row(emp, day)
                row.check_in_at = at_local(day, tin).astimezone(timezone.utc)
                row.check_out_at = at_local(day, tout).astimezone(timezone.utc) if tout else None
                row.source = "IMPORTED"
                was = (row.late_minutes or 0, row.early_minutes or 0)
                self._recompute(row)
                if day == now_local().date():
                    await self.session.flush()
                    await self._late_alert(emp, row, was)
        if not dry_run:
            await self.session.flush()
            await self.audit.log(actor_user_id=actor_id, action="timekeeping.imported", entity_type="staff_attendance", entity_id=None, metadata={"rows": ok, "errors": len(errors)})
        return {"rows_ok": ok, "errors": errors[:200], "dry_run": dry_run}

    # ------------------------------------------------------------------ reading
    @classmethod
    def _audit_view(cls, row: StaffAttendance | None) -> dict | None:
        out = cls._row_out(row)
        return {k: (v if isinstance(v, (bool, int, type(None))) else str(v)) for k, v in out.items()} if out else None

    @staticmethod
    def _row_out(row: StaffAttendance | None) -> dict | None:
        if row is None:
            return None
        li, lo = local(row.check_in_at), local(row.check_out_at)
        return {"id": row.id, "work_date": row.work_date, "check_in": li.strftime("%H:%M") if li else None, "check_out": lo.strftime("%H:%M") if lo else None,
                "expected_in": row.expected_in.strftime("%H:%M") if row.expected_in else None, "expected_out": row.expected_out.strftime("%H:%M") if row.expected_out else None,
                "is_working_day": row.is_working_day, "late_minutes": row.late_minutes, "early_minutes": row.early_minutes, "excused": row.excused,
                "excuse_reason": row.excuse_reason, "source": row.source, "note": row.note, "half_off": row.half_off,
                "short_leave": f"{row.short_from:%H:%M}–{row.short_to:%H:%M}" if row.short_from and row.short_to else None}

    async def board(self, *, day: date, q: str | None, employee_ids: list[uuid.UUID] | None = None, state: str | None = None) -> list[dict]:
        stmt = select(Employee, JobRole.title).join(JobRole, JobRole.id == Employee.job_role_id).order_by(Employee.first_name, Employee.last_name)
        if employee_ids:
            stmt = stmt.where(Employee.id.in_(employee_ids))
        else:
            stmt = stmt.where(Employee.status.in_(ACTIVE))
        if q and q.strip():
            n = f"%{q.strip().lower()}%"
            stmt = stmt.where(or_(func.lower(Employee.first_name + " " + Employee.last_name).like(n), func.lower(Employee.employee_code).like(n)))
        people = (await self.session.execute(stmt.limit(500))).all()
        emps = [e for e, _ in people]
        timing = await self.timings_for(emps)
        rows = {r.employee_id: r for r in (await self.session.execute(select(StaffAttendance).where(StaffAttendance.work_date == day,
                                                                                                     StaffAttendance.employee_id.in_([e.id for e in emps] or [uuid.uuid4()])))).scalars()}
        out = []
        for e, title in people:
            row, t = rows.get(e.id), timing[e.id]
            st = "EXCUSED" if row and row.excused else ("OUT" if row and row.check_out_at else ("IN" if row and row.check_in_at else "NOT_IN"))
            if state and st != state:
                continue
            out.append({"employee_id": e.id, "name": f"{e.first_name} {e.last_name}", "employee_code": e.employee_code, "job_title": title, "department": e.department,
                        "timing": t.out(day), "working_today": day.weekday() in t.days, "state": st, "day": self._row_out(row)})
        return out

    async def scheduled_days(self, month: date, employees: list[Employee]) -> dict[uuid.UUID, int]:
        """How many days in the WHOLE month each person is due to work, from their own timing (their weekdays), or from a day
        already marked as a working / non-working day for them. Used for a day's pay: someone who works 8 days a month
        earns basic / 8 a day. Holidays excused for everyone still count (they are paid days)."""
        first, last = month_bounds(month)
        timing = await self.timings_for(employees)
        marked: dict[uuid.UUID, dict[date, bool]] = {}
        if employees:
            for r in (await self.session.execute(select(StaffAttendance).where(StaffAttendance.employee_id.in_([e.id for e in employees]),
                                                                                StaffAttendance.work_date >= first, StaffAttendance.work_date <= last))).scalars():
                marked.setdefault(r.employee_id, {})[r.work_date] = bool(r.is_working_day)
        out = {}
        for e in employees:
            t, mine, n, d = timing[e.id], marked.get(e.id, {}), 0, first
            while d <= last:
                if mine.get(d, d.weekday() in t.days):
                    n += 1
                d += timedelta(days=1)
            out[e.id] = n
        return out

    async def summary(self, month: date, employees: list[Employee], *, through: date | None = None) -> dict[uuid.UUID, dict]:
        """Per employee, for the month: scheduled working days, present, absent (dates), late, early, missing leaving marks.
        Today is only counted once someone has been marked; days before they joined, and days before the institute
        recorded any staff attendance at all, are never counted."""
        first, last = month_bounds(month)
        today = now_local().date()
        end = min(last, through or today, today)
        timing = await self.timings_for(employees)
        # Days before the institute started recording staff attendance at all are never absences.
        started = (await self.session.execute(select(func.min(StaffAttendance.work_date)))).scalar_one()
        rows: dict[uuid.UUID, dict[date, StaffAttendance]] = {}
        # Was anyone's attendance recorded this month? If so, a working day with no mark is an absence for everyone, even
        # someone with no marks at all (payroll flags them); if nobody was recorded, attendance was not in use that month.
        month_recorded = bool(end >= first and (await self.session.execute(select(StaffAttendance.id).where(
            StaffAttendance.work_date >= first, StaffAttendance.work_date <= end).limit(1))).first())
        if employees and end >= first:
            for r in (await self.session.execute(select(StaffAttendance).where(StaffAttendance.employee_id.in_([e.id for e in employees]),
                                                                                StaffAttendance.work_date >= first, StaffAttendance.work_date <= end))).scalars():
                rows.setdefault(r.employee_id, {})[r.work_date] = r
        out = {}
        for e in employees:
            t, mine = timing[e.id], rows.get(e.id, {})
            s = {"scheduled": 0, "present": 0, "excused": 0, "absent_dates": [], "absent_halves": 0, "late": 0, "early": 0, "missing_out": 0, "recorded": len(mine), "month_recorded": month_recorded, "timing": t.out()}
            d = max(first, e.hire_date or first, started or first)
            stop = min(end, e.left_on) if getattr(e, "left_on", None) else end      # nothing after their last working day
            while d <= stop:
                r = mine.get(d)
                working = r.is_working_day if r is not None else d.weekday() in t.days
                if working:
                    if r is not None and (r.check_in_at or r.excused):
                        s["scheduled"] += 1
                        s["present"] += 1
                        if r.excused:
                            s["excused"] += 1
                        else:
                            s["late"] += 1 if r.late_minutes > 0 else 0
                            if r.check_out_at:
                                s["early"] += 1 if r.early_minutes > 0 else 0
                            elif d < today:
                                s["missing_out"] += 1
                    elif d < today:
                        s["scheduled"] += 1
                        s["absent_dates"].append(d)
                        if r is not None and r.half_off:
                            s["absent_halves"] += 1          # half a day was leave: only the other half is an absence
                d += timedelta(days=1)
            s["absent"] = len(s["absent_dates"]) - s["absent_halves"] / 2 if s["absent_halves"] else len(s["absent_dates"])
            out[e.id] = s
        return out

    async def month_report(self, month: date) -> list[dict]:
        people = (await self.session.execute(select(Employee, JobRole).join(JobRole, JobRole.id == Employee.job_role_id).where(Employee.status.in_(ACTIVE))
                                             .order_by(Employee.first_name, Employee.last_name))).all()
        sums = await self.summary(month, [e for e, _ in people])
        return [{"employee_id": e.id, "name": f"{e.first_name} {e.last_name}", "employee_code": e.employee_code, "job_title": r.title,
                 "is_teacher": r.default_role_code == "TEACHER", **{k: v for k, v in sums[e.id].items() if k != "absent_dates"},
                 "absent_dates": [d.isoformat() for d in sums[e.id]["absent_dates"]]} for e, r in people]

    async def employee_month(self, employee_id: uuid.UUID, month: date) -> dict:
        emp = await self._employee(employee_id)
        first, last = month_bounds(month)
        rows = (await self.session.execute(select(StaffAttendance).where(StaffAttendance.employee_id == emp.id, StaffAttendance.work_date >= first,
                                                                          StaffAttendance.work_date <= last).order_by(StaffAttendance.work_date))).scalars().all()
        s = (await self.summary(month, [emp]))[emp.id]
        return {"employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}", "employee_code": emp.employee_code,
                "summary": {**{k: v for k, v in s.items() if k != "absent_dates"}, "absent_dates": [d.isoformat() for d in s["absent_dates"]]},
                "days": [self._row_out(r) for r in rows], "calendar": await self.month_calendar(emp, month)}
    # ------------------------------------------------------------------ the month, every day (reports, "My pay & attendance")
    async def month_calendar(self, emp: Employee, month: date) -> list[dict]:
        """Every day of the month for one person with what it counts as, the same way `summary` (and so payroll) counts it:
        PRESENT, LATE, EARLY (left early), NO_OUT (no leaving mark), EXCUSED, ABSENT, OFF (not a working day), NOT_YET (today,
        not marked yet), UPCOMING, NOT_EMPLOYED (before joining / after leaving), NOT_RECORDED (before the institute started
        recording staff attendance)."""
        first, last = month_bounds(month)
        today = now_local().date()
        t = (await self.timings_for([emp]))[emp.id]
        started = (await self.session.execute(select(func.min(StaffAttendance.work_date)))).scalar_one()
        rows = {r.work_date: r for r in (await self.session.execute(select(StaffAttendance).where(
            StaffAttendance.employee_id == emp.id, StaffAttendance.work_date >= first, StaffAttendance.work_date <= last))).scalars()}
        out, d = [], first
        while d <= last:
            r = rows.get(d)
            working = r.is_working_day if r is not None else d.weekday() in t.days
            base = self._row_out(r) or {"work_date": d, "check_in": None, "check_out": None, "expected_in": t.times(d)[0].strftime("%H:%M") if working else None,
                                         "expected_out": t.times(d)[1].strftime("%H:%M") if working else None, "is_working_day": working, "late_minutes": 0,
                                         "early_minutes": 0, "excused": False, "excuse_reason": None, "source": None, "note": None}
            left = getattr(emp, "left_on", None)
            if (emp.hire_date and d < emp.hire_date) or (left and d > left):
                st = "NOT_EMPLOYED"
            elif r is not None and r.excused:
                st = "EXCUSED"
            elif r is not None and r.check_in_at:
                if not working:
                    st = "PRESENT"
                elif r.late_minutes > 0:
                    st = "LATE"
                elif r.check_out_at and r.early_minutes > 0:
                    st = "EARLY"
                elif not r.check_out_at and d < today:
                    st = "NO_OUT"
                else:
                    st = "PRESENT"
            elif d > today:
                st = "UPCOMING"           # the future: only leave or a holiday already excused shows (above)
            elif not working:
                st = "OFF"
            elif d == today:
                st = "NOT_YET"
            elif started is None or d < started:
                st = "NOT_RECORDED"
            else:
                st = "ABSENT"
            base["status"] = st
            base["weekday"] = d.strftime("%a")
            base["leave_note"] = (("Half day off: morning" if r.half_off == "AM" else "Half day off: afternoon") if r is not None and r.half_off else "") + \
                ((" · " if r is not None and r.half_off and r.short_from else "") + (f"Short leave {r.short_from:%H:%M}–{r.short_to:%H:%M}" if r is not None and r.short_from and r.short_to else "")) or None
            out.append(base)
            d += timedelta(days=1)
        return out

    # ------------------------------------------------------------------ marking present in bulk
    BULK_MAX_DAYS = 62

    def _can_fill(self, emp: Employee, t: Timing, row: StaffAttendance | None, day: date, moment: datetime) -> str | None:
        """Why this day must NOT be marked present (None = it may be). Only an EMPTY working day of a current member of
        staff, up to now, is ever filled: a day with an arrival, an excuse (leave, holiday, official duty) or any other
        record is left exactly as it is."""
        today = moment.date()
        if day > today:
            return "future"
        if emp.status not in ACTIVE or (emp.hire_date and day < emp.hire_date) or (getattr(emp, "left_on", None) and day > emp.left_on):
            return "not_employed"
        working = row.is_working_day if row is not None else day.weekday() in t.days
        if not working:
            return "off"
        if row is not None and (row.check_in_at or row.excused):
            return "recorded"
        if day == today and moment.time() < t.times(day)[0]:
            return "not_started"        # cannot be present before the day has started
        return None

    async def _fill_present(self, emp: Employee, t: Timing, row: StaffAttendance | None, day: date, moment: datetime, actor_id: uuid.UUID) -> StaffAttendance:
        if row is None:
            row = await self._new_row(emp, day)
        tin = row.expected_in or t.times(day)[0]
        tout = row.expected_out or t.times(day)[1]
        row.check_in_at, row.in_marked_by = at_local(day, tin).astimezone(timezone.utc), actor_id
        # Today: the leaving time is only filled once the day is over, so nobody is marked as having left in the future.
        if day < moment.date() or moment.time() >= tout:
            row.check_out_at, row.out_marked_by = at_local(day, tout).astimezone(timezone.utc), actor_id
        row.source = "BULK"
        row.note = row.note or "Marked present by the office (all at once)"
        self._recompute(row)
        return row

    async def present_day(self, day: date, employee_ids: list[uuid.UUID] | None, *, dry_run: bool, actor_id: uuid.UUID) -> dict:
        """Mark everyone (or the chosen people) present for one day at their own timing. Only empty working days are filled;
        anyone already marked, excused, off that day or not on the staff is left alone. dry_run only counts."""
        moment = now_local()
        stmt = select(Employee).where(Employee.status.in_(ACTIVE)).order_by(Employee.first_name, Employee.last_name)
        if employee_ids:
            stmt = stmt.where(Employee.id.in_(employee_ids))
        emps = (await self.session.execute(stmt)).scalars().all()
        timing = await self.timings_for(emps)
        rows = {r.employee_id: r for r in (await self.session.execute(select(StaffAttendance).where(
            StaffAttendance.work_date == day, StaffAttendance.employee_id.in_([e.id for e in emps] or [uuid.uuid4()])))).scalars()}
        if day > moment.date():
            raise BusinessRuleViolationError("You cannot mark a day in the future.")
        marked, skipped = [], {}
        for e in emps:
            why = self._can_fill(e, timing[e.id], rows.get(e.id), day, moment)
            if why:
                skipped[why] = skipped.get(why, 0) + 1
                continue
            marked.append(f"{e.first_name} {e.last_name}")
            if not dry_run:
                await self._fill_present(e, timing[e.id], rows.get(e.id), day, moment, actor_id)
        if not dry_run and marked:
            await self.session.flush()
            await self.audit.log(actor_user_id=actor_id, action="timekeeping.present_all", entity_type="staff_attendance", entity_id=None,
                                 metadata={"day": str(day), "marked": len(marked), "names": marked[:100], "skipped": skipped})
        return {"day": day, "dry_run": dry_run, "marked": len(marked), "names": marked, "skipped": skipped}

    async def present_range(self, employee_id: uuid.UUID, first: date, last: date, *, dry_run: bool, actor_id: uuid.UUID) -> dict:
        """Mark one person present on every EMPTY working day from `first` to `last` (at most 62 days, nothing in the future)."""
        emp = await self._employee(employee_id)
        if last < first:
            first, last = last, first
        moment = now_local()
        if first > moment.date():
            raise BusinessRuleViolationError("You cannot mark days in the future.")
        last = min(last, moment.date())
        if (last - first).days + 1 > self.BULK_MAX_DAYS:
            raise BusinessRuleViolationError(f"Choose at most {self.BULK_MAX_DAYS} days at a time.")
        t = (await self.timings_for([emp]))[emp.id]
        rows = {r.work_date: r for r in (await self.session.execute(select(StaffAttendance).where(
            StaffAttendance.employee_id == emp.id, StaffAttendance.work_date >= first, StaffAttendance.work_date <= last))).scalars()}
        days, skipped, d = [], {}, first
        while d <= last:
            why = self._can_fill(emp, t, rows.get(d), d, moment)
            if why:
                skipped[why] = skipped.get(why, 0) + 1
            else:
                days.append(d)
                if not dry_run:
                    await self._fill_present(emp, t, rows.get(d), d, moment, actor_id)
            d += timedelta(days=1)
        if not dry_run and days:
            await self.session.flush()
            await self.audit.log(actor_user_id=actor_id, action="timekeeping.present_range", entity_type="staff_attendance", entity_id=emp.id,
                                 metadata={"employee": emp.employee_code, "from": str(first), "to": str(last), "days": [str(x) for x in days], "skipped": skipped})
        return {"employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}", "first_day": first, "last_day": last, "dry_run": dry_run,
                "marked": len(days), "days": [x.isoformat() for x in days], "skipped": skipped}
