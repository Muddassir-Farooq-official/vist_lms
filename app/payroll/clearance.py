"""Pay clearance: is a person clear to be paid for a month?

Settings -> Pay clearance (policy keys pay_clearance_*; everything is off until `pay_clearance_on` is 1). For one person and
one month it lists what is still open:

  * TASKS      (everyone)  tasks given to them, due on or before the last day of the month, still PENDING or ACCEPTED.
                           A task waiting for the assigner to confirm counts as done; a rejected or cancelled one is not theirs.
  * ATTENDANCE (teachers)  classes dated in the month whose marking window has closed with no attendance taken and no
                           correction request waiting. The class belongs to the teacher of the section, unless a substitute
                           was arranged for it: then to the substitute (once confirmed), never to the teacher on leave.
                           Sections whose attendance is locked are finished business (same rule as the office's "needs attention").
  * TOPICS     (teachers)  classes held in the month (dated on or before today, not cancelled) with no topic.
  * RESULTS    (teachers)  their sections whose term ended at least the grace days before the end of the month (and before
                           today) but within the look-back (default 120 days, so results from before the portal never count),
                           with students, whose marks are not yet submitted for approval. Ongoing and future terms are never
                           counted, and a recent result counts against every month until it is submitted.

An administrator can excuse a person for a month (PayClearanceExcuse, with a reason). Payroll uses `apply_to_payslip`: a person
who is not clear (and not excused) has their payslip held with the reason (clearance_hold), and the hold comes off by itself
once they are clear. Holds the accounts office put on by hand are never touched.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.academics.models import ClassSession, ClassSessionStatus, CourseOffering, Enrollment, EnrollmentStatus, ResultSheet, ResultSheetStatus
from app.core.clock import institute_now, institute_today
from app.core.config import settings
from app.employees.models import Employee
from app.payroll import rules

DONE_SHEETS = (ResultSheetStatus.SUBMITTED, ResultSheetStatus.APPROVED, ResultSheetStatus.PUBLISHED)


def is_on() -> bool:
    return bool(int(settings.pay_clearance_on or 0))


def month_label(month: date) -> str:
    return month.strftime("%B %Y")


class ClearanceService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ who is a teacher
    async def _teacher_ids(self, employees: list[Employee]) -> set:
        from app.payroll.service import PayrollService

        return await PayrollService(self.session)._teachers(employees)

    # ------------------------------------------------------------------ excuses
    async def excuse_for(self, employee_id: uuid.UUID, month: date):
        from app.payroll.models import PayClearanceExcuse

        return (await self.session.execute(select(PayClearanceExcuse).where(
            PayClearanceExcuse.employee_id == employee_id, PayClearanceExcuse.month == rules.month_start(month),
            PayClearanceExcuse.withdrawn_at.is_(None)).order_by(PayClearanceExcuse.created_at.desc()))).scalars().first()

    # ------------------------------------------------------------------ the checks
    async def _tasks(self, emp: Employee, end: date) -> list[dict]:
        from app.tasks.models import OPEN_STATUSES, Task

        if emp.user_id is None:
            return []
        cutoff = datetime.combine(end + timedelta(days=1), time(0), tzinfo=institute_now().tzinfo)
        rows = (await self.session.execute(select(Task).where(Task.assignee_user_id == emp.user_id, Task.status.in_(OPEN_STATUSES),
                                                              Task.deadline < cutoff).order_by(Task.deadline))).scalars().all()
        return [{"what": f"TASK-{t.serial_no:05d} {t.title}", "when": t.deadline.astimezone(institute_now().tzinfo).date()} for t in rows]

    async def _my_sessions(self, emp: Employee, start: date, end: date) -> list[tuple[ClassSession, CourseOffering]]:
        """The month's classes this teacher answers for: their sections' classes, minus those a substitute was arranged for,
        plus the classes they covered as a confirmed substitute."""
        from app.substitutes.models import ClassSubstitute

        rows = (await self.session.execute(
            select(ClassSession, CourseOffering, ClassSubstitute)
            .join(CourseOffering, CourseOffering.id == ClassSession.course_offering_id)
            .outerjoin(ClassSubstitute, (ClassSubstitute.class_session_id == ClassSession.id) & (ClassSubstitute.status != "CANCELLED"))
            .where(ClassSession.session_date >= start, ClassSession.session_date <= end, ClassSession.status == ClassSessionStatus.SCHEDULED,
                   or_(CourseOffering.assigned_teacher_id == emp.id, ClassSubstitute.substitute_employee_id == emp.id))
            .order_by(ClassSession.session_date, ClassSession.start_time))).all()
        out = []
        for cs, off, sub in rows:
            if sub is not None:
                if sub.substitute_employee_id == emp.id and sub.status == "CONFIRMED":
                    out.append((cs, off))
                continue                      # covered by someone else (or not yet arranged): not the absent teacher's
            out.append((cs, off))
        return out

    async def _attendance(self, sessions, now: datetime) -> list[dict]:
        from app.attendance.models import AttendanceCorrectionRequest

        window = timedelta(minutes=settings.attendance_marking_window_minutes)
        naive_now = now.replace(tzinfo=None)
        due = [(cs, off) for cs, off in sessions if cs.attendance_taken_at is None and off.attendance_locked_at is None
               and datetime.combine(cs.session_date, cs.start_time) + window < naive_now]
        if not due:
            return []
        asked = set((await self.session.execute(select(AttendanceCorrectionRequest.class_session_id).where(
            AttendanceCorrectionRequest.class_session_id.in_([cs.id for cs, _ in due]), AttendanceCorrectionRequest.status == "PENDING"))).scalars())
        due = [(cs, off) for cs, off in due if cs.id not in asked]
        from app.school.service import school_mode

        if school_mode():                              # school classes use the daily roll call instead
            from app.school.daily import is_school_subject

            due = [(cs, off) for cs, off in due if not await is_school_subject(self.session, off.id)]
        codes = await self._codes({off.id for _, off in due})
        return [{"what": f"{codes.get(off.id, 'Class')} {cs.session_date:%a %d %b} {cs.start_time:%H:%M}", "when": cs.session_date} for cs, off in due]

    async def _topics(self, sessions, today: date) -> list[dict]:
        due = [(cs, off) for cs, off in sessions if cs.session_date <= today and not (cs.title or "").strip()]
        codes = await self._codes({off.id for _, off in due})
        return [{"what": f"{codes.get(off.id, 'Class')} {cs.session_date:%a %d %b}", "when": cs.session_date} for cs, off in due]

    async def _results(self, emp: Employee, end: date, today: date) -> list[dict]:
        grace = timedelta(days=int(settings.pay_clearance_results_grace_days or 0))
        last_end = min(end, today) - grace            # a term must have ended on or before this day
        oldest = end - timedelta(days=int(settings.pay_clearance_results_lookback_days or 120))   # older terms are history
        offs = (await self.session.execute(select(CourseOffering).where(
            CourseOffering.assigned_teacher_id == emp.id, CourseOffering.term_end_date.is_not(None),
            CourseOffering.term_end_date <= last_end, CourseOffering.term_end_date >= oldest))).scalars().all()
        if not offs:
            return []
        ids = [o.id for o in offs]
        done = set((await self.session.execute(select(ResultSheet.course_offering_id).where(
            ResultSheet.course_offering_id.in_(ids), ResultSheet.status.in_(DONE_SHEETS)))).scalars())
        with_students = set((await self.session.execute(select(Enrollment.course_offering_id).where(
            Enrollment.course_offering_id.in_(ids), Enrollment.status != EnrollmentStatus.WITHDRAWN).group_by(Enrollment.course_offering_id))).scalars())
        codes = await self._codes(set(ids))
        return [{"what": f"{codes.get(o.id, 'Course')} ({o.term_label}), term ended {o.term_end_date:%d %b %Y}",
                 "when": o.term_end_date + grace} for o in offs if o.id not in done and o.id in with_students]

    async def _codes(self, offering_ids: set) -> dict:
        if not offering_ids:
            return {}
        from app.academics.models import Course

        rows = (await self.session.execute(select(CourseOffering.id, Course.code, CourseOffering.section_label)
                                           .join(Course, Course.id == CourseOffering.course_id).where(CourseOffering.id.in_(offering_ids)))).all()
        return {i: code + (f" ({sec})" if sec and sec != "A" else "") for i, code, sec in rows}

    # ------------------------------------------------------------------ one person
    async def check(self, emp: Employee, month: date, *, teacher: bool | None = None, now: datetime | None = None) -> dict:
        """What is still open for `emp` for `month`, as of now. {clear, excused, items: [{key, label, count, list}]}"""
        month = rules.month_start(month)
        start, end = month, rules.month_end(month)
        # Someone who left counts only up to their last day: classes still on their name after it are not theirs
        # (they were paid only for the days they worked, and those days are all that can hold their last salary).
        left_on = getattr(emp, "left_on", None)
        if left_on is not None and left_on < end:
            end = left_on
        now = now or institute_now()
        today = now.date()
        hired = getattr(emp, "hire_date", None)
        if hired is not None and hired > end:                  # not working here yet that month: nothing can hold it
            return {"month": month, "month_label": month_label(month), "teacher": bool(teacher), "clear": True, "excused": None, "items": []}
        if hired is not None and hired > start:                # joined during the month: counted from their first day
            start = hired
        if left_on is not None and left_on < start:
            return {"month": month, "month_label": month_label(month), "teacher": bool(teacher), "clear": True, "excused": None,
                    "items": [], "left_on": left_on}
        # Resigned in this month without the notice period (or simply stopped coming, recorded as a resignation with no
        # notice): payroll does not pay the month's worked days at all (app/payroll/service.py, NOTICE), so there is no
        # salary for clearance to hold. They are shown as "Not paid" instead of "Not clear", and their payslip is never held.
        if left_on is not None and left_on >= start:
            short = rules.notice_short(getattr(emp, "leaving_type", None), getattr(emp, "notice_given_on", None), left_on,
                                       int(settings.payroll_notice_days))
            if short:
                return {"month": month, "month_label": month_label(month), "teacher": bool(teacher), "clear": True, "excused": None,
                        "items": [], "left_on": left_on,
                        "not_paid": {"short": short, "notice_given_on": getattr(emp, "notice_given_on", None),
                                     "notice_days": int(settings.payroll_notice_days)}}
        if teacher is None:
            teacher = emp.id in await self._teacher_ids([emp])
        items = []

        def add(key: str, one: str, many: str, rows: list[dict]) -> None:
            if rows:
                items.append({"key": key, "label": (one if len(rows) == 1 else many.format(n=len(rows))), "count": len(rows),
                              "list": [r["what"] for r in rows[:30]]})

        if int(settings.pay_clearance_tasks or 0):
            add("TASKS", "1 task not completed", "{n} tasks not completed", await self._tasks(emp, end))
        if teacher:
            sessions = None
            if int(settings.pay_clearance_class_attendance or 0) or int(settings.pay_clearance_lesson_topics or 0):
                sessions = await self._my_sessions(emp, start, min(end, today))
            if int(settings.pay_clearance_class_attendance or 0):
                add("ATTENDANCE", "1 class without attendance", "{n} classes without attendance", await self._attendance(sessions, now))
            if int(settings.pay_clearance_lesson_topics or 0):
                add("TOPICS", "1 class without a lesson topic", "{n} classes without a lesson topic", await self._topics(sessions, today))
            if int(settings.pay_clearance_results or 0):
                add("RESULTS", "1 result not submitted", "{n} results not submitted", await self._results(emp, end, today))
        ex = await self.excuse_for(emp.id, month)
        return {"month": month, "month_label": month_label(month), "teacher": teacher, "clear": not items,
                "excused": ({"id": ex.id, "reason": ex.reason, "at": ex.created_at} if ex else None), "items": items,
                "left_on": left_on if left_on is not None and left_on <= rules.month_end(month) else None}

    @staticmethod
    def reason(result: dict) -> str:
        return ("Not clear: " + ", ".join(i["label"] for i in result["items"]))[:200]

    async def apply_to_payslip(self, slip, emp: Employee, month: date, *, teacher: bool | None = None) -> str | None:
        """Hold (or release) a payslip for pay clearance. Hand-made holds are left alone. Returns "HELD" when it has just been
        held (so the person can be told), "RELEASED" when the hold just came off, else None."""
        if not is_on():
            if slip.clearance_hold:                    # turned off since: let the hold go
                slip.held, slip.held_reason, slip.clearance_hold = False, None, False
                return "RELEASED"
            return None
        result = await self.check(emp, month, teacher=teacher)
        blocked = not result["clear"] and not result["excused"]
        if blocked and (not slip.held or slip.clearance_hold):
            was = slip.clearance_hold
            slip.held, slip.held_reason, slip.clearance_hold = True, self.reason(result), True
            if not was:
                await self._tell(emp, month, result)
                return "HELD"
        elif not blocked and slip.clearance_hold:
            slip.held, slip.held_reason, slip.clearance_hold = False, None, False
            return "RELEASED"
        return None

    async def _tell(self, emp: Employee, month: date, result: dict) -> None:
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification

        if emp.user_id:
            await create_notification(self.session, user_id=emp.user_id, category=NotificationCategory.PAYROLL,
                                      title=f"Your salary for {month_label(month)} is held",
                                      message="It will be paid once you complete: " + "; ".join(i["label"] for i in result["items"]) + ".")

    # ------------------------------------------------------------------ everyone, for the accounts office
    async def report(self, month: date) -> dict:
        from app.payroll.service import PayrollService

        month = rules.month_start(month)
        people, _sal = await PayrollService(self.session)._eligible(month)
        emps = [e for e, _t in people]
        teachers = await self._teacher_ids(emps)
        rows = []
        for e, title in people:
            r = await self.check(e, month, teacher=e.id in teachers)
            status = "NOT_PAID" if r.get("not_paid") else "CLEAR" if r["clear"] else ("EXCUSED" if r["excused"] else "NOT_CLEAR")
            rows.append({"employee_id": e.id, "name": f"{e.first_name} {e.last_name}", "employee_code": e.employee_code, "job_title": title,
                         "teacher": r["teacher"], "status": status, "items": r["items"], "excused": r["excused"],
                         "left_on": r.get("left_on"), "not_paid": r.get("not_paid")})
        order = {"NOT_CLEAR": 0, "EXCUSED": 1, "NOT_PAID": 2, "CLEAR": 3}
        rows.sort(key=lambda x: (order[x["status"]], x["name"]))
        return {"on": is_on(), "month": month, "month_label": month_label(month), "people": rows,
                "counts": {k: sum(1 for x in rows if x["status"] == k) for k in order}}

    # ------------------------------------------------------------------ the person themselves
    async def mine(self, user_id: uuid.UUID) -> dict | None:
        from app.payroll.models import Payslip, PayrollRun, PayrollStatus

        emp = (await self.session.execute(select(Employee).where(Employee.user_id == user_id))).scalars().first()
        if emp is None:
            return None
        today = institute_today()
        out = {"on": is_on(), "warn_from_day": int(settings.pay_clearance_warn_from_day or 20), "show": False, "current": None, "held": []}
        if not out["on"]:
            return out
        cur = await self.check(emp, today)
        out["current"] = cur
        held = (await self.session.execute(select(Payslip, PayrollRun).join(PayrollRun, PayrollRun.id == Payslip.run_id).where(
            Payslip.employee_id == emp.id, Payslip.clearance_hold.is_(True), Payslip.held.is_(True), Payslip.released_on.is_(None),
            PayrollRun.status != PayrollStatus.CANCELLED).order_by(PayrollRun.month))).all()
        for slip, run in held:
            r = await self.check(emp, run.month, teacher=cur["teacher"])
            out["held"].append({"month": run.month, "month_label": month_label(run.month), "reason": slip.held_reason,
                                "items": r["items"], "now_clear": r["clear"] or bool(r["excused"])})
        # Last month, while its payroll is not made yet (the 1st until the accounts office runs it): this is when it matters
        # most, so it is shown every day, whatever the warn-from day.
        out["previous"] = None
        prev = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        made = (await self.session.execute(select(PayrollRun.id).where(PayrollRun.month == prev, PayrollRun.status != PayrollStatus.CANCELLED)
                                           .limit(1))).scalar_one_or_none()
        if made is None:
            p = await self.check(emp, prev, teacher=cur["teacher"])
            if p["items"] and not p["excused"]:
                out["previous"] = p
        out["show"] = bool(out["held"]) or bool(out["previous"]) or (bool(cur["items"]) and not cur["excused"] and today.day >= out["warn_from_day"])
        return out


class ExcuseService:
    """Administrator-only: excuse a person from pay clearance for a month, or withdraw the excuse."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def _sync_draft(self, emp: Employee, month: date) -> None:
        """A draft payroll for that month follows the change at once (approved / paid ones keep their slip; the accounts
        office releases a held one from there)."""
        from app.payroll.models import Payslip, PayrollRun, PayrollStatus
        from app.payroll.service import PayrollService

        row = (await self.session.execute(select(Payslip, PayrollRun).join(PayrollRun, PayrollRun.id == Payslip.run_id).where(
            Payslip.employee_id == emp.id, PayrollRun.month == month, PayrollRun.status == PayrollStatus.DRAFT))).first()
        if row is not None:
            slip, run = row
            await ClearanceService(self.session).apply_to_payslip(slip, emp, month)
            await self.session.flush()
            await PayrollService(self.session)._totals(run)

    async def excuse(self, *, employee_id: uuid.UUID, month: date, reason: str, admin_id: uuid.UUID):
        from app.audit.service import AuditService
        from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification
        from app.payroll.models import PayClearanceExcuse

        emp = await self.session.get(Employee, employee_id)
        if emp is None:
            raise ResourceNotFoundError("Employee not found.")
        month = rules.month_start(month)
        reason = " ".join((reason or "").split())
        if len(reason) < 5:
            raise BusinessRuleViolationError("Say why they are excused (at least a few words). It is kept in the history.")
        if await ClearanceService(self.session).excuse_for(emp.id, month):
            raise BusinessRuleViolationError(f"{emp.first_name} {emp.last_name} is already excused for {month_label(month)}.")
        ex = PayClearanceExcuse(employee_id=emp.id, month=month, reason=reason[:300], excused_by=admin_id)
        self.session.add(ex)
        await self.session.flush()
        await AuditService(self.session).log(actor_user_id=admin_id, action="payroll.clearance_excused", entity_type="employee", entity_id=emp.id,
                                             metadata={"month": str(month), "reason": reason[:300]})
        await self._sync_draft(emp, month)
        if emp.user_id:
            await create_notification(self.session, user_id=emp.user_id, category=NotificationCategory.PAYROLL,
                                      title=f"Salary for {month_label(month)}: not held",
                                      message="The administration excused what was still open for that month, so your salary is not held for it.")
        return ex

    async def withdraw(self, excuse_id: uuid.UUID, *, admin_id: uuid.UUID) -> None:
        from datetime import timezone

        from app.audit.service import AuditService
        from app.core.exceptions import ResourceNotFoundError
        from app.payroll.models import PayClearanceExcuse

        ex = await self.session.get(PayClearanceExcuse, excuse_id)
        if ex is None or ex.withdrawn_at is not None:
            raise ResourceNotFoundError("That excuse is not in force.")
        ex.withdrawn_at, ex.withdrawn_by = datetime.now(timezone.utc), admin_id
        await self.session.flush()
        await AuditService(self.session).log(actor_user_id=admin_id, action="payroll.clearance_excuse_withdrawn", entity_type="employee",
                                             entity_id=ex.employee_id, metadata={"month": str(ex.month)})
        emp = await self.session.get(Employee, ex.employee_id)
        if emp is not None:
            await self._sync_draft(emp, ex.month)

    async def history(self, month: date) -> list[dict]:
        from app.auth.models import User
        from app.payroll.models import PayClearanceExcuse

        rows = (await self.session.execute(select(PayClearanceExcuse, Employee, User).join(Employee, Employee.id == PayClearanceExcuse.employee_id)
                                           .outerjoin(User, User.id == PayClearanceExcuse.excused_by)
                                           .where(PayClearanceExcuse.month == rules.month_start(month)).order_by(PayClearanceExcuse.created_at.desc()))).all()
        return [{"id": x.id, "employee": f"{e.first_name} {e.last_name}", "employee_code": e.employee_code, "reason": x.reason,
                 "by": u.username if u is not None else None,
                 "at": x.created_at, "withdrawn_at": x.withdrawn_at} for x, e, u in rows]


async def count_open(session: AsyncSession, emp: Employee, month: date) -> int:
    """How many things keep `emp` from being clear for `month` (0 = clear or excused)."""
    r = await ClearanceService(session).check(emp, month)
    return 0 if r["clear"] or r["excused"] else sum(i["count"] for i in r["items"])


__all__ = ["ClearanceService", "count_open", "is_on"]
