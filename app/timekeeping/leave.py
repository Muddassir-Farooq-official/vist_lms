"""Staff leave applications.

  A member of staff applies (casual, sick or unpaid) from My payslips -> Leave; every administrator is told.
  An administrator approves or refuses it (Staff attendance -> Leave requests).

Approving marks each day of the leave as excused in staff attendance ("Casual leave: <reason>" ...), so:
  * the person is not counted absent or late on those days;
  * a teacher's classes on those days show in Attendance -> Teachers as needing a cover;
  * payroll:  CASUAL  uses that month's casual-leave allowance (Settings -> Payroll), so fewer other absences are forgiven;
              SICK    is paid, up to the yearly sick-leave allowance (Settings -> Payroll);
              UNPAID  is deducted at basic / working days, as "Unpaid leave (approved)".
Leave is counted in working days of the person's own timing (their days off are not counted).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.config import settings
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError
from app.payroll import rules

KINDS = {"CASUAL": "Casual leave", "SICK": "Sick leave", "UNPAID": "Unpaid leave", "SHORT": "Short leave"}
PARTS = {"AM": "half day, morning", "PM": "half day, afternoon"}
MAX_SHORT = 120                                       # one short leave is at most 2 hours


def _weight(r) -> float:
    """How much of each day one application counts: a half day 0.5, short leave nothing (it is not a day of leave)."""
    return 0.0 if r.kind == "SHORT" else (0.5 if r.part in PARTS else 1.0)


def _num(x) -> str:
    return f"{float(x):g}"


def describe(r) -> str:
    """e.g. "Casual leave, 12 Dec (half day, morning)" / "Short leave, 12 Dec 09:00–10:30" / "Unpaid leave, 12 Dec to 14 Dec"."""
    if r.kind == "SHORT":
        return f"Short leave, {r.first_day:%d %b} {r.short_from:%H:%M}–{r.short_to:%H:%M}"
    if r.part in PARTS:
        return f"{KINDS[r.kind]}, {r.first_day:%d %b} ({PARTS[r.part]})"
    return f"{KINDS[r.kind]}, {r.first_day:%d %b} to {r.last_day:%d %b}"


def short_minutes(a, b) -> int:
    return (b.hour * 60 + b.minute) - (a.hour * 60 + a.minute)
NOTE_TYPES = {"application/pdf", "image/jpeg", "image/png", "image/webp"}       # a medical note: a PDF or a photo
NOTE_HELP = "a PDF or a photo (JPG, PNG)"


def _check_note(note: tuple[str, bytes, str | None] | None) -> None:
    """A medical note must be a real PDF or photo, at most 15 MB (the same checks as application attachments)."""
    from app.core.storage import FileTooLargeError, UnsupportedFileTypeError, validate_attachment

    if note is None:
        return
    name, content, ctype = note
    from pathlib import Path

    suffix = Path(name or "").suffix.lower()
    if ctype not in NOTE_TYPES and suffix not in (".pdf", ".jpg", ".jpeg", ".png", ".webp"):
        raise BusinessRuleViolationError(f"Attach the medical note as {NOTE_HELP}.")
    try:
        content_type, _ext = validate_attachment(content=content, original_filename=name, declared_content_type=ctype)
    except (UnsupportedFileTypeError, FileTooLargeError) as exc:
        raise BusinessRuleViolationError(f"Medical note: {exc}") from exc
    if content_type not in NOTE_TYPES:
        raise BusinessRuleViolationError(f"Attach the medical note as {NOTE_HELP}.")


def _overlap(first: date, last: date, a: date, b: date) -> tuple[date, date] | None:
    lo, hi = max(first, a), min(last, b)
    return (lo, hi) if lo <= hi else None


def _month_bounds(month: date) -> tuple[date, date]:
    start = month.replace(day=1)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt - timedelta(days=1)


class LeaveService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    async def _employee_for_user(self, user_id: uuid.UUID):
        from app.employees.models import Employee

        emp = (await self.session.execute(select(Employee).where(Employee.user_id == user_id))).scalars().first()
        if emp is None:
            raise BusinessRuleViolationError("Only members of staff can apply for leave.")
        return emp

    async def _working_days(self, emp, first: date, last: date) -> list[date]:
        from app.timekeeping.service import TimekeepingService

        t = (await TimekeepingService(self.session).timings_for([emp]))[emp.id]
        out, d = [], first
        while d <= last:
            if d.weekday() in t.days:
                out.append(d)
            d += timedelta(days=1)
        return out

    async def _approved_days(self, employee_id: uuid.UUID, kind: str, first: date, last: date, *, exclude: uuid.UUID | None = None) -> float:
        """Working days of approved leave of this kind that fall between first and last (a half day counts 0.5)."""
        from app.employees.models import Employee
        from app.timekeeping.models import LeaveRequest

        rows = (await self.session.execute(select(LeaveRequest).where(
            LeaveRequest.employee_id == employee_id, LeaveRequest.kind == kind, LeaveRequest.status == "APPROVED",
            LeaveRequest.first_day <= last, LeaveRequest.last_day >= first))).scalars().all()
        if not rows:
            return 0
        emp = await self.session.get(Employee, employee_id)
        total = 0.0
        for r in rows:
            if exclude is not None and r.id == exclude:
                continue
            ov = _overlap(first, last, r.first_day, r.last_day)
            if ov:
                total += _weight(r) * len(await self._working_days(emp, *ov))
        return int(total) if total == int(total) else total

    async def _teacher(self, emp) -> bool:
        from app.auth.permissions import Roles
        from app.employees.models import JobRole

        jr = await self.session.get(JobRole, emp.job_role_id) if emp.job_role_id else None
        return jr is not None and jr.default_role_code == Roles.TEACHER

    async def balances(self, emp, on: date) -> dict:
        """Casual leave left this month and sick leave left this year (approved applications only)."""
        m0, m1 = _month_bounds(on)
        casual_allowed = int(settings.payroll_casual_leaves_teacher if await self._teacher(emp) else settings.payroll_casual_leaves_staff)
        sick_allowed = int(settings.payroll_sick_leaves_per_year)
        casual_used = await self._approved_days(emp.id, "CASUAL", m0, m1)
        until = rules.probation_end(emp.hire_date, int(settings.payroll_probation_months))
        on_probation = until is not None and on < until
        if on_probation:
            casual_allowed = 0                              # no casual leave during probation
        sick_used = await self._approved_days(emp.id, "SICK", date(on.year, 1, 1), date(on.year, 12, 31))
        return {"casual_allowed_month": casual_allowed, "casual_used_month": casual_used, "casual_left_month": max(0, casual_allowed - casual_used),
                "sick_allowed_year": sick_allowed, "sick_used_year": sick_used, "sick_left_year": max(0, sick_allowed - sick_used),
                "probation_until": until if on_probation else None,
                "short_free_month": int(settings.payroll_short_leave_minutes), "short_used_month": await self.short_used(emp.id, on)}

    async def short_used(self, employee_id: uuid.UUID, month: date, *, exclude: uuid.UUID | None = None) -> int:
        """Minutes of approved short leave in the month that were within the free minutes (and so excused)."""
        from app.timekeeping.models import LeaveRequest

        m0, m1 = _month_bounds(month)
        rows = (await self.session.execute(select(LeaveRequest).where(
            LeaveRequest.employee_id == employee_id, LeaveRequest.kind == "SHORT", LeaveRequest.status == "APPROVED",
            LeaveRequest.first_day >= m0, LeaveRequest.first_day <= m1, LeaveRequest.part.is_(None)))).scalars().all()
        return sum(short_minutes(r.short_from, r.short_to) for r in rows if r.id != exclude)

    async def _check_allowance(self, emp, kind: str, first: date, last: date, *, exclude: uuid.UUID | None = None, weight: float = 1.0) -> None:
        if kind == "CASUAL":
            until = rules.probation_end(emp.hire_date, int(settings.payroll_probation_months))
            if until is not None and first < until:
                raise BusinessRuleViolationError(
                    f"No casual leave during probation (until {until:%d %B %Y}). Apply for unpaid leave instead (or sick leave if you were ill).")
            allowed = int(settings.payroll_casual_leaves_teacher if await self._teacher(emp) else settings.payroll_casual_leaves_staff)
            month = first.replace(day=1)
            while month <= last:
                m0, m1 = _month_bounds(month)
                ov = _overlap(first, last, m0, m1)
                asked = weight * len(await self._working_days(emp, *ov)) if ov else 0
                used = await self._approved_days(emp.id, "CASUAL", m0, m1, exclude=exclude)
                if used + asked > allowed:
                    raise BusinessRuleViolationError(
                        f"Casual leave in {m0:%B %Y}: {allowed} day(s) allowed, {_num(used)} already approved, {_num(asked)} asked. "
                        "Apply for the extra days as unpaid leave (or sick leave if you were ill).")
                month = m1 + timedelta(days=1)
        elif kind == "SICK":
            for year in range(first.year, last.year + 1):
                y0, y1 = date(year, 1, 1), date(year, 12, 31)
                ov = _overlap(first, last, y0, y1)
                asked = weight * len(await self._working_days(emp, *ov)) if ov else 0
                used = await self._approved_days(emp.id, "SICK", y0, y1, exclude=exclude)
                if used + asked > int(settings.payroll_sick_leaves_per_year):
                    raise BusinessRuleViolationError(
                        f"Sick leave in {year}: {int(settings.payroll_sick_leaves_per_year)} day(s) a year, {_num(used)} already approved, {_num(asked)} asked. "
                        "The extra days can be approved as unpaid leave.")

    # ------------------------------------------------------------------ applying
    async def _new_request(self, emp, *, kind: str, first: date, last: date, reason: str, part: str | None, short_from, short_to,
                           by: uuid.UUID, note=None, office: bool = False):
        """Check an application (or leave the office records) and add it, still REQUESTED. Returns (request, working days)."""
        from app.core.clock import institute_today
        from app.timekeeping.models import LeaveRequest

        kind, part = (kind or "").upper(), (part or "").upper() or None
        if kind not in KINDS:
            raise BusinessRuleViolationError("Choose casual, sick, unpaid or short leave.")
        if part == "FULL":
            part = None
        if kind == "SHORT":
            if short_from is None or short_to is None:
                raise BusinessRuleViolationError("Short leave needs the time it starts and ends (e.g. 09:00 to 10:30).")
            mins = short_minutes(short_from, short_to)
            if not 0 < mins <= MAX_SHORT:
                raise BusinessRuleViolationError(f"Short leave is up to {MAX_SHORT // 60} hours, and must end after it starts.")
            if not office and first < institute_today():
                raise BusinessRuleViolationError("Apply for short leave in advance (today or later). For a day already past, ask the office.")
            last, part = first, None
        else:
            short_from = short_to = None
            if part is not None:
                if part not in PARTS:
                    raise BusinessRuleViolationError("Choose the morning or the afternoon for a half day.")
                if kind not in ("CASUAL", "UNPAID"):
                    raise BusinessRuleViolationError("A half day is casual or unpaid leave.")
                last = first
        if last < first:
            raise BusinessRuleViolationError("The last day is before the first day.")
        if (last - first).days > 90:
            raise BusinessRuleViolationError("Apply for at most 90 days at a time.")
        if len((reason or "").strip()) < 5:
            raise BusinessRuleViolationError("Write the reason (a few words).")
        if kind == "SICK" and note is None and not office:
            raise BusinessRuleViolationError(f"Sick leave needs a medical note: attach {NOTE_HELP}.")
        _check_note(note)
        if not office and first < institute_today() - timedelta(days=30):
            raise BusinessRuleViolationError("Leave can be applied for at most 30 days after it was taken. Ask the office to excuse older days.")
        days = await self._working_days(emp, first, last)
        if not days:
            raise BusinessRuleViolationError("Those are all days off: no leave is needed." if office else "Those are all your days off: no leave is needed.")
        clash = (await self.session.execute(select(LeaveRequest).where(
            LeaveRequest.employee_id == emp.id, LeaveRequest.status.in_(["REQUESTED", "APPROVED"]),
            LeaveRequest.first_day <= last, LeaveRequest.last_day >= first))).scalars().first()
        if clash is not None:
            raise BusinessRuleViolationError(f"{'There is already' if office else 'You already have'} leave {clash.status.lower()} then: {describe(clash)}.")
        if kind != "SHORT":
            await self._check_allowance(emp, kind, first, last, weight=0.5 if part else 1.0)
        r = LeaveRequest(employee_id=emp.id, kind=kind, first_day=first, last_day=last, days=len(days), reason=reason.strip()[:500],
                         status="REQUESTED", requested_by=by, part=part, short_from=short_from, short_to=short_to)
        self.session.add(r)
        await self.session.flush()
        if note is not None:
            await self._store_note(r, note)
        await self.audit.log(actor_user_id=by, action="leave.recorded" if office else "leave.requested", entity_type="leave_request", entity_id=r.id,
                             after={"kind": kind, "from": str(first), "to": str(last), "days": len(days), "part": part,
                                    "short": f"{short_from:%H:%M}-{short_to:%H:%M}" if short_from else None})
        return r, days

    async def _short_note(self, emp, r) -> str:
        if r.kind != "SHORT":
            return ""
        free, used = int(settings.payroll_short_leave_minutes), await self.short_used(emp.id, r.first_day, exclude=r.id)
        mins = short_minutes(r.short_from, r.short_to)
        return f" {mins} min; {used} of {free} free minutes already used this month" + (" (over: it would count as a late / early mark)." if used + mins > free else ".")

    async def record(self, *, employee_id: uuid.UUID, kind: str, first: date, last: date | None, reason: str, part: str | None,
                     short_from=None, short_to=None, actor_id: uuid.UUID) -> dict:
        """The office records leave for someone (on the day, or after): approved at once, with the same allowances."""
        from app.employees.models import Employee

        emp = await self.session.get(Employee, employee_id)
        if emp is None:
            raise ResourceNotFoundError("Employee not found.")
        r, _ = await self._new_request(emp, kind=kind, first=first, last=last or first, reason=reason, part=part, short_from=short_from,
                                       short_to=short_to, by=actor_id, office=True)
        return await self.decide(r.id, approve=True, note="Recorded by the office.", as_kind=None, actor_id=actor_id)

    async def apply(self, *, user_id: uuid.UUID, kind: str, first: date, last: date, reason: str,
                    note: tuple[str, bytes, str | None] | None = None, part: str | None = None, short_from=None, short_to=None) -> dict:
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification

        emp = await self._employee_for_user(user_id)
        r, days = await self._new_request(emp, kind=kind, first=first, last=last, reason=reason, part=part, short_from=short_from,
                                          short_to=short_to, by=user_id, note=note)
        kind, first, last = r.kind, r.first_day, r.last_day
        from app.approvals import rules
        from app.approvals.service import _users_with_permission
        from app.auth.permissions import Permissions

        what = f"{emp.first_name} {emp.last_name}: {describe(r)}" + (f" ({len(days)} day(s))." if r.kind != "SHORT" and not r.part else ".") + await self._short_note(emp, r)
        ctx = {"department": emp.department}
        res = await rules.effective(self.session, "STAFF_LEAVE", requester_id=user_id, ctx=ctx)
        if res.no_approval:                               # approval rule: no approval needed -> approved now
            await rules.log_no_approval(self.session, "STAFF_LEAVE", actor_id=user_id, entity_type="leave_request", entity_id=r.id, summary=what)
            return await self.decide(r.id, approve=True, note="No approval needed (approval rule).", as_kind=None, actor_id=user_id)
        if not res.default:
            await rules.tell_approvers(self.session, res, requester_id=user_id, ctx=ctx, title="Leave application", message=what)
            return self.out(r, emp)
        for uid in await _users_with_permission(self.session, Permissions.STAFF_ATTENDANCE_MANAGE, exclude=user_id):
            await create_notification(self.session, user_id=uid, category=NotificationCategory.GENERAL, title="Leave application",
                                      message=what, link="/dashboard/admin/staff-attendance#leave")
        return self.out(r, emp)

    async def _store_note(self, r, note: tuple[str, bytes, str | None]) -> None:
        from app.core.storage import save_attachment

        name, content, ctype = note
        key, display, content_type = save_attachment(entity_id=r.id, content=content, original_filename=name, declared_content_type=ctype,
                                                     folder="leave-notes")
        r.note_key, r.note_name, r.note_type = key, display, content_type

    async def note_file(self, request_id: uuid.UUID, *, user_id: uuid.UUID, can_manage: bool):
        """The medical note, for the applicant or the administration only."""
        from app.timekeeping.models import LeaveRequest

        r = await self.session.get(LeaveRequest, request_id)
        if r is None or not r.note_key:
            raise ResourceNotFoundError("No medical note.")
        if not can_manage:
            emp = await self._employee_for_user(user_id)
            if emp.id != r.employee_id:
                raise ResourceNotFoundError("No medical note.")
        return r

    async def cancel(self, request_id: uuid.UUID, *, user_id: uuid.UUID) -> dict:
        r = await self._get(request_id)
        emp = await self._employee_for_user(user_id)
        if r.employee_id != emp.id:
            raise ResourceNotFoundError("Leave application not found.")
        if r.status != "REQUESTED":
            raise BusinessRuleViolationError("Only an application still waiting for a decision can be withdrawn; ask the office about approved leave.")
        r.status = "CANCELLED"
        await self.audit.log(actor_user_id=user_id, action="leave.cancelled", entity_type="leave_request", entity_id=r.id)
        return self.out(r, emp)

    async def _get(self, request_id: uuid.UUID):
        from app.timekeeping.models import LeaveRequest

        r = (await self.session.execute(select(LeaveRequest).where(LeaveRequest.id == request_id).with_for_update())).scalar_one_or_none()
        if r is None:
            raise ResourceNotFoundError("Leave application not found.")
        return r

    # ------------------------------------------------------------------ deciding
    async def decide(self, request_id: uuid.UUID, *, approve: bool, note: str | None, as_kind: str | None, actor_id: uuid.UUID) -> dict:
        from app.employees.models import Employee
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification
        from app.timekeeping.service import TimekeepingService

        r = await self._get(request_id)
        if r.status != "REQUESTED":
            raise BusinessRuleViolationError(f"This application is already {r.status.lower()}.")
        emp = await self.session.get(Employee, r.employee_id)
        note = (note or "").strip()
        if not approve and len(note) < 5:
            raise BusinessRuleViolationError("Say why it is refused (the applicant sees this).")
        if approve:
            if as_kind:
                as_kind = as_kind.upper()
                if as_kind not in KINDS or as_kind == "SHORT" or r.kind == "SHORT":
                    raise BusinessRuleViolationError("Choose casual, sick or unpaid leave (short leave stays short leave).")
                if r.part in PARTS and as_kind not in ("CASUAL", "UNPAID"):
                    raise BusinessRuleViolationError("A half day is casual or unpaid leave.")
                if as_kind == "SICK" and not r.note_key:
                    raise BusinessRuleViolationError("Sick leave needs a medical note, and this application has none. Approve it as casual or unpaid.")
                if as_kind != r.kind:
                    note = (f"Approved as {KINDS[as_kind].lower()} (asked: {KINDS[r.kind].lower()}). " + note).strip()
                    r.kind = as_kind
            tk = TimekeepingService(self.session)
            if r.kind == "SHORT":
                free = int(settings.payroll_short_leave_minutes)
                over = await self.short_used(emp.id, r.first_day, exclude=r.id) + short_minutes(r.short_from, r.short_to) > free
                if over:                                    # approved, but beyond the free minutes the time counts late / early
                    r.part = "OVER"
                    note = (f"Over the {free} free minutes of short leave this month: counted as a late / early mark. " + note).strip()
                else:
                    r.part = None
                    await tk.part_day(emp.id, r.first_day, short=(r.short_from, r.short_to))
            elif r.part in PARTS:
                await self._check_allowance(emp, r.kind, r.first_day, r.last_day, exclude=r.id, weight=0.5)
                await tk.part_day(emp.id, r.first_day, half_off=r.part)
            else:
                await self._check_allowance(emp, r.kind, r.first_day, r.last_day, exclude=r.id)
                await tk.excuse_range(emp.id, r.first_day, r.last_day, f"{KINDS[r.kind]}: {r.reason}"[:200], actor_id=actor_id)
                await self._reset_off_days(emp, r.first_day, r.last_day)
            r.status = "APPROVED"
        else:
            r.status = "REJECTED"
        r.decided_by, r.decided_at, r.decision_note = actor_id, datetime.now(timezone.utc), note[:300] or None
        if approve and r.kind != "SHORT" and r.part not in PARTS:       # a whole day away: their classes need covers
            from app.substitutes.service import SubstituteService

            await SubstituteService(self.session).propose_for_leave(r)     # their classes: free teachers proposed; never raises
        await self.audit.log(actor_user_id=actor_id, action="leave.approved" if approve else "leave.rejected", entity_type="leave_request", entity_id=r.id,
                             after={"kind": r.kind, "from": str(r.first_day), "to": str(r.last_day), "days": r.days, "note": r.decision_note})
        if emp.user_id:
            await create_notification(self.session, user_id=emp.user_id, category=NotificationCategory.GENERAL,
                                      title="Leave approved" if approve else "Leave not approved",
                                      message=describe(r) + (f": {r.decision_note}" if r.decision_note else "."),
                                      link=await self._pay_page(emp.user_id))
        await self.session.flush()
        return self.out(r, emp)

    async def end_early(self, request_id: uuid.UUID, *, from_day: date, reason: str, actor_id: uuid.UUID) -> dict:
        """Approved leave cut short (back early, or approved by mistake): from `from_day` the days are working days again,
        their proposed substitutes are withdrawn, and the leave counts only the days before. From the first day: the
        whole leave is cancelled. Days already marked (arrived) stay as they are."""
        from app.academics.models import ClassSession
        from app.employees.models import Employee
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification
        from app.substitutes.models import ClassSubstitute
        from app.timekeeping.models import StaffAttendance

        r = await self._get(request_id)
        if r.status != "APPROVED":
            raise BusinessRuleViolationError("Only approved leave can be ended early.")
        if len((reason or "").strip()) < 5:
            raise BusinessRuleViolationError("Say why the leave is ended early (kept on record, and the person is told).")
        if from_day > r.last_day:
            raise BusinessRuleViolationError(f"The leave already ends on {r.last_day:%d %b %Y}.")
        from_day = max(from_day, r.first_day)
        emp = await self.session.get(Employee, r.employee_id)
        if r.kind == "SHORT" or r.part in PARTS:            # one day, part of it: taken back whole
            from app.timekeeping.service import TimekeepingService

            if r.part != "OVER":
                await TimekeepingService(self.session).part_day(emp.id, r.first_day, clear=True)
            r.status = "CANCELLED"
            r.decision_note = ((r.decision_note or "") + f" Taken back: {reason.strip()}").strip()[:300]
            await self.session.flush()
            await self.audit.log(actor_user_id=actor_id, action="leave.ended_early", entity_type="leave_request", entity_id=r.id,
                                 after={"status": r.status, "reason": reason.strip()})
            if emp.user_id:
                await create_notification(self.session, user_id=emp.user_id, category=NotificationCategory.GENERAL, title="Leave taken back",
                                          message=f"{describe(r)} no longer applies: {reason.strip()}", link=await self._pay_page(emp.user_id))
            return self.out(r, emp)
        excuse = f"{KINDS[r.kind]}: {r.reason}"[:200]
        rows = (await self.session.execute(select(StaffAttendance).where(
            StaffAttendance.employee_id == r.employee_id, StaffAttendance.work_date >= from_day, StaffAttendance.work_date <= r.last_day,
            StaffAttendance.excused.is_(True), StaffAttendance.excuse_reason == excuse))).scalars().all()
        from app.timekeeping.service import TimekeepingService

        tk = TimekeepingService(self.session)
        for row in rows:
            row.excused, row.excuse_reason = False, None
            tk._recompute(row)
        subs = (await self.session.execute(select(ClassSubstitute).join(ClassSession, ClassSession.id == ClassSubstitute.class_session_id).where(
            ClassSubstitute.leave_request_id == r.id, ClassSubstitute.status == "PROPOSED", ClassSession.session_date >= from_day))).scalars().all()
        for s in subs:
            await self.session.delete(s)
        old_last = r.last_day
        if from_day <= r.first_day:
            r.status = "CANCELLED"
        else:
            r.last_day = from_day - timedelta(days=1)
            r.days = len(await self._working_days(emp, r.first_day, r.last_day))
        r.decision_note = ((r.decision_note or "") + f" Ended early from {from_day:%d %b}: {reason.strip()}").strip()[:300]
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="leave.ended_early", entity_type="leave_request", entity_id=r.id,
                             before={"to": str(old_last)}, after={"status": r.status, "to": str(r.last_day), "days": r.days,
                                                                  "from_day": str(from_day), "reason": reason.strip(), "days_back_to_work": len(rows),
                                                                  "substitutes_withdrawn": len(subs)})
        if emp.user_id:
            await create_notification(self.session, user_id=emp.user_id, category=NotificationCategory.GENERAL, title="Leave ended early",
                                      message=f"Your {KINDS[r.kind].lower()} ends before {from_day:%d %b}: {reason.strip()}", link=await self._pay_page(emp.user_id))
        return self.out(r, emp)

    async def _pay_page(self, user_id: uuid.UUID) -> str | None:
        """The person's own "My pay & attendance" page, where the Leave panel is."""
        from app.auth.models import Role, UserRole
        from app.auth.redirects import profile_for_roles

        roles = list((await self.session.execute(select(Role.code).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user_id))).scalars())
        prof = profile_for_roles(roles)
        return prof.rsplit("/", 1)[0] + "/payslips#leave" if prof and not prof.startswith("/dashboard/student") else None

    async def _reset_off_days(self, emp, first: date, last: date) -> None:
        """excuse_range excuses every calendar day; days off stay plain days off (they are not leave)."""
        from app.timekeeping.models import StaffAttendance

        rows = (await self.session.execute(select(StaffAttendance).where(StaffAttendance.employee_id == emp.id, StaffAttendance.work_date >= first,
                                                                        StaffAttendance.work_date <= last, StaffAttendance.is_working_day.is_(False)))).scalars()
        for row in rows:
            if row.check_in_at is None:
                row.excused, row.excuse_reason = False, None

    # ------------------------------------------------------------------ lists
    def out(self, r, emp=None) -> dict:
        return {"id": r.id, "employee_id": r.employee_id, "employee_name": f"{emp.first_name} {emp.last_name}" if emp else None,
                "employee_code": getattr(emp, "employee_code", None) if emp else None, "kind": r.kind, "kind_label": KINDS.get(r.kind, r.kind),
                "first_day": r.first_day, "last_day": r.last_day, "days": r.days * _weight(r) if r.kind != "SHORT" else 0, "reason": r.reason, "status": r.status,
                "part": r.part, "description": describe(r),
                "short_from": f"{r.short_from:%H:%M}" if r.short_from else None, "short_to": f"{r.short_to:%H:%M}" if r.short_to else None,
                "decision_note": r.decision_note, "decided_at": r.decided_at, "created_at": r.created_at,
                "note_name": r.note_name, "note_url": f"/api/v1/staff-attendance/leave/{r.id}/note" if r.note_key else None}

    async def mine(self, user_id: uuid.UUID) -> dict:
        from app.core.clock import institute_today
        from app.timekeeping.models import LeaveRequest

        emp = await self._employee_for_user(user_id)
        rows = (await self.session.execute(select(LeaveRequest).where(LeaveRequest.employee_id == emp.id)
                                           .order_by(LeaveRequest.first_day.desc()).limit(100))).scalars().all()
        return {"requests": [self.out(r, emp) for r in rows], "balances": await self.balances(emp, institute_today())}

    async def listing(self, *, status: str | None) -> list[dict]:
        from app.employees.models import Employee
        from app.timekeeping.models import LeaveRequest

        stmt = select(LeaveRequest, Employee).join(Employee, Employee.id == LeaveRequest.employee_id)
        if status:
            stmt = stmt.where(LeaveRequest.status == status)
        stmt = stmt.order_by(LeaveRequest.status != "REQUESTED", LeaveRequest.first_day.desc()).limit(500)
        out = []
        for r, e in (await self.session.execute(stmt)).all():
            row = self.out(r, e)
            if r.status == "REQUESTED":
                row["balances"] = await self.balances(e, r.first_day)
            out.append(row)
        return out

    async def waiting_count(self) -> int:
        from app.timekeeping.models import LeaveRequest

        return int((await self.session.execute(select(func.count()).select_from(LeaveRequest).where(LeaveRequest.status == "REQUESTED"))).scalar_one())


async def approved_days_in_month(session: AsyncSession, employee_id: uuid.UUID, kind: str, month: date) -> int:
    """For payroll: working days of approved leave of this kind in the month."""
    m0, m1 = _month_bounds(month)
    return await LeaveService(session)._approved_days(employee_id, kind, m0, m1)
