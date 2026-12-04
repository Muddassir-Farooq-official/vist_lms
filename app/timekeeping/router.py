from __future__ import annotations

import uuid
from datetime import date, time

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, Field

from app.auth.permissions import Permissions
from app.auth.schemas import CurrentUser
from app.core.database import get_db
from app.core.dependencies import get_current_user, require_any_permission, require_permission
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError
from app.timekeeping.service import TimekeepingService, now_local

router = APIRouter(prefix="/staff-attendance", tags=["staff attendance"])
mark_perm = require_permission(Permissions.STAFF_ATTENDANCE_MARK)
view_perm = require_any_permission(Permissions.STAFF_ATTENDANCE_VIEW, Permissions.STAFF_ATTENDANCE_MARK)
report_perm = require_permission(Permissions.STAFF_ATTENDANCE_VIEW)
manage_perm = require_permission(Permissions.STAFF_ATTENDANCE_MANAGE)


class TimingIn(BaseModel):
    in_time: time
    out_time: time
    grace_in_minutes: int = Field(default=10, ge=0, le=180)
    grace_out_minutes: int = Field(default=0, ge=0, le=180)
    working_days: list[int] = Field(min_length=1, max_length=7)
    day_times: dict[str, list[time]] | None = None          # days with their own times, e.g. {"4": ["08:00", "12:30"]} (0 = Monday)
    apply_to_marked: bool = False                           # also use these times for days already marked (not approved / paid months)


class MarkIn(BaseModel):
    employee_id: uuid.UUID
    action: str = Field(pattern="^(IN|OUT)$")


class CorrectIn(BaseModel):
    check_in: time | None = None
    check_out: time | None = None
    excused: bool | None = None
    excuse_reason: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=300)
    clear: bool = False


class HolidayIn(BaseModel):
    day: date
    reason: str = Field(min_length=3, max_length=200)


@router.get("/board", summary="Staff with their timing and the day's in / out (today unless a day is given)")
async def board(day: date | None = None, q: str | None = None, state: str | None = None,
                current_user: CurrentUser = Depends(view_perm), db=Depends(get_db)) -> dict:
    today = now_local().date()
    day = day or today
    if day != today and Permissions.STAFF_ATTENDANCE_VIEW not in current_user.permissions:
        raise BusinessRuleViolationError("You can see today only.")
    return {"day": day, "today": today, "now": now_local().strftime("%H:%M"),
            "can_manage": Permissions.STAFF_ATTENDANCE_MANAGE in current_user.permissions,
            "people": await TimekeepingService(db).board(day=day, q=q, state=state)}


@router.post("/mark", summary="Mark a member of staff in or out now")
async def mark(payload: MarkIn, current_user: CurrentUser = Depends(mark_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).mark(payload.employee_id, payload.action, actor_id=current_user.id)


@router.post("/undo/{employee_id}", summary="Take back today's latest mark (your own within 10 minutes; the administration any time)")
async def undo(employee_id: uuid.UUID, current_user: CurrentUser = Depends(mark_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).undo(employee_id, actor_id=current_user.id, admin=Permissions.STAFF_ATTENDANCE_MANAGE in current_user.permissions)


@router.put("/days/{employee_id}/{day}", summary="Correct a day: arrival / leaving time, excuse it (official duty, approved leave), or clear it (administration)")
async def correct(employee_id: uuid.UUID, day: date, payload: CorrectIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).correct(employee_id, day, payload.model_dump(exclude_unset=True), actor_id=current_user.id)


@router.post("/holiday", summary="Excuse a whole day for every member of staff (public holiday, closure)")
async def holiday(payload: HolidayIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    return {"employees": await TimekeepingService(db).holiday(payload.day, payload.reason, actor_id=current_user.id)}


@router.post("/import", summary="Import arrival / leaving times from a CSV (employee_code,date,check_in,check_out). dry_run=true only checks")
async def import_csv(file: UploadFile, dry_run: bool = True, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    raw = await file.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise BusinessRuleViolationError("The file is larger than 2 MB.")
    return await TimekeepingService(db).import_csv(raw, dry_run=dry_run, actor_id=current_user.id)


@router.get("/month", summary="Everyone's month: working days, present, absent, late, early, missing leaving marks")
async def month(month: date, current_user: CurrentUser = Depends(report_perm), db=Depends(get_db)) -> list[dict]:
    return await TimekeepingService(db).month_report(month)


@router.get("/me", summary="My own month: arrivals, leavings, late marks and excused days")
async def my_month(month: date | None = None, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).my_month(current_user.id, month or now_local().date().replace(day=1))


@router.get("/month/{employee_id}", summary="One employee's month, day by day")
async def employee_month(employee_id: uuid.UUID, month: date, current_user: CurrentUser = Depends(report_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).employee_month(employee_id, month)


class PresentDayIn(BaseModel):
    day: date
    employee_ids: list[uuid.UUID] | None = Field(default=None, max_length=1000)
    dry_run: bool = True


class PresentRangeIn(BaseModel):
    employee_id: uuid.UUID
    first_day: date
    last_day: date
    dry_run: bool = True


def _sees_pay(user: CurrentUser) -> bool:
    return bool({Permissions.PAYROLL_VIEW, Permissions.PAYROLL_MANAGE, Permissions.PAYROLL_APPROVE} & set(user.permissions))


def _month_or_now(month: date | None) -> date:
    return (month or now_local().date()).replace(day=1)


@router.post("/present/day", summary="Mark everyone (or the chosen people) present for one day at their own timing. Only EMPTY working days are "
             "filled; nobody already marked, excused or off is touched. dry_run=true (the default) only counts")
async def present_day(payload: PresentDayIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).present_day(payload.day, payload.employee_ids, dry_run=payload.dry_run, actor_id=current_user.id)


@router.post("/present/range", summary="Mark one person present on every EMPTY working day of a date range (at most 62 days, nothing in the "
             "future). dry_run=true (the default) only counts")
async def present_range(payload: PresentRangeIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).present_range(payload.employee_id, payload.first_day, payload.last_day, dry_run=payload.dry_run, actor_id=current_user.id)


@router.get("/month-pay", summary="Everyone's month with their pay: the month's payroll when prepared, otherwise an estimate with the payroll rules (payroll access)")
async def month_with_pay(month: date, current_user: CurrentUser = Depends(report_perm), db=Depends(get_db)) -> dict:
    from app.timekeeping.reports import month_data

    return await month_data(db, month, with_pay=_sees_pay(current_user))


@router.get("/me/pay", summary="My month day by day, with my salary and what is expected after deductions (an estimate until payroll is prepared)")
async def my_pay(month: date | None = None, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.timekeeping.reports import my_data

    return await my_data(db, current_user.id, _month_or_now(month))


def _page(html: str) -> Response:
    from app.timekeeping.reports import PRINT_CSP

    return Response(content=html, media_type="text/html", headers={"Content-Security-Policy": PRINT_CSP, "Cache-Control": "no-store"})


@router.get("/print/month", include_in_schema=True, summary="Printable month report for everyone (pay columns only for payroll access)")
async def print_month(month: date | None = None, current_user: CurrentUser = Depends(report_perm), db=Depends(get_db)) -> Response:
    from app.timekeeping.reports import month_data, render

    return _page(render("print/staff_month.html", **await month_data(db, _month_or_now(month), with_pay=_sees_pay(current_user))))


@router.get("/print/employee/{employee_id}", summary="Printable month for one person: every day with timings, then their pay (pay only for payroll access)")
async def print_employee(employee_id: uuid.UUID, month: date | None = None, current_user: CurrentUser = Depends(report_perm), db=Depends(get_db)) -> Response:
    from app.timekeeping.reports import employee_data, render

    return _page(render("print/staff_employee.html", **await employee_data(db, employee_id, _month_or_now(month), with_pay=_sees_pay(current_user))))


@router.get("/print/day", summary="Printable register for one day: everyone's timing, arrival and leaving, with space to sign")
async def print_day(day: date | None = None, current_user: CurrentUser = Depends(report_perm), db=Depends(get_db)) -> Response:
    from app.timekeeping.reports import day_data, render

    return _page(render("print/staff_day.html", **await day_data(db, day or now_local().date())))


@router.get("/me/print", summary="My own month to print: every day with timings, and my pay")
async def print_me(month: date | None = None, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> Response:
    from app.timekeeping.reports import my_data, render

    return _page(render("print/staff_employee.html", **await my_data(db, current_user.id, _month_or_now(month))))


@router.get("/timings", summary="The default timing, each job role's, and each employee's own")
async def timings(current_user: CurrentUser = Depends(report_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).timings()


@router.put("/timings/default", status_code=204, summary="Change the default timing (administration)")
async def set_default(payload: TimingIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> None:
    await TimekeepingService(db).set_timing("DEFAULT", None, payload.model_dump(), actor_id=current_user.id)


@router.put("/timings/job-roles/{job_role_id}", status_code=204, summary="Set a job role's timing (administration)")
async def set_role(job_role_id: uuid.UUID, payload: TimingIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> None:
    await TimekeepingService(db).set_timing("JOB_ROLE", job_role_id, payload.model_dump(), actor_id=current_user.id)


@router.delete("/timings/job-roles/{job_role_id}", status_code=204, summary="Remove a job role's timing (the default applies)")
async def clear_role(job_role_id: uuid.UUID, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> None:
    await TimekeepingService(db).set_timing("JOB_ROLE", job_role_id, None, actor_id=current_user.id)


@router.put("/timings/employees/{employee_id}", status_code=204, summary="Give one employee their own timing (administration)")
async def set_emp(employee_id: uuid.UUID, payload: TimingIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> None:
    await TimekeepingService(db).set_timing("EMPLOYEE", employee_id, payload.model_dump(), actor_id=current_user.id)


@router.delete("/timings/employees/{employee_id}", status_code=204, summary="Remove an employee's own timing (their job role's applies)")
async def clear_emp(employee_id: uuid.UUID, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> None:
    await TimekeepingService(db).set_timing("EMPLOYEE", employee_id, None, actor_id=current_user.id)

class PeriodIn(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    start_date: date
    end_date: date
    in_time: time
    out_time: time
    day_times: dict[str, list[time]] | None = None
    everyone: bool = False                                  # default timing only: also staff with their own / job role timing


@router.post("/timings/default/periods", status_code=201, summary="Other times for a date range on the default timing (e.g. Ramadan)")
async def add_default_period(payload: PeriodIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).add_period("DEFAULT", None, payload.model_dump(), actor_id=current_user.id)


@router.post("/timings/job-roles/{job_role_id}/periods", status_code=201, summary="Other times for a date range on a job role's timing")
async def add_role_period(job_role_id: uuid.UUID, payload: PeriodIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).add_period("JOB_ROLE", job_role_id, payload.model_dump(), actor_id=current_user.id)


@router.post("/timings/employees/{employee_id}/periods", status_code=201, summary="Other times for a date range on one employee's own timing")
async def add_emp_period(employee_id: uuid.UUID, payload: PeriodIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    return await TimekeepingService(db).add_period("EMPLOYEE", employee_id, payload.model_dump(), actor_id=current_user.id)


@router.delete("/timings/periods/{period_id}", status_code=204, summary="Remove a date range (the usual times apply again)")
async def remove_period(period_id: uuid.UUID, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> None:
    await TimekeepingService(db).remove_period(period_id, actor_id=current_user.id)


# ---------------------------------------------------------------------------
# Leave applications (app/timekeeping/leave.py)
# ---------------------------------------------------------------------------
class LeaveDecideIn(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=300)
    as_kind: str | None = Field(default=None, pattern="^(CASUAL|SICK|UNPAID)$")


@router.get("/leave/me", summary="My leave applications and what is left of my casual (this month) and sick (this year) leave")
async def my_leave(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.timekeeping.leave import LeaveService

    return await LeaveService(db).mine(current_user.id)


@router.post("/leave", status_code=201, summary="Apply for leave (casual, sick or unpaid; sick needs a medical note); the administration decides")
async def apply_leave(kind: str = Form(..., pattern="^(CASUAL|SICK|UNPAID|SHORT)$"), first_day: date = Form(...), last_day: date | None = Form(default=None),
                      reason: str = Form(..., min_length=5, max_length=500), note: UploadFile | None = File(default=None),
                      part: str | None = Form(default=None, pattern="^(FULL|AM|PM)?$"), short_from: time | None = Form(default=None),
                      short_to: time | None = Form(default=None),
                      current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.core.storage import MAX_ATTACHMENT_BYTES
    from app.timekeeping.leave import LeaveService

    file = None
    if note is not None and (note.filename or "").strip():
        file = (note.filename, await note.read(MAX_ATTACHMENT_BYTES + 1), note.content_type)
    return await LeaveService(db).apply(user_id=current_user.id, kind=kind, first=first_day, last=last_day or first_day, reason=reason, note=file,
                                        part=part or None, short_from=short_from, short_to=short_to)


class LeaveRecordIn(BaseModel):
    employee_id: uuid.UUID
    kind: str = Field(pattern="^(CASUAL|SICK|UNPAID|SHORT)$")
    first_day: date
    last_day: date | None = None
    part: str | None = Field(default=None, pattern="^(FULL|AM|PM)$")
    short_from: time | None = None
    short_to: time | None = None
    reason: str = Field(min_length=5, max_length=500)


@router.post("/leave/record", status_code=201, summary="Record leave for someone (half day, short leave or whole days), approved at once -- administration")
async def record_leave(payload: LeaveRecordIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    from app.timekeeping.leave import LeaveService

    return await LeaveService(db).record(employee_id=payload.employee_id, kind=payload.kind, first=payload.first_day, last=payload.last_day,
                                         reason=payload.reason, part=payload.part, short_from=payload.short_from, short_to=payload.short_to,
                                         actor_id=current_user.id)


@router.get("/leave/{request_id}/note", summary="Open the medical note of a leave application (the applicant or the administration)")
async def leave_note(request_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> Response:
    from app.auth.permissions import Permissions as P
    from app.core.storage import SAFE_SERVE_HEADERS, attachment_is_inline, get_file_path
    from app.timekeeping.leave import LeaveService

    can_manage = P.STAFF_ATTENDANCE_MANAGE in (current_user.permissions or [])
    r = await LeaveService(db).note_file(request_id, user_id=current_user.id, can_manage=can_manage)
    path = get_file_path(r.note_key)
    if path is None:
        raise ResourceNotFoundError("The file is no longer available.")
    return Response(content=path.read_bytes(), media_type=r.note_type,
                    headers={"Content-Disposition": f'{"inline" if attachment_is_inline(r.note_type) else "attachment"}; filename="{r.note_name}"',
                             **SAFE_SERVE_HEADERS})


@router.post("/leave/{request_id}/cancel", summary="Withdraw my own application while it is still waiting")
async def cancel_leave(request_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.timekeeping.leave import LeaveService

    return await LeaveService(db).cancel(request_id, user_id=current_user.id)


@router.get("/leave", summary="Leave applications (the waiting ones first) -- administration")
async def list_leave(status: str | None = None, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> list[dict]:
    from app.timekeeping.leave import LeaveService

    return await LeaveService(db).listing(status=status)


@router.post("/leave/{request_id}/decide", summary="Approve (optionally as another kind) or refuse a leave application -- administration")
async def decide_leave(request_id: uuid.UUID, payload: LeaveDecideIn, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.approvals.inbox import check
    from app.timekeeping.leave import LeaveService

    await check(db, "STAFF_LEAVE", current_user, request_id)      # the staff attendance office as always, or whom a rule names
    return await LeaveService(db).decide(request_id, approve=payload.approve, note=payload.note, as_kind=payload.as_kind, actor_id=current_user.id)


class LeaveEndIn(BaseModel):
    from_day: date | None = None                     # the first day back at work (default today)
    reason: str = Field(min_length=5, max_length=300)


@router.post("/leave/{request_id}/end", summary="End approved leave early: from a day on they are expected at work again -- administration")
async def end_leave_early(request_id: uuid.UUID, payload: LeaveEndIn, current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    from app.core.clock import institute_today
    from app.timekeeping.leave import LeaveService

    return await LeaveService(db).end_early(request_id, from_day=payload.from_day or institute_today(), reason=payload.reason, actor_id=current_user.id)


@router.get("/leave/count", summary="How many leave applications wait for a decision (dashboard)")
async def leave_waiting_count(current_user: CurrentUser = Depends(manage_perm), db=Depends(get_db)) -> dict:
    from app.timekeeping.leave import LeaveService

    return {"waiting": await LeaveService(db).waiting_count()}
