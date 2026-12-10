from __future__ import annotations

from app.core.csvsafe import safe_writer
import uuid

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from app.academics.repository import ClassSessionRepository, CourseOfferingRepository, CourseRepository
from app.attendance.repository import AttendanceRepository
from app.auth.permissions import Roles
from app.attendance.schemas import (
    LockAttendanceRequest,
    AttendanceConfigOut,
    AttendanceRecordDetail,
    CorrectionDecision,
    CorrectionRequestCreate,
    CorrectionRequestOut,
    LockPreviewOut,
    MyAttendanceRecordOut,
    LockAttendanceResultOut,
    MarkSessionRequest,
    OfferingAttendancePercentagesOut,
    OverdueSessionOut,
    StudentAttendancePercentageOut,
)
from app.attendance.service import AttendanceService
from app.auth.permissions import Permissions
from app.core.clock import institute_now
from app.core.config import settings
from app.auth.schemas import CurrentUser
from app.core.database import get_db
from app.core.dependencies import get_current_user, require_any_permission, require_permission
from app.core.exceptions import AuthorizationError, BusinessRuleViolationError, ResourceNotFoundError
from app.employees.repository import EmployeeRepository
from app.students.repository import StudentRepository

router = APIRouter(prefix="/attendance", tags=["attendance"])


async def _resolve_own_teacher_id(db, current_user: CurrentUser) -> uuid.UUID | None:
    employee = await EmployeeRepository(db).get_by_user_id(current_user.id)
    return employee.id if employee else None


async def _resolve_own_student_id(db, current_user: CurrentUser) -> uuid.UUID | None:
    student = await StudentRepository(db).get_by_user_id(current_user.id)
    return student.id if student else None


async def _assert_can_mark_or_view_offering(db, offering_id: uuid.UUID, current_user: CurrentUser, class_session_id: uuid.UUID | None = None) -> None:
    """ADMIN can mark/view any offering. A TEACHER can only mark/view
    the ones they're actually assigned to -- matches the same
    ownership-check pattern used everywhere else offering content is
    gated (see app/academics/router.py::_can_view_offering_content)."""
    if Permissions.ATTENDANCE_LOCK in current_user.permissions:
        from app.access.scope import allows_offering, get_scope

        if not await allows_offering(db, await get_scope(db, current_user), offering_id):
            raise AuthorizationError("This class is outside the departments / programs you are limited to.")
        return  # the attendance office (limited to its departments / programs when set)
    offering = await CourseOfferingRepository(db).get_by_id(offering_id)
    if offering is None:
        raise ResourceNotFoundError("Course offering not found.")
    own_teacher_id = await _resolve_own_teacher_id(db, current_user)
    if own_teacher_id is None or offering.assigned_teacher_id != own_teacher_id:
        if class_session_id is not None:
            from app.substitutes.service import SubstituteService

            if await SubstituteService(db).is_substitute(class_session_id, own_teacher_id):     # the confirmed substitute for this one class
                return
        raise AuthorizationError("You are not the assigned teacher for this offering.")


async def _to_record_detail(db, record) -> AttendanceRecordDetail:
    student = await StudentRepository(db).get_by_id(record.student_id)
    return AttendanceRecordDetail(
        id=record.id, class_session_id=record.class_session_id, student_id=record.student_id,
        status=record.status, marked_at=record.marked_at,
        student_name=f"{student.first_name} {student.last_name}" if student else "Unknown",
        roll_number=student.roll_number if student else None,
    )


@router.post(
    "/sessions/{class_session_id}/mark", response_model=list[AttendanceRecordDetail],
    summary="Mark (or correct) attendance for one class session -- teacher of the offering, or admin",
)
async def mark_session(
    class_session_id: uuid.UUID,
    payload: MarkSessionRequest,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_MARK)),
    db=Depends(get_db),
) -> list[AttendanceRecordDetail]:
    class_session = await ClassSessionRepository(db).get_by_id(class_session_id)
    if class_session is None:
        raise ResourceNotFoundError("Class session not found.")
    await _assert_can_mark_or_view_offering(db, class_session.course_offering_id, current_user, class_session.id)

    service = AttendanceService(db)
    is_admin = Permissions.ATTENDANCE_LOCK in current_user.permissions
    if is_admin:
        await _office_change_needs_approval(db, service, class_session, payload, current_user)
    if payload.combined:
        records = []
        present = set(payload.present_student_ids)
        twins = await _combined_sessions(db, class_session)
        known = set()
        for twin in twins:
            await _assert_can_mark_or_view_offering(db, twin.course_offering_id, current_user)
            enrolled = set(await service.repo.list_enrolled_student_ids_for_offering(twin.course_offering_id))
            known |= enrolled
            records += await service.mark_session(twin.id, present_student_ids=list(present & enrolled), actor_id=current_user.id,
                                                  actor_is_admin=is_admin, late_note=payload.late_note)
        if present - known:
            raise BusinessRuleViolationError("One or more students in the register are not enrolled in this class.")
        return [await _to_record_detail(db, r) for r in records]
    records = await service.mark_session(
        class_session_id, present_student_ids=payload.present_student_ids, actor_id=current_user.id,
        actor_is_admin=is_admin, late_note=payload.late_note,
    )
    return [await _to_record_detail(db, r) for r in records]


async def _office_change_needs_approval(db, service, class_session, payload, current_user) -> None:
    """Someone other than the class's teacher changes a past day's attendance: if an approval rule says who approves
    that (e.g. the course's own teacher), it becomes a correction request for them instead, and nothing changes yet.
    Without such a rule the office marks it at once, as always."""
    from app.approvals import rules
    from app.approvals.inbox import _teacher_ctx
    from app.core.clock import institute_today

    if class_session.session_date >= institute_today():
        return
    ctx = await _teacher_ctx(db, class_session.course_offering_id)
    if ctx.get("course_teacher_user_id") and str(ctx["course_teacher_user_id"]) == str(current_user.id):
        return
    res = await rules.effective(db, "ATTENDANCE_CORRECTION", requester_id=current_user.id, ctx=ctx)
    if res.default or res.no_approval:
        return
    reason = (payload.late_note or "").strip() or "Attendance changed by the office."
    await service.create_correction_request(class_session.id, reason=reason if len(reason) >= 5 else reason + " (office)",
                                            present_student_ids=payload.present_student_ids, actor_id=current_user.id)
    await db.commit()
    raise BusinessRuleViolationError(f"Sent for approval: {res.text}. Nothing has changed yet; it is applied when they approve.")


async def _combined_sessions(db, class_session) -> list:
    """This class and the same class (date and start time) of the other sections of its combined class."""
    from sqlalchemy import select

    from app.academics.combined import member_ids
    from app.academics.models import ClassSession, ClassSessionStatus

    ids = await member_ids(db, class_session.course_offering_id)
    if len(ids) < 2:
        return [class_session]
    twins = (await db.execute(select(ClassSession).where(ClassSession.course_offering_id.in_(ids), ClassSession.session_date == class_session.session_date,
                                                         ClassSession.start_time == class_session.start_time,
                                                         ClassSession.status != ClassSessionStatus.CANCELLED))).scalars().all()
    return [class_session] + [t for t in twins if t.id != class_session.id]


@router.get(
    "/needs-attention", response_model=list[OverdueSessionOut],
    summary="Sessions whose marking window closed with attendance never taken -- admin only",
)
async def needs_attention(
    response: Response,
    limit: int = 200,
    current_user: CurrentUser = Depends(require_any_permission(Permissions.ATTENDANCE_LOCK, Permissions.ATTENDANCE_CORRECTION_DECIDE)),
    db=Depends(get_db),
) -> list[OverdueSessionOut]:
    """Oldest first. Capped (default 200, header X-Total-Count says how many exist in all): nobody can
    act on hundreds of rows at once, and building them all made this the slowest page in the system.
    Related courses / teachers are loaded together, not one row at a time."""
    from app.academics.batch import load_by_ids
    from app.academics.models import Course, CourseOffering
    from app.employees.models import Employee

    from app.access.scope import allowed_offering_ids, get_scope

    limit = max(1, min(limit, 1000))
    sessions = await AttendanceService(db).list_overdue_unmarked_sessions()
    scope = await get_scope(db, current_user)          # a HOD: their department; anyone limited on Access control: their limits
    if scope is not None:
        ok = await allowed_offering_ids(db, scope, {cs.course_offering_id for cs in sessions})
        sessions = [cs for cs in sessions if cs.course_offering_id in ok]
    response.headers["X-Total-Count"] = str(len(sessions))
    sessions = sessions[:limit]
    offerings = await load_by_ids(db, CourseOffering, [cs.course_offering_id for cs in sessions])
    courses = await load_by_ids(db, Course, [o.course_id for o in offerings.values()])
    teachers = await load_by_ids(db, Employee, [o.assigned_teacher_id for o in offerings.values()])
    out = []
    for class_session in sessions:
        offering = offerings.get(class_session.course_offering_id)
        if offering is None:
            continue
        course = courses.get(offering.course_id)
        teacher = teachers.get(offering.assigned_teacher_id)
        out.append(
            OverdueSessionOut(
                id=class_session.id, course_offering_id=offering.id,
                course_code=course.code if course else "Unknown", course_title=course.title if course else "Unknown",
                teacher_name=f"{teacher.first_name} {teacher.last_name}" if teacher else None,
                session_date=class_session.session_date, start_time=class_session.start_time, room=class_session.room,
            )
        )
    return out


@router.get(
    "/sessions/{class_session_id}", response_model=list[AttendanceRecordDetail],
    summary="This class session's attendance sheet -- teacher of the offering, or admin",
)
async def get_session_attendance(
    class_session_id: uuid.UUID,
    combined: bool = False,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_VIEW)),
    db=Depends(get_db),
) -> list[AttendanceRecordDetail]:
    class_session = await ClassSessionRepository(db).get_by_id(class_session_id)
    if class_session is None:
        raise ResourceNotFoundError("Class session not found.")
    await _assert_can_mark_or_view_offering(db, class_session.course_offering_id, current_user, class_session.id)

    if not combined:
        records = await AttendanceRepository(db).list_for_session(class_session_id)
        return [await _to_record_detail(db, r) for r in records]
    out = []
    for twin in await _combined_sessions(db, class_session):
        out += [await _to_record_detail(db, r) for r in await AttendanceRepository(db).list_for_session(twin.id)]
    return out


@router.get(
    "/me/offerings/{offering_id}/percentage", response_model=StudentAttendancePercentageOut,
    summary="My own attendance percentage for one course offering",
)
async def my_percentage(
    offering_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_VIEW)),
    db=Depends(get_db),
) -> StudentAttendancePercentageOut:
    own_student_id = await _resolve_own_student_id(db, current_user)
    if own_student_id is None:
        raise AuthorizationError("This account is not linked to a student record.")
    result = await AttendanceService(db).compute_percentage(own_student_id, offering_id)
    return StudentAttendancePercentageOut(student_id=own_student_id, course_offering_id=offering_id, **result)


@router.get(
    "/offerings/{offering_id}/students/{student_id}/percentage", response_model=StudentAttendancePercentageOut,
    summary="Any student's attendance percentage for this offering -- teacher of the offering, or admin",
)
async def student_percentage(
    offering_id: uuid.UUID,
    student_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_VIEW)),
    db=Depends(get_db),
) -> StudentAttendancePercentageOut:
    await _assert_can_mark_or_view_offering(db, offering_id, current_user)
    result = await AttendanceService(db).compute_percentage(student_id, offering_id)
    return StudentAttendancePercentageOut(student_id=student_id, course_offering_id=offering_id, **result)


@router.get(
    "/offerings/{offering_id}/percentages", response_model=OfferingAttendancePercentagesOut,
    summary="Every currently-enrolled student's attendance percentage for this offering, in one call -- teacher of the offering, or admin",
)
async def offering_percentages(
    offering_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_VIEW)),
    db=Depends(get_db),
) -> OfferingAttendancePercentagesOut:
    await _assert_can_mark_or_view_offering(db, offering_id, current_user)
    raw = await AttendanceService(db).compute_percentages_for_offering(offering_id)
    percentages = {
        student_id: StudentAttendancePercentageOut(student_id=student_id, course_offering_id=offering_id, **result)
        for student_id, result in raw.items()
    }
    return OfferingAttendancePercentagesOut(course_offering_id=offering_id, percentages=percentages)


@router.post(
    "/offerings/{offering_id}/lock", response_model=LockAttendanceResultOut,
    summary="Finalize this offering's attendance for the term -- admin only, one-way",
)
async def lock_attendance(
    offering_id: uuid.UUID,
    payload: LockAttendanceRequest | None = None,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_LOCK)),
    db=Depends(get_db),
) -> LockAttendanceResultOut:
    result = await AttendanceService(db).lock_attendance(
        offering_id, actor_id=current_user.id, early_reason=payload.early_reason if payload else None,
        actor_is_admin=Roles.ADMIN in current_user.roles,
    )
    return LockAttendanceResultOut(course_offering_id=offering_id, **result)


# ---------------------------------------------------------------------------
# Config (so screens use the SERVER's clock and rules, never a hard-coded copy)
# ---------------------------------------------------------------------------
@router.get("/config", response_model=AttendanceConfigOut, summary="Marking window, thresholds and the server's current institute time")
async def attendance_config(
    current_user: CurrentUser = Depends(get_current_user),
) -> AttendanceConfigOut:
    return AttendanceConfigOut(
        marking_window_minutes=settings.attendance_marking_window_minutes,
        server_now=institute_now().isoformat(timespec="seconds"),
        eligibility_threshold=settings.attendance_eligibility_threshold_percent,
        fine_threshold=settings.attendance_fine_threshold_percent,
        drop_threshold=settings.attendance_drop_threshold_percent,
        late_after_days=int(settings.attendance_late_after_days or 0),
        late_penalty=float(settings.attendance_late_penalty or 0),
    )


# ---------------------------------------------------------------------------
# Lock preview
# ---------------------------------------------------------------------------
@router.get(
    "/offerings/{offering_id}/lock-preview", response_model=LockPreviewOut,
    summary="What locking this offering's attendance would do right now (read-only) -- admin only",
)
async def lock_preview(
    offering_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_LOCK)),
    db=Depends(get_db),
) -> LockPreviewOut:
    return LockPreviewOut(**await AttendanceService(db).lock_preview(offering_id))


# ---------------------------------------------------------------------------
# Student: own history for one offering
# ---------------------------------------------------------------------------
@router.get(
    "/me/offerings/{offering_id}/records", response_model=list[MyAttendanceRecordOut],
    summary="My own class-by-class attendance for one course offering",
)
async def my_records(
    offering_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_VIEW)),
    db=Depends(get_db),
) -> list[MyAttendanceRecordOut]:
    own_student_id = await _resolve_own_student_id(db, current_user)
    if own_student_id is None:
        raise AuthorizationError("This account is not linked to a student record.")
    rows = await AttendanceRepository(db).list_dated_for_student_in_offering(own_student_id, offering_id)
    return [
        MyAttendanceRecordOut(session_date=cs.session_date, start_time=cs.start_time, status=rec.status)
        for cs, rec in rows
    ]


# ---------------------------------------------------------------------------
# Register export (teacher of the offering, or admin)
# ---------------------------------------------------------------------------
@router.get(
    "/offerings/{offering_id}/report.csv",
    summary="Attendance register for one offering as CSV (students x classes, with totals) -- teacher of the offering, or admin",
)
async def attendance_report_csv(
    offering_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_VIEW)),
    db=Depends(get_db),
):
    import csv
    import io

    await _assert_can_mark_or_view_offering(db, offering_id, current_user)
    repo = AttendanceRepository(db)
    sessions = await repo.list_taken_sessions_for_offering(offering_id)
    records = await repo.list_for_offering(offering_id)
    by_student: dict = {}
    for r in records:
        by_student.setdefault(r.student_id, {})[r.class_session_id] = r.status.value
    enrolled = await repo.list_enrolled_student_ids_for_offering(offering_id)
    student_ids = list(dict.fromkeys(list(enrolled) + list(by_student.keys())))
    students = [s for s in [await StudentRepository(db).get_by_id(sid) for sid in student_ids] if s is not None]
    students.sort(key=lambda s: (s.roll_number or ""))
    letter = {"PRESENT": "P", "ABSENT": "A", "LEAVE": "L"}
    service = AttendanceService(db)

    def safe(v):
        t = "" if v is None else str(v)
        return "\'" + t if t[:1] in ("=", "+", "-", "@") else t

    out = io.StringIO()
    w = safe_writer(out)
    w.writerow(["roll_number", "name"] + [str(cs.session_date) for cs in sessions] + ["attended", "counted", "percentage", "absent"])
    pcts = await service.percentages_for(offering_id, [st.id for st in students])
    for st in students:
        row = by_student.get(st.id, {})
        pct = pcts[st.id]
        w.writerow([safe(st.roll_number), safe(f"{st.first_name} {st.last_name}")]
                   + [letter.get(row.get(cs.id, ""), "") for cs in sessions]
                   + [pct["present_count"], pct["total_sessions_taken"], pct["percentage"], pct["absent_count"]])
    w.writerow([])
    w.writerow(["P=present", "A=absent"])
    return Response(
        content="\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="attendance_register.csv"'},
    )


# ---------------------------------------------------------------------------
# Correction requests (teacher -> admin)
# ---------------------------------------------------------------------------
async def _to_request_out(db, req) -> CorrectionRequestOut:
    from app.auth.models import User

    class_session = await ClassSessionRepository(db).get_by_id(req.class_session_id)
    offering = await CourseOfferingRepository(db).get_by_id(class_session.course_offering_id)
    course = await CourseRepository(db).get_by_id(offering.course_id)
    requester = None
    if req.requested_by is not None:
        employee = await EmployeeRepository(db).get_by_user_id(req.requested_by)
        if employee is not None:
            requester = f"{employee.first_name} {employee.last_name}"
        else:
            user = await db.get(User, req.requested_by)
            requester = user.username if user else None
    return CorrectionRequestOut(
        id=req.id, class_session_id=req.class_session_id, course_offering_id=offering.id,
        course_code=course.code if course else "?", course_title=course.title if course else "?",
        session_date=class_session.session_date, start_time=class_session.start_time, requested_by_name=requester,
        reason=req.reason, status=req.status, present_count=len(req.present_student_ids),
        decision_note=req.decision_note, created_at=req.created_at, decided_at=req.decided_at,
        is_late=bool(req.is_late), late_penalty=float(settings.attendance_late_penalty or 0) if req.is_late and settings.attendance_late_penalty else None,
    )


@router.post(
    "/sessions/{class_session_id}/correction-request", response_model=CorrectionRequestOut, status_code=201,
    summary="Teacher: ask the admin to record/correct this class's attendance after the marking window closed",
)
async def create_correction_request(
    class_session_id: uuid.UUID,
    payload: CorrectionRequestCreate,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_MARK)),
    db=Depends(get_db),
) -> CorrectionRequestOut:
    class_session = await ClassSessionRepository(db).get_by_id(class_session_id)
    if class_session is None:
        raise ResourceNotFoundError("Class session not found.")
    await _assert_can_mark_or_view_offering(db, class_session.course_offering_id, current_user)
    service = AttendanceService(db)
    if payload.combined:
        present, first = set(payload.present_student_ids), None
        for twin in await _combined_sessions(db, class_session):
            await _assert_can_mark_or_view_offering(db, twin.course_offering_id, current_user)
            enrolled = set(await service.repo.list_enrolled_student_ids_for_offering(twin.course_offering_id))
            req = await service.create_correction_request(twin.id, reason=payload.reason, present_student_ids=list(present & enrolled),
                                                          actor_id=current_user.id)
            first = first or req
        return await _to_request_out(db, first)
    req = await service.create_correction_request(
        class_session_id, reason=payload.reason, present_student_ids=payload.present_student_ids, actor_id=current_user.id,
    )
    return await _to_request_out(db, req)


@router.get(
    "/correction-requests", response_model=list[CorrectionRequestOut],
    summary="Correction requests: all of them for the admin, only your own for a teacher",
)
async def list_correction_requests(
    status: str | None = None,
    current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_MARK)),
    db=Depends(get_db),
) -> list[CorrectionRequestOut]:
    is_admin = bool({Permissions.ATTENDANCE_LOCK, Permissions.ATTENDANCE_CORRECTION_DECIDE} & set(current_user.permissions))   # admin or HOD sees all
    requests = await AttendanceService(db).list_correction_requests(
        status=status.upper() if status else None, requested_by=None if is_admin else current_user.id
    )
    out = [await _to_request_out(db, r) for r in requests]
    if is_admin:
        from app.access.scope import allowed_offering_ids, get_scope

        scope = await get_scope(db, current_user)
        if scope is not None:
            ok = await allowed_offering_ids(db, scope, {r.course_offering_id for r in out})
            out = [r for r in out if r.course_offering_id in ok]
    return out


async def _offerings_by_ids(db, ids):
    from sqlalchemy import select as _select

    from app.academics.models import CourseOffering

    if not ids:
        return []
    return (await db.execute(_select(CourseOffering).where(CourseOffering.id.in_(list(ids))))).scalars().all()


@router.post(
    "/correction-requests/{request_id}/decision", response_model=CorrectionRequestOut,
    summary="Admin: approve (applies the proposed register) or reject a correction request",
)
async def decide_correction_request(
    request_id: uuid.UUID,
    payload: CorrectionDecision,
    current_user: CurrentUser = Depends(get_current_user),
    db=Depends(get_db),
) -> CorrectionRequestOut:
    # The attendance office or a HOD of the teacher's department, as always -- or whoever an approval rule names
    # (app/approvals/inbox.py; never the one who asked).
    from app.approvals.inbox import check

    await check(db, "ATTENDANCE_CORRECTION", current_user, request_id)
    req = await AttendanceService(db).decide_correction_request(
        request_id, approve=payload.approve, note=payload.note, actor_id=current_user.id
    )
    return await _to_request_out(db, req)

# ------------------------------------------------------------------------------------------------ approved leave
from datetime import date as _date  # noqa: E402

from pydantic import BaseModel as _BaseModel, Field as _Field  # noqa: E402


class LeaveIn(_BaseModel):
    from_date: _date
    to_date: _date
    reason: str = _Field(min_length=4, max_length=300)


@router.post("/students/{student_id}/leave", summary="Record approved leave (e.g. medical): those classes are not counted for or against attendance")
async def grant_leave(student_id: uuid.UUID, payload: LeaveIn,
                      current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_LOCK)), db=Depends(get_db)) -> dict:
    from app.students.permissions import assert_student_id_in_scope

    await assert_student_id_in_scope(db, current_user, student_id)        # an office limited to some programs: only their students
    return await AttendanceService(db).grant_leave(student_id, from_date=payload.from_date, to_date=payload.to_date, reason=payload.reason, actor_id=current_user.id)

# ---------------------------------------------------------------------------
# Graded attendance fines (app/attendance/shortfall.py)
# ---------------------------------------------------------------------------
class FinesRunIn(_BaseModel):
    term_label: str = _Field(min_length=1, max_length=50)
    confirm: bool = False                  # False = preview only


class ShortfallDecisionIn(_BaseModel):
    decision: str = _Field(pattern="^(DROP|FINE|EXCUSE)$")
    note: str = _Field(min_length=5, max_length=500)
    amount: float | None = _Field(default=None, gt=0, le=1_000_000)


@router.post("/fines/run", summary="Attendance fines for a term, by band: preview (confirm=false) or charge (confirm=true) -- admin only")
async def run_attendance_fines(payload: FinesRunIn, current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_LOCK)),
                               db=Depends(get_db)) -> dict:
    from app.attendance.shortfall import ShortfallService
    from app.students.permissions import assert_program_in_scope

    await assert_program_in_scope(db, current_user, None)      # it charges every program: not for an office limited to some
    return await ShortfallService(db).run(term_label=payload.term_label.strip(), actor_id=current_user.id, dry_run=not payload.confirm)


@router.get("/shortfalls", summary="Students short of attendance per subject (charged, awaiting a decision, decided) -- admin only")
async def list_shortfalls(term_label: str | None = None, status: str | None = None,
                          current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_LOCK)), db=Depends(get_db)) -> list[dict]:
    from app.attendance.shortfall import ShortfallService

    rows = await ShortfallService(db).listing(term_label=term_label, status=status)
    from app.access.scope import get_scope

    scope = await get_scope(db, current_user)
    if scope is not None and scope.programs and rows:          # limited to some programs: only their students
        from sqlalchemy import select

        from app.students.models import Student

        ids = {r["student_id"] for r in rows}
        mine = set((await db.execute(select(Student.id).where(Student.id.in_(ids), Student.program_id.in_(list(scope.programs))))).scalars())
        rows = [r for r in rows if r["student_id"] in mine]
    return rows


@router.post("/shortfalls/{shortfall_id}/decide", summary="Below the lowest band: drop from the course, allow with a fine, or excuse -- admin only")
async def decide_shortfall(shortfall_id: uuid.UUID, payload: ShortfallDecisionIn,
                           current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_LOCK)), db=Depends(get_db)) -> dict:
    from app.attendance.models import AttendanceShortfall
    from app.attendance.shortfall import ShortfallService
    from app.students.permissions import assert_student_id_in_scope

    row = await db.get(AttendanceShortfall, shortfall_id)
    if row is not None:
        await assert_student_id_in_scope(db, current_user, row.student_id)
    return await ShortfallService(db).decide(shortfall_id, decision=payload.decision, note=payload.note, amount=payload.amount, actor_id=current_user.id)


@router.get("/me/risk", summary="For each of my current courses: the attendance fine it means now and how many classes bring it up")
async def my_attendance_risk(current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_VIEW)), db=Depends(get_db)) -> list[dict]:
    from app.attendance.shortfall import student_risk

    own_student_id = await _resolve_own_student_id(db, current_user)
    if own_student_id is None:
        raise AuthorizationError("This account is not linked to a student record.")
    return await student_risk(db, own_student_id)


@router.get("/shortfalls/count", summary="Students below the lowest fine band waiting for the administration's decision (dashboard)")
async def shortfalls_waiting_count(current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_LOCK)), db=Depends(get_db)) -> dict:
    from sqlalchemy import func, select

    from app.attendance.models import AttendanceShortfall, ShortfallStatus

    n = (await db.execute(select(func.count()).select_from(AttendanceShortfall)
                          .where(AttendanceShortfall.status == ShortfallStatus.AWAITING_DECISION.value))).scalar_one()
    return {"waiting": int(n)}


# ------------------------------------------------------------------------------------------------ checks (principal + admin)
class _CheckIn(_BaseModel):
    note: str | None = _Field(default=None, max_length=300)


class _WaiveIn(_BaseModel):
    reason: str = _Field(min_length=5, max_length=300)


@router.get("/checks", summary="Suspicious changes to registers and late-attendance penalties (principal and administration)")
async def attendance_checks(show: str = "open", current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_INTEGRITY)),
                            db=Depends(get_db)) -> dict:
    from app.attendance import integrity

    out = await integrity.flags(db, open_only=show != "all")
    out["penalties"] = await integrity.penalties(db)
    out["settings"] = {"late_after_days": int(settings.attendance_late_after_days or 0), "late_penalty": float(settings.attendance_late_penalty or 0)}
    return out


@router.post("/checks/flags/{flag_id}/checked", summary="Mark a suspicious change as checked, with a note")
async def attendance_flag_checked(flag_id: uuid.UUID, payload: _CheckIn, current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_INTEGRITY)),
                                  db=Depends(get_db)) -> dict:
    from app.attendance.integrity import check_flag

    f = await check_flag(db, flag_id, actor_id=current_user.id, note=payload.note)
    return {"id": f.id, "checked_at": f.checked_at}


@router.post("/checks/penalties/{penalty_id}/waive", summary="Waive a late-attendance penalty, with the reason")
async def attendance_penalty_waive(penalty_id: uuid.UUID, payload: _WaiveIn,
                                   current_user: CurrentUser = Depends(require_permission(Permissions.ATTENDANCE_INTEGRITY)), db=Depends(get_db)) -> dict:
    from app.attendance.integrity import waive

    p = await waive(db, penalty_id, actor_id=current_user.id, reason=payload.reason)
    return {"id": p.id, "waived_at": p.waived_at}
