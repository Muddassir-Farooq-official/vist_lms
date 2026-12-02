"""Committees API (app/committees/service.py): members and administrators only."""
from __future__ import annotations

import uuid
from datetime import date, time

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, Field

from app.auth.permissions import Permissions
from app.core.database import get_db
from app.core.dependencies import CurrentUser, get_current_user, require_permission

router = APIRouter(prefix="/committees", tags=["committees"])
office = require_permission(Permissions.COMMITTEE_MANAGE)


def _svc(db):
    from app.committees.service import CommitteeService

    return CommitteeService(db)


def _admin(user: CurrentUser) -> bool:
    return Permissions.COMMITTEE_MANAGE in user.permissions


class MemberIn(BaseModel):
    user_id: uuid.UUID | None = None
    employee_code: str | None = Field(default=None, max_length=20)
    role: str = Field(default="MEMBER", pattern="^(CHAIR|SECRETARY|MEMBER)$")


class CommitteeIn(BaseModel):
    name: str = Field(max_length=120)
    purpose: str | None = Field(default=None, max_length=1000)
    is_active: bool | None = None
    members: list[MemberIn] | None = Field(default=None, max_length=100)


async def _resolve(db, payload: CommitteeIn) -> dict:
    from sqlalchemy import func, select

    from app.core.exceptions import ValidationAppError
    from app.employees.models import Employee

    data = payload.model_dump(exclude={"members"})
    if payload.members is not None:
        out = []
        for m in payload.members:
            uid = m.user_id
            if uid is None and m.employee_code:
                uid = (await db.execute(select(Employee.user_id).where(func.upper(Employee.employee_code) == m.employee_code.strip().upper()))).scalar_one_or_none()
                if uid is None:
                    raise ValidationAppError(f"No employee with a login has code {m.employee_code}.")
            if uid is None:
                raise ValidationAppError("Each member needs an employee code.")
            out.append({"user_id": uid, "role": m.role})
        data["members"] = out
    return data


@router.get("", summary="Committees I belong to (administrators: all)")
async def committees(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> list[dict]:
    return await _svc(db).committees(current_user, admin=_admin(current_user))


@router.post("", status_code=201, summary="Make a committee with its members (administration)")
async def add(payload: CommitteeIn, current_user: CurrentUser = Depends(office), db=Depends(get_db)) -> dict:
    return await _svc(db).save(await _resolve(db, payload), committee_id=None, actor_id=current_user.id)


@router.put("/{committee_id}", summary="Change a committee, its members, or close it (administration)")
async def edit(committee_id: uuid.UUID, payload: CommitteeIn, current_user: CurrentUser = Depends(office), db=Depends(get_db)) -> dict:
    return await _svc(db).save(await _resolve(db, payload), committee_id=committee_id, actor_id=current_user.id)


@router.get("/actions/mine", summary="Action items given to me")
async def my_actions(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> list[dict]:
    return await _svc(db).my_actions(current_user)


@router.get("/actions/open", summary="Every open action item (administration)")
async def open_actions(current_user: CurrentUser = Depends(office), db=Depends(get_db)) -> list[dict]:
    return await _svc(db).all_open_actions()


class MeetingIn(BaseModel):
    held_on: date
    start_time: time | None = None
    place: str | None = Field(default=None, max_length=120)
    agenda: str = Field(max_length=20000)


@router.get("/{committee_id}/meetings", summary="A committee's meetings (members)")
async def meetings(committee_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> list[dict]:
    return await _svc(db).meetings(committee_id, current_user, admin=_admin(current_user))


@router.post("/{committee_id}/meetings", status_code=201, summary="Schedule a meeting (chair or secretary; members are told)")
async def schedule(committee_id: uuid.UUID, payload: MeetingIn, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    return await _svc(db).schedule(committee_id, payload.model_dump(), user=current_user, admin=_admin(current_user))


@router.get("/meetings/upcoming", summary="My committees' coming meetings (administrators: all), soonest first")
async def upcoming_meetings(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> list[dict]:
    from app.committees.regular import upcoming

    return await upcoming(db, current_user, admin=_admin(current_user))


@router.get("/meetings/{meeting_id}", summary="A meeting: agenda, minutes, decisions, actions (members)")
async def meeting(meeting_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    return await _svc(db).meeting(meeting_id, current_user, admin=_admin(current_user))


class MinutesIn(BaseModel):
    held_on: date | None = None
    start_time: time | None = None
    place: str | None = Field(default=None, max_length=120)
    agenda: str | None = Field(default=None, max_length=20000)
    minutes: str | None = Field(default=None, max_length=20000)
    decisions: str | None = Field(default=None, max_length=20000)
    attended: str | None = Field(default=None, max_length=2000)


@router.put("/meetings/{meeting_id}", summary="Write or correct the minutes (chair or secretary, until final)")
async def write_minutes(meeting_id: uuid.UUID, payload: MinutesIn, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    return await _svc(db).write_minutes(meeting_id, payload.model_dump(exclude_unset=True), user=current_user, admin=_admin(current_user))


@router.post("/meetings/{meeting_id}/final", summary="Make the minutes final (the chair); they can no longer change")
async def finalise(meeting_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    return await _svc(db).finalise(meeting_id, user=current_user, admin=_admin(current_user))


@router.post("/meetings/{meeting_id}/cancel", summary="Cancel a meeting that has no actions")
async def cancel(meeting_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    return await _svc(db).cancel(meeting_id, user=current_user, admin=_admin(current_user))


@router.get("/meetings/{meeting_id}/pdf", summary="The minutes as a PDF (members)")
async def minutes_pdf(meeting_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> Response:
    body = await _svc(db).minutes_pdf(meeting_id, current_user, admin=_admin(current_user))
    return Response(content=body, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="minutes.pdf"', "Cache-Control": "no-store"})


class ActionIn(BaseModel):
    title: str = Field(max_length=300)
    owner_id: uuid.UUID | None = None
    owner_code: str | None = Field(default=None, max_length=20)
    due_on: date


@router.post("/meetings/{meeting_id}/actions", status_code=201, summary="Give someone an action (chair or secretary)")
async def add_action(meeting_id: uuid.UUID, payload: ActionIn, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from sqlalchemy import func, select

    from app.core.exceptions import ValidationAppError
    from app.employees.models import Employee

    owner = payload.owner_id
    if owner is None and payload.owner_code:
        owner = (await db.execute(select(Employee.user_id).where(func.upper(Employee.employee_code) == payload.owner_code.strip().upper()))).scalar_one_or_none()
    if owner is None:
        raise ValidationAppError("Choose who does it (an employee with a login).")
    return await _svc(db).add_action(meeting_id, title=payload.title, owner_id=owner, due_on=payload.due_on, user=current_user, admin=_admin(current_user))


class ActionUpdateIn(BaseModel):
    status: str = Field(pattern="^(OPEN|DONE|DROPPED)$")
    note: str | None = Field(default=None, max_length=500)
    due_on: date | None = None


@router.post("/actions/{action_id}", summary="Mark an action done (its owner), or drop / move it (chair or secretary)")
async def update_action(action_id: uuid.UUID, payload: ActionUpdateIn, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    return await _svc(db).update_action(action_id, status=payload.status, note=payload.note, due_on=payload.due_on, user=current_user, admin=_admin(current_user))


# ---------------------------------------------------------------------- 1.89: regular meetings, I will come, photos, people
class ScheduleIn(BaseModel):
    weeks: list[int] = Field(min_length=1, max_length=4)                     # 1-4, or -1 for the last week
    weekday: str = Field(max_length=10)
    time: str = Field(max_length=5)
    place: str | None = Field(default=None, max_length=120)
    agenda: str | None = Field(default=None, max_length=2000)


@router.put("/{committee_id}/schedule", summary="Set regular meetings, e.g. the 1st and 3rd Thursday at 11:00 (chair, secretary or administration)")
async def set_schedule(committee_id: uuid.UUID, payload: ScheduleIn, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.committees.models import Committee
    from app.committees.regular import clean_schedule, describe, plan
    from app.committees.service import _notify
    from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError

    svc = _svc(db)
    await svc._must_run(committee_id, current_user, admin=_admin(current_user))
    c = await db.get(Committee, committee_id)
    if c is None:
        raise ResourceNotFoundError("Committee not found.")
    if not c.is_active:
        raise BusinessRuleViolationError("This committee is closed.")
    new = clean_schedule(payload.model_dump())
    changed = new != c.schedule
    c.schedule = new
    await plan(db, c, replan=changed)                                       # the same rule again: nothing moves
    upcoming = await _upcoming_of(db, c.id)
    from sqlalchemy import select

    from app.committees.models import CommitteeMember

    members = (await db.execute(select(CommitteeMember.user_id).where(CommitteeMember.committee_id == c.id))).scalars().all()
    nxt = f" Next: {upcoming[0]['held_on']:%a %d %b}." if upcoming else ""
    await _notify(db, [u for u in members if u != current_user.id], title=f"{c.name}: regular meetings",
                  message=f"{describe(c.schedule)}.{nxt}", link="/dashboard/my-committees")
    return {"schedule": c.schedule, "schedule_text": describe(c.schedule), "meetings": upcoming}


@router.delete("/{committee_id}/schedule", summary="Stop regular meetings (future ones nobody started on are taken off)")
async def stop_schedule(committee_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.committees.models import Committee
    from app.committees.regular import clear_future

    await _svc(db)._must_run(committee_id, current_user, admin=_admin(current_user))
    c = await db.get(Committee, committee_id)
    await clear_future(db, c)
    return {"schedule": None}


async def _upcoming_of(db, committee_id) -> list[dict]:
    from sqlalchemy import select

    from app.committees.models import CommitteeMeeting
    from app.core.clock import institute_today

    rows = (await db.execute(select(CommitteeMeeting).where(CommitteeMeeting.committee_id == committee_id, CommitteeMeeting.status == "SCHEDULED",
                                                            CommitteeMeeting.held_on >= institute_today()).order_by(CommitteeMeeting.held_on))).scalars().all()
    return [{"id": m.id, "held_on": m.held_on, "planned_on": m.planned_on} for m in rows]


class ConfirmIn(BaseModel):
    coming: bool = True


@router.post("/meetings/{meeting_id}/confirm", summary="I have read the agenda and will come (members); fewer reminders after it")
async def confirm_meeting(meeting_id: uuid.UUID, payload: ConfirmIn, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.committees.regular import confirm

    return await confirm(db, meeting_id, current_user, coming=payload.coming)


@router.post("/meetings/{meeting_id}/photos", status_code=201, summary="Keep a photo with the meeting (chair or secretary, until final)")
async def add_meeting_photo(meeting_id: uuid.UUID, file: UploadFile = File(...), caption: str | None = Form(default=None, max_length=200),
                            current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.committees.models import CommitteeMeeting
    from app.committees.regular import add_photo
    from app.core.exceptions import ResourceNotFoundError

    m = await db.get(CommitteeMeeting, meeting_id)
    if m is None:
        raise ResourceNotFoundError("Meeting not found.")
    await _svc(db)._must_run(m.committee_id, current_user, admin=_admin(current_user))
    content = await file.read()
    return await add_photo(db, meeting_id, content=content, file_name=file.filename or "photo.jpg", content_type=file.content_type,
                           caption=caption, user=current_user)


async def _photo(db, photo_id, user, *, run: bool):
    from app.committees.models import CommitteeMeeting, MeetingPhoto
    from app.core.exceptions import ResourceNotFoundError

    p = await db.get(MeetingPhoto, photo_id)
    if p is None:
        raise ResourceNotFoundError("Photo not found.")
    m = await db.get(CommitteeMeeting, p.meeting_id)
    svc = _svc(db)
    if run:
        await svc._must_run(m.committee_id, user, admin=_admin(user))
    else:
        await svc._must_see(m.committee_id, user, admin=_admin(user))
    return p


@router.get("/photos/{photo_id}", summary="A meeting photo (members)")
async def meeting_photo(photo_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> Response:
    from app.core.exceptions import ResourceNotFoundError
    from app.core.storage import SAFE_SERVE_HEADERS, get_file_path

    p = await _photo(db, photo_id, current_user, run=False)
    path = get_file_path(p.storage_key)
    if path is None:
        raise ResourceNotFoundError("The photo file is missing.")
    return Response(content=path.read_bytes(), media_type=p.content_type, headers={**SAFE_SERVE_HEADERS, "Cache-Control": "private, max-age=3600"})


@router.delete("/photos/{photo_id}", status_code=204, summary="Remove a meeting photo (chair or secretary, until final)")
async def delete_meeting_photo(photo_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> Response:
    from app.committees.regular import remove_photo

    await _photo(db, photo_id, current_user, run=True)
    await remove_photo(db, photo_id)
    return Response(status_code=204)


@router.get("/people", summary="Find staff by name or employee code (members and action owners)")
async def find_people(q: str = "", current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> list[dict]:
    from sqlalchemy import select

    from app.committees.models import CommitteeMember
    from app.committees.regular import people
    from app.core.exceptions import AuthorizationError

    if not _admin(current_user):
        runs = (await db.execute(select(CommitteeMember.committee_id).where(CommitteeMember.user_id == current_user.id,
                                                                            CommitteeMember.role.in_(("CHAIR", "SECRETARY"))).limit(1))).first()
        if runs is None:
            raise AuthorizationError("Only the administration, or a committee's chair or secretary, can look staff up here.")
    return await people(db, q)
