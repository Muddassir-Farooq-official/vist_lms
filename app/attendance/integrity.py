"""Attendance integrity: late registers (with a penalty on the teacher's next payslip) and changes that may favour a student,
for the principal and administration to check (Attendance → Checks).

Late: a register sent more than attendance_late_after_days after the class (Settings → Attendance) is late. The teacher is
warned; it still goes to the office for approval; once approved a penalty of attendance_late_penalty per class is recorded
and taken on their next payslip (app/payroll/service.py, source LATE_ATTENDANCE). The office can waive one with a reason.

Flags (only for changes a teacher made or asked for; the office's own corrections are not flagged):
  ABSENT_TO_PRESENT  a student changed from absent to present after the register was first saved
  REPEATED           the same teacher changed the same student to present 3 or more times this month
  LATE_EDIT          any change made more than 24 hours after the class
  NEAR_LIMIT         the change lifted the student over the minimum attendance to pass, or out of a fine band
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.attendance.models import AttendanceFlag, AttendanceLatePenalty
from app.core.clock import institute_now, institute_today
from app.core.config import settings

KIND_LABEL = {"ABSENT_TO_PRESENT": "Absent changed to present", "REPEATED": "Same student again (3+ this month)",
              "LATE_EDIT": "Changed more than a day after the class", "NEAR_LIMIT": "Lifted over the attendance limit"}
REPEAT_AT = 3
LATE_EDIT_HOURS = 24


def late_after_days() -> int:
    return int(settings.attendance_late_after_days or 0)


def penalty_amount() -> Decimal:
    return Decimal(str(settings.attendance_late_penalty or 0)).quantize(Decimal("0.01"))


def days_after(cs, now: datetime | None = None) -> int:
    """Whole days since the class ended (institute time)."""
    end = datetime.combine(cs.session_date, cs.end_time)
    return max(0, ((now or institute_now()) - end).days)


def is_late(cs, now: datetime | None = None) -> bool:
    n = late_after_days()
    return n > 0 and days_after(cs, now) >= n


def _lines() -> list[float]:
    """Attendance % lines a change can lift a student over: the minimum to pass and the fine bands' starts."""
    out = {float(settings.attendance_eligibility_threshold_percent or 0)}
    if int(settings.attendance_fine_mode or 0):
        out |= {float(settings.attendance_band1_from or 0), float(settings.attendance_band2_from or 0), float(settings.attendance_band3_from or 0)}
    else:
        out.add(float(settings.attendance_fine_threshold_percent or 0))
    return sorted(x for x in out if x > 0)


async def flag_changes(session, cs, offering, changed: list[dict], *, teacher_user_id, applied_by, now_local: datetime | None = None) -> int:
    """Called by AttendanceService.mark_session after a register is saved again with changes. Returns flags made."""
    if not changed or teacher_user_id is None:
        return 0
    from app.attendance.service import AttendanceService

    now_local = now_local or institute_now()
    late_edit = now_local - datetime.combine(cs.session_date, cs.end_time) > timedelta(hours=LATE_EDIT_HOURS)
    month0 = institute_today().replace(day=1)
    svc = AttendanceService(session)
    made = 0
    for ch in changed:
        sid = uuid.UUID(ch["student_id"])
        kinds, detail = [], []
        up = ch["from"] == "ABSENT" and ch["to"] == "PRESENT"
        if up:
            kinds.append("ABSENT_TO_PRESENT")
            before = (await session.execute(select(func.count()).select_from(AttendanceFlag).where(
                AttendanceFlag.teacher_user_id == teacher_user_id, AttendanceFlag.student_id == sid, AttendanceFlag.to_status == "PRESENT",
                AttendanceFlag.from_status == "ABSENT", func.date(AttendanceFlag.created_at) >= month0))).scalar_one()
            if before + 1 >= REPEAT_AT:
                kinds.append("REPEATED")
                detail.append(f"{before + 1} times this month")
            pct = await svc.compute_percentage(sid, offering.id)
            total, present = pct.get("total_sessions_taken") or 0, pct.get("present_count") or 0
            if total:
                after = present / total * 100
                was = (present - 1) / total * 100
                crossed = [x for x in _lines() if was < x <= after]
                if crossed:
                    kinds.append("NEAR_LIMIT")
                    detail.append(f"{was:.1f}% → {after:.1f}% (over {crossed[-1]:g}%)")
        if late_edit:
            kinds.append("LATE_EDIT")
            detail.append(f"{days_after(cs, now_local)} day(s) after the class" if days_after(cs, now_local) else "more than a day after the class")
        if not kinds:
            continue
        session.add(AttendanceFlag(class_session_id=cs.id, student_id=sid, teacher_user_id=teacher_user_id, applied_by=applied_by, kinds=kinds,
                                   from_status=ch["from"], to_status=ch["to"], detail="; ".join(detail)[:300] or None))
        made += 1
    if made:
        await session.flush()
    return made


async def record_penalty(session, request, cs) -> AttendanceLatePenalty | None:
    """A late register was approved: the teacher's penalty (once per class; nothing when the penalty is 0 or no employee)."""
    from app.employees.models import Employee

    amount = penalty_amount()
    if amount <= 0 or request.requested_by is None:
        return None
    emp = (await session.execute(select(Employee).where(Employee.user_id == request.requested_by))).scalar_one_or_none()
    if emp is None:
        return None
    if (await session.execute(select(AttendanceLatePenalty).where(AttendanceLatePenalty.class_session_id == cs.id))).scalar_one_or_none():
        return None
    sent = request.created_at.astimezone(ZoneInfo(settings.institute_timezone)).replace(tzinfo=None) if request.created_at else None
    days = days_after(cs, sent)
    p = AttendanceLatePenalty(class_session_id=cs.id, employee_id=emp.id, request_id=request.id, amount=amount, days_late=days,
                              on_date=institute_today())
    session.add(p)
    await session.flush()
    return p


async def penalties_payable(session, employee_id: uuid.UUID, month_end: date, run_id: uuid.UUID) -> list[AttendanceLatePenalty]:
    """For payroll: this person's late-attendance penalties up to the end of the month, not waived, not on another payroll."""
    from app.payroll.models import PayrollRun, PayrollStatus, Payslip, PayslipLine

    taken = select(PayslipLine.ref_id).join(Payslip, Payslip.id == PayslipLine.payslip_id).join(PayrollRun, PayrollRun.id == Payslip.run_id).where(
        PayslipLine.source == "LATE_ATTENDANCE", PayrollRun.status != PayrollStatus.CANCELLED, PayrollRun.id != run_id, PayslipLine.ref_id.is_not(None))
    return list((await session.execute(select(AttendanceLatePenalty).where(
        AttendanceLatePenalty.employee_id == employee_id, AttendanceLatePenalty.waived_at.is_(None), AttendanceLatePenalty.on_date <= month_end,
        AttendanceLatePenalty.id.not_in(taken)).order_by(AttendanceLatePenalty.on_date))).scalars())


# ---------------------------------------------------------------------------------------------- the Checks page
async def _names(session, user_ids=(), student_ids=(), session_ids=()) -> dict:
    from app.academics.models import ClassSession, Course, CourseOffering
    from app.auth.models import User
    from app.employees.models import Employee
    from app.students.models import Student

    out: dict = {"users": {}, "students": {}, "sessions": {}}
    uids = [u for u in set(user_ids) if u]
    if uids:
        for uid, f, l_, un in (await session.execute(select(User.id, Employee.first_name, Employee.last_name, User.username)
                                                      .outerjoin(Employee, Employee.user_id == User.id).where(User.id.in_(uids)))).all():
            out["users"][uid] = f"{f} {l_ or ''}".strip() if f else un
    sids = [s for s in set(student_ids) if s]
    if sids:
        for s in (await session.execute(select(Student).where(Student.id.in_(sids)))).scalars():
            out["students"][s.id] = {"name": f"{s.first_name} {s.last_name or ''}".strip(), "roll": s.roll_number}
    cids = [c for c in set(session_ids) if c]
    if cids:
        for cs, code, title in (await session.execute(select(ClassSession, Course.code, Course.title).join(CourseOffering, CourseOffering.id == ClassSession.course_offering_id)
                                                      .join(Course, Course.id == CourseOffering.course_id).where(ClassSession.id.in_(cids)))).all():
            out["sessions"][cs.id] = {"date": cs.session_date, "time": cs.start_time, "course": f"{code} {title}", "offering_id": cs.course_offering_id}
    return out


async def flags(session, *, open_only: bool = True, teacher_user_id: uuid.UUID | None = None, days: int = 90) -> dict:
    stmt = select(AttendanceFlag).where(AttendanceFlag.created_at >= datetime.now(timezone.utc) - timedelta(days=days)).order_by(AttendanceFlag.created_at.desc())
    if open_only:
        stmt = stmt.where(AttendanceFlag.checked_at.is_(None))
    if teacher_user_id:
        stmt = stmt.where(AttendanceFlag.teacher_user_id == teacher_user_id)
    rows = list((await session.execute(stmt.limit(500))).scalars())
    n = await _names(session, [r.teacher_user_id for r in rows] + [r.applied_by for r in rows] + [r.checked_by for r in rows],
                     [r.student_id for r in rows], [r.class_session_id for r in rows])
    items = [{"id": r.id, "created_at": r.created_at, "kinds": r.kinds, "kind_labels": [KIND_LABEL.get(k, k) for k in r.kinds],
              "teacher": n["users"].get(r.teacher_user_id), "teacher_user_id": r.teacher_user_id, "applied_by": n["users"].get(r.applied_by),
              "student": n["students"].get(r.student_id, {}).get("name"), "roll": n["students"].get(r.student_id, {}).get("roll"),
              "class": n["sessions"].get(r.class_session_id), "from": r.from_status, "to": r.to_status, "detail": r.detail,
              "checked_at": r.checked_at, "checked_by": n["users"].get(r.checked_by), "check_note": r.check_note} for r in rows]
    by_teacher: dict = {}
    for it in items:
        if it["teacher_user_id"]:
            t = by_teacher.setdefault(it["teacher_user_id"], {"teacher_user_id": it["teacher_user_id"], "teacher": it["teacher"], "flags": 0, "students": set()})
            t["flags"] += 1
            t["students"].add(it["student"])
    teachers = sorted(({**t, "students": len(t["students"])} for t in by_teacher.values()), key=lambda t: -t["flags"])
    return {"items": items, "teachers": teachers, "labels": KIND_LABEL}


async def check_flag(session, flag_id: uuid.UUID, *, actor_id: uuid.UUID, note: str | None) -> AttendanceFlag:
    from app.audit.service import AuditService
    from app.core.exceptions import ResourceNotFoundError

    f = await session.get(AttendanceFlag, flag_id)
    if f is None:
        raise ResourceNotFoundError("That change was not found.")
    f.checked_by, f.checked_at, f.check_note = actor_id, datetime.now(timezone.utc), (note or "").strip()[:300] or None
    await AuditService(session).log(actor_user_id=actor_id, action="attendance.flag_checked", entity_type="attendance_flag", entity_id=f.id,
                                    metadata={"note": f.check_note})
    return f


async def penalties(session, *, days: int = 180) -> list[dict]:
    from app.employees.models import Employee
    from app.payroll.models import PayrollRun, PayrollStatus, Payslip, PayslipLine

    rows = list((await session.execute(select(AttendanceLatePenalty, Employee).join(Employee, Employee.id == AttendanceLatePenalty.employee_id)
                                        .where(AttendanceLatePenalty.on_date >= institute_today() - timedelta(days=days))
                                        .order_by(AttendanceLatePenalty.on_date.desc()).limit(500))).all())
    on_slip = dict((await session.execute(select(PayslipLine.ref_id, PayrollRun.month).join(Payslip, Payslip.id == PayslipLine.payslip_id)
                                           .join(PayrollRun, PayrollRun.id == Payslip.run_id).where(
        PayslipLine.source == "LATE_ATTENDANCE", PayrollRun.status != PayrollStatus.CANCELLED,
        PayslipLine.ref_id.in_([p.id for p, _ in rows] or [uuid.uuid4()])))).all())
    n = await _names(session, [p.waived_by for p, _ in rows], (), [p.class_session_id for p, _ in rows])
    return [{"id": p.id, "teacher": f"{e.first_name} {e.last_name or ''}".strip(), "employee_id": e.id, "class": n["sessions"].get(p.class_session_id),
             "amount": p.amount, "days_late": p.days_late, "on_date": p.on_date,
             "status": "WAIVED" if p.waived_at else ("ON_PAYSLIP" if p.id in on_slip else "DUE"),
             "payslip_month": on_slip.get(p.id), "waived_by": n["users"].get(p.waived_by), "waive_reason": p.waive_reason} for p, e in rows]


async def waive(session, penalty_id: uuid.UUID, *, actor_id: uuid.UUID, reason: str) -> AttendanceLatePenalty:
    from app.audit.service import AuditService
    from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError

    p = await session.get(AttendanceLatePenalty, penalty_id)
    if p is None:
        raise ResourceNotFoundError("That penalty was not found.")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise BusinessRuleViolationError("Give the reason for waiving it (at least a few words).")
    if p.waived_at:
        raise BusinessRuleViolationError("It was already waived.")
    from app.payroll.models import PayrollRun, PayrollStatus, Payslip, PayslipLine

    runs = (await session.execute(select(PayrollRun.id, PayrollRun.status).join(Payslip, Payslip.run_id == PayrollRun.id)
                                  .join(PayslipLine, PayslipLine.payslip_id == Payslip.id)
                                  .where(PayslipLine.source == "LATE_ATTENDANCE", PayslipLine.ref_id == p.id, PayrollRun.status != PayrollStatus.CANCELLED))).all()
    if any(st in (PayrollStatus.SUBMITTED, PayrollStatus.APPROVED, PayrollStatus.PAID) for _, st in runs):
        raise BusinessRuleViolationError("It is already on a payroll sent for approval. Give it back as an adjustment on the next payslip instead.")
    p.waived_by, p.waived_at, p.waive_reason = actor_id, datetime.now(timezone.utc), reason[:300]
    await session.flush()
    for run_id, _ in runs:                                   # a draft payroll already holding it: take it off the payslip now
        from app.payroll.service import PayrollService

        await PayrollService(session).recalculate(run_id, actor_id=actor_id)
    await AuditService(session).log(actor_user_id=actor_id, action="attendance.late_penalty_waived", entity_type="attendance_late_penalty",
                                    entity_id=p.id, metadata={"reason": p.waive_reason, "amount": str(p.amount)})
    return p
