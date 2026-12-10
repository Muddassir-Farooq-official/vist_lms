"""Activity records API (app/activities/service.py holds the rules)."""
from __future__ import annotations

import re
import uuid
from datetime import date, time
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.activities.models import Activity, ActivityFile, ActivityPhoto
from app.activities.service import STATUS_LABEL, ActivityService, _has, may_see_all
from app.auth.permissions import Permissions as P
from app.core.database import get_db
from app.core.dependencies import CurrentUser, require_any_permission, require_permission
from app.core.exceptions import ResourceNotFoundError, ValidationAppError
from app.core.storage import SAFE_SERVE_HEADERS, attachment_is_inline, get_file_path

router = APIRouter(prefix="/activities", tags=["activities"])
anyone = require_any_permission(P.ACTIVITY_VIEW, P.ACTIVITY_RECORD, P.ACTIVITY_APPROVE, P.ACTIVITY_VERIFY)
recorder = require_any_permission(P.ACTIVITY_RECORD, P.ACTIVITY_VERIFY)
verifier = require_permission(P.ACTIVITY_VERIFY)
MAX_UPLOAD = 16 * 1024 * 1024


class Guest(BaseModel):
    name: str = Field(max_length=120)
    designation: str | None = Field(default=None, max_length=120)
    organisation: str | None = Field(default=None, max_length=150)
    phone: str | None = Field(default=None, max_length=30)


class Audience(BaseModel):
    program_id: uuid.UUID
    semester: int | None = Field(default=None, ge=1, le=16)


class ActivityIn(BaseModel):
    type_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=200)
    start_date: date | None = None
    end_date: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    off_campus: bool | None = None
    venue: str | None = Field(default=None, max_length=200)
    department: str | None = Field(default=None, max_length=100)
    committee_id: uuid.UUID | None = None
    audience: list[Audience] | None = None
    students_count: int | None = Field(default=None, ge=0, le=100000)
    staff_count: int | None = Field(default=None, ge=0, le=10000)
    guests_count: int | None = Field(default=None, ge=0, le=10000)
    about: str | None = Field(default=None, max_length=5000)
    report: str | None = Field(default=None, max_length=20000)
    budget: Decimal | None = Field(default=None, ge=0, le=Decimal("99999999"))
    spent: Decimal | None = Field(default=None, ge=0, le=Decimal("99999999"))
    expense_ref: str | None = Field(default=None, max_length=60)
    record_students: bool | None = None
    show_on_portal: bool | None = None
    transport: str | None = Field(default=None, max_length=150)
    timings: str | None = Field(default=None, max_length=100)
    emergency_contact: str | None = Field(default=None, max_length=150)
    parents_consent: bool | None = None
    coordinator_ids: list[uuid.UUID] | None = None
    guests: list[Guest] | None = None
    on_calendar: bool | None = None
    submit: bool = False                    # create: send it on at once (planned / for approval / held)
    reason: str | None = Field(default=None, max_length=300)     # changing a verified record

    def fields(self) -> dict:
        d = self.model_dump(exclude_unset=True, exclude={"submit", "reason", "on_calendar"})
        if "audience" in d:
            d["audience"] = [{"program_id": str(x["program_id"]), "semester": x.get("semester")} for x in d["audience"] or []]
        if "guests" in d and d["guests"] is not None:
            d["guests"] = [dict(g) for g in d["guests"]]
        return d


class DecideIn(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=500)


class ReasonIn(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class PhotoIn(BaseModel):
    caption: str | None = Field(default=None, max_length=200)
    cover: bool | None = None


class LinkIn(BaseModel):
    url: str = Field(max_length=500)
    label: str | None = Field(default=None, max_length=150)
    reason: str | None = Field(default=None, max_length=300)


class Participant(BaseModel):
    student_id: uuid.UUID
    role: str = Field(default="PARTICIPANT", max_length=12)


class ParticipantsIn(BaseModel):
    rows: list[Participant] = Field(max_length=3000)
    reason: str | None = Field(default=None, max_length=300)


class RollsIn(BaseModel):
    text: str = Field(max_length=60000)


class TypeIn(BaseModel):
    name: str = Field(max_length=60)
    checklist: list[str] = Field(default_factory=list, max_length=30)
    min_photos: int = Field(default=3, ge=0, le=60)
    needs_approval: bool = True
    on_portal: bool = True
    active: bool = True


class KindIn(BaseModel):
    label: str = Field(max_length=80)


def _svc(db) -> ActivityService:
    return ActivityService(db)


def _disposition(name: str, inline: bool) -> str:
    safe = re.sub(r'[^A-Za-z0-9._ -]+', "_", name or "file")[:120] or "file"
    return f'{"inline" if inline else "attachment"}; filename="{safe}"'


# ---------------------------------------------------------------------- reference data
@router.get("/meta", summary="Types, evidence kinds, programs, departments and what I may do")
async def meta(current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    from app.committees.models import Committee
    from app.employees.models import Employee
    from app.programs.models import Program

    svc = _svc(db)
    types = await svc.types()
    kinds = await svc.kinds()
    programs = (await db.execute(select(Program).order_by(Program.name))).scalars().all()
    depts = sorted({d for (d,) in (await db.execute(select(Employee.department).where(Employee.department.is_not(None)).distinct())).all() if d}
                   | {d for (d,) in (await db.execute(select(Activity.department).where(Activity.department.is_not(None)).distinct())).all() if d})
    committees = (await db.execute(select(Committee).order_by(Committee.name))).scalars().all()
    years = sorted({(d.year if d.month >= 7 else d.year - 1) for (d,) in (await db.execute(select(Activity.start_date).distinct())).all()}, reverse=True)
    return {"types": [{"id": str(t.id), "name": t.name, "checklist": t.checklist, "min_photos": t.min_photos, "needs_approval": t.needs_approval,
                       "on_portal": t.on_portal, "active": t.active} for t in types],
            "kinds": [{"code": k.code, "label": k.label, "built_in": k.built_in} for k in kinds],
            "programs": [{"id": str(p.id), "name": p.name, "code": getattr(p, "code", None)} for p in programs],
            "departments": depts, "committees": [{"id": str(c.id), "name": c.name} for c in committees],
            "years": years, "statuses": STATUS_LABEL,
            "can": {"record": _has(current_user, P.ACTIVITY_RECORD) or _has(current_user, P.ACTIVITY_VERIFY),
                    "approve": _has(current_user, P.ACTIVITY_APPROVE), "verify": _has(current_user, P.ACTIVITY_VERIFY)}}


@router.get("/staff", summary="Find staff to name as coordinators")
async def find_staff(q: str = Query(min_length=2, max_length=60), current_user: CurrentUser = Depends(recorder), db=Depends(get_db)) -> list[dict]:
    from app.employees.models import Employee

    like = f"%{q.strip()}%"
    rows = (await db.execute(select(Employee).where(func.concat(Employee.first_name, " ", Employee.last_name).ilike(like)).limit(20))).scalars()
    return [{"id": str(e.id), "name": f"{e.first_name} {e.last_name}".strip(), "department": e.department} for e in rows]


@router.get("/students", summary="Find students who took part (name or roll number)")
async def find_students(q: str = Query(min_length=2, max_length=60), current_user: CurrentUser = Depends(recorder), db=Depends(get_db)) -> list[dict]:
    return await _svc(db).search_students(q)


@router.post("/match-rolls", summary="Roll numbers pasted from an attendance sheet -> students")
async def match_rolls(payload: RollsIn, current_user: CurrentUser = Depends(recorder), db=Depends(get_db)) -> dict:
    return await _svc(db).match_rolls(payload.text)


# ---------------------------------------------------------------------- records
# ------------------------------------------------------------------ for an inspection
def _ids(raw: str | None) -> list[uuid.UUID] | None:
    if not raw:
        return None
    try:
        return [uuid.UUID(x) for x in raw.split(",") if x.strip()][:300]
    except ValueError:
        raise ValidationAppError("Choose the activities again.") from None


@router.get("/summary", summary="The year at a glance: by type, department and month (format=csv for a spreadsheet)")
async def year_summary(year: str | None = None, format: str | None = None, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)):
    from app.activities.pack import summary_csv
    from app.activities.pack import year_summary as build

    s = await build(db, current_user, year)
    if format == "csv":
        return Response(content="\ufeff" + summary_csv(s), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="activities-{s["year"]}-{s["year"] + 1}.csv"', "Cache-Control": "no-store"})
    return s


async def _pack(db, user, year, type_id, department, verified_only, ids, photos):
    from app.activities.pack import gather

    return await gather(db, user, year=year, type_id=type_id, department=department, verified_only=verified_only, ids=_ids(ids),
                        photos_each=photos)


@router.get("/inspection.pdf", summary="The inspection pack: summary, index and one page per activity with its photos")
async def inspection_pdf(year: str | None = None, type_id: uuid.UUID | None = None, department: str | None = None, verified_only: bool = False,
                         ids: str | None = None, photos: int = Query(default=4, ge=0, le=12),
                         current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> Response:
    from starlette.concurrency import run_in_threadpool

    from app.activities.pack import render_pdf

    pack = await _pack(db, current_user, year, type_id, department, verified_only, ids, photos)
    pdf = await run_in_threadpool(render_pdf, pack)
    await _log_pack(db, current_user, "PDF", pack)
    return Response(content=pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="activity-records-{pack["generated_on"]:%Y-%m-%d}.pdf"', "Cache-Control": "no-store",
        **SAFE_SERVE_HEADERS})


@router.get("/inspection.zip", summary="The same pack with every photo and file, one folder per activity")
async def inspection_zip(year: str | None = None, type_id: uuid.UUID | None = None, department: str | None = None, verified_only: bool = False,
                         ids: str | None = None, photos: int = Query(default=4, ge=0, le=12),
                         current_user: CurrentUser = Depends(anyone), db=Depends(get_db)):
    import os
    import tempfile

    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask
    from starlette.concurrency import run_in_threadpool

    from app.activities.pack import render_pdf, render_zip

    pack = await _pack(db, current_user, year, type_id, department, verified_only, ids, photos)
    pdf = await run_in_threadpool(render_pdf, pack)
    import glob
    import time

    for old in glob.glob(os.path.join(tempfile.gettempdir(), "activities-*.zip")):     # left by a download that was dropped
        try:
            if time.time() - os.path.getmtime(old) > 3600:
                os.unlink(old)
        except OSError:
            pass
    fd, path = tempfile.mkstemp(prefix="activities-", suffix=".zip")
    os.close(fd)
    try:
        await run_in_threadpool(render_zip, pack, pdf, path)
    except Exception:
        os.unlink(path)
        raise
    await _log_pack(db, current_user, "ZIP", pack)
    return FileResponse(path, media_type="application/zip", filename=f"activity-records-{pack['generated_on']:%Y-%m-%d}.zip",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
                        background=BackgroundTask(os.unlink, path))


async def _log_pack(db, user, what: str, pack: dict) -> None:
    from app.audit.service import AuditService

    await AuditService(db).log(actor_user_id=user.id, action="ACTIVITY_PACK_DOWNLOADED", entity_type="activity", entity_id=None,
                               metadata={"format": what, "scope": pack["scope"], "activities": len(pack["items"])})


@router.get("", summary="Activities, newest first, with filters and this year's figures")
async def list_activities(q: str | None = Query(default=None, max_length=80), year: str | None = Query(default=None, max_length=4),
                          type_id: uuid.UUID | None = None, department: str | None = Query(default=None, max_length=100),
                          status: str | None = Query(default=None, max_length=10), missing: bool = False, mine: bool = False,
                          current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    return await _svc(db).list(user=current_user, q=q, year=year, type_id=type_id, department=department, status=status,
                               missing_only=missing, mine=mine)


@router.post("", status_code=201, summary="Add an activity (as a draft, or sent on at once)")
async def create_activity(payload: ActivityIn, current_user: CurrentUser = Depends(recorder), db=Depends(get_db)) -> dict:
    svc = _svc(db)
    a = await svc.create(payload.fields(), user=current_user)
    if payload.on_calendar:
        await svc.put_on_calendar(a.id, on=True, user=current_user)
    if payload.submit:
        a = await svc.submit(a.id, user=current_user)
    return {"id": str(a.id), "number": a.number, "status": a.status}


@router.get("/{activity_id}", summary="One activity with its evidence, people and history")
async def get_activity(activity_id: uuid.UUID, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    return await _svc(db).detail(activity_id, user=current_user)


@router.patch("/{activity_id}", summary="Change an activity (a verified one only by a verifier, with a reason)")
async def update_activity(activity_id: uuid.UUID, payload: ActivityIn, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    svc = _svc(db)
    a = await svc.update(activity_id, payload.fields(), user=current_user, reason=payload.reason)
    if payload.on_calendar is not None:
        await svc.put_on_calendar(a.id, on=payload.on_calendar, user=current_user)
    return {"id": str(a.id), "status": a.status}


@router.post("/{activity_id}/submit", summary="Send a draft on: for approval, planned, or held (a past date)")
async def submit_activity(activity_id: uuid.UUID, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    a = await _svc(db).submit(activity_id, user=current_user)
    return {"status": a.status}


@router.post("/{activity_id}/decide", summary="Approve a proposed activity, or return it with a note")
async def decide_activity(activity_id: uuid.UUID, payload: DecideIn, current_user: CurrentUser = Depends(require_permission(P.ACTIVITY_APPROVE)),
                          db=Depends(get_db)) -> dict:
    a = await _svc(db).decide(activity_id, approve=payload.approve, note=payload.note, user=current_user)
    return {"status": a.status}


@router.post("/{activity_id}/held", summary="Mark a planned activity as held")
async def held_activity(activity_id: uuid.UUID, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    a = await _svc(db).mark_held(activity_id, user=current_user)
    return {"status": a.status}


@router.post("/{activity_id}/verify", summary="Verify and lock (a reason is needed if evidence is missing)")
async def verify_activity(activity_id: uuid.UUID, payload: ReasonIn, current_user: CurrentUser = Depends(verifier), db=Depends(get_db)) -> dict:
    a = await _svc(db).verify(activity_id, user=current_user, reason=payload.reason)
    return {"status": a.status}


@router.post("/{activity_id}/archive", summary="Archive instead of deleting (with a reason)")
async def archive_activity(activity_id: uuid.UUID, payload: ReasonIn, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    a = await _svc(db).archive(activity_id, reason=payload.reason or "", user=current_user)
    return {"status": a.status}


# ---------------------------------------------------------------------- photos
@router.post("/{activity_id}/photos", status_code=201, summary="Add a photo (shrunk automatically)")
async def add_photo(activity_id: uuid.UUID, file: UploadFile = File(...), caption: str | None = Form(default=None, max_length=200),
                    reason: str | None = Form(default=None, max_length=300), current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    content = await file.read(MAX_UPLOAD + 1)
    p = await _svc(db).add_photo(activity_id, content=content, file_name=file.filename or "photo.jpg", content_type=file.content_type,
                                 caption=caption, user=current_user, reason=reason)
    return {"id": str(p.id), "is_cover": p.is_cover}


@router.patch("/photos/{photo_id}", summary="Change a photo's caption, or make it the cover")
async def edit_photo(photo_id: uuid.UUID, payload: PhotoIn, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    p = await _svc(db).update_photo(photo_id, caption=payload.caption, cover=payload.cover, user=current_user)
    return {"id": str(p.id), "is_cover": p.is_cover}


@router.delete("/photos/{photo_id}", status_code=204, summary="Remove a photo (kept in the archive)")
async def delete_photo(photo_id: uuid.UUID, reason: str | None = Query(default=None, max_length=300), current_user: CurrentUser = Depends(anyone),
                       db=Depends(get_db)) -> Response:
    await _svc(db).remove_photo(photo_id, user=current_user, reason=reason)
    return Response(status_code=204)


@router.get("/photos/{photo_id}", summary="A photo")
async def get_photo(photo_id: uuid.UUID, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> Response:
    p = await db.get(ActivityPhoto, photo_id)
    if p is None or not may_see_all(current_user):
        raise ResourceNotFoundError("Photo not found.")
    path = get_file_path(p.storage_key)
    if path is None:
        raise ResourceNotFoundError("The photo file is missing.")
    return Response(content=path.read_bytes(), media_type=p.content_type, headers={**SAFE_SERVE_HEADERS, "Cache-Control": "private, max-age=3600"})


# ---------------------------------------------------------------------- files, links
@router.post("/{activity_id}/files", status_code=201, summary="Add a file, saying what it is (it ticks the checklist)")
async def add_file(activity_id: uuid.UUID, kind: str = Form(max_length=40), file: UploadFile = File(...),
                   reason: str | None = Form(default=None, max_length=300), current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    content = await file.read(MAX_UPLOAD + 1)
    f = await _svc(db).add_file(activity_id, kind=kind, content=content, file_name=file.filename or "file", content_type=file.content_type,
                                user=current_user, reason=reason)
    return {"id": str(f.id), "file_name": f.file_name}


@router.delete("/files/{file_id}", status_code=204, summary="Remove a file (kept in the archive)")
async def delete_file_(file_id: uuid.UUID, reason: str | None = Query(default=None, max_length=300), current_user: CurrentUser = Depends(anyone),
                       db=Depends(get_db)) -> Response:
    await _svc(db).remove_file(file_id, user=current_user, reason=reason)
    return Response(status_code=204)


@router.get("/files/{file_id}", summary="Download a file")
async def get_file(file_id: uuid.UUID, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> Response:
    f = await db.get(ActivityFile, file_id)
    if f is None or not may_see_all(current_user):
        raise ResourceNotFoundError("File not found.")
    path = get_file_path(f.storage_key)
    if path is None:
        raise ResourceNotFoundError("The file is no longer available.")
    return Response(content=path.read_bytes(), media_type=f.content_type,
                    headers={"Content-Disposition": _disposition(f.file_name, attachment_is_inline(f.content_type)), **SAFE_SERVE_HEADERS})


@router.post("/{activity_id}/links", status_code=201, summary="Add a video or album link")
async def add_link(activity_id: uuid.UUID, payload: LinkIn, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    lk = await _svc(db).add_link(activity_id, url=payload.url, label=payload.label, user=current_user, reason=payload.reason)
    return {"id": str(lk.id)}


@router.delete("/links/{link_id}", status_code=204, summary="Remove a link")
async def delete_link(link_id: uuid.UUID, reason: str | None = Query(default=None, max_length=300), current_user: CurrentUser = Depends(anyone),
                      db=Depends(get_db)) -> Response:
    await _svc(db).remove_link(link_id, user=current_user, reason=reason)
    return Response(status_code=204)


@router.put("/{activity_id}/participants", summary="The students who took part, with their role")
async def set_participants(activity_id: uuid.UUID, payload: ParticipantsIn, current_user: CurrentUser = Depends(anyone), db=Depends(get_db)) -> dict:
    n = await _svc(db).set_participants(activity_id, rows=[r.model_dump() for r in payload.rows], user=current_user, reason=payload.reason)
    return {"count": n}


# ---------------------------------------------------------------------- settings
@router.post("/types", status_code=201, summary="Add an activity type with its evidence checklist")
async def add_type(payload: TypeIn, current_user: CurrentUser = Depends(verifier), db=Depends(get_db)) -> dict:
    t = await _svc(db).save_type(payload.model_dump(), type_id=None, actor_id=current_user.id)
    return {"id": str(t.id)}


@router.put("/types/{type_id}", summary="Change a type: name, checklist, minimum photos, defaults, in use")
async def edit_type(type_id: uuid.UUID, payload: TypeIn, current_user: CurrentUser = Depends(verifier), db=Depends(get_db)) -> dict:
    t = await _svc(db).save_type(payload.model_dump(), type_id=type_id, actor_id=current_user.id)
    return {"id": str(t.id)}


@router.post("/kinds", status_code=201, summary="Add your own evidence item (a kind of file)")
async def add_kind(payload: KindIn, current_user: CurrentUser = Depends(verifier), db=Depends(get_db)) -> dict:
    k = await _svc(db).add_kind(payload.label, actor_id=current_user.id)
    return {"code": k.code, "label": k.label}

