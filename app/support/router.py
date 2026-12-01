"""Support tickets (app/support/models.py).

/api/v1/support/tickets            GET  the institute's tickets (administrators);  POST  report a problem
/api/v1/support/tickets/{id}       GET  one, with its conversation and screenshot
/api/v1/support/tickets/{id}/reply POST add to it (it goes back to the provider);  /close  POST  mark it solved
/internal/console/tickets          GET  (owner console) tickets changed since ?since=ISO, with everything
/internal/console/tickets/{id}/reply  POST  (owner console) the provider's answer; the administrators are notified
"""
from __future__ import annotations

import base64
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.database import get_db
from app.core.dependencies import CurrentUser, get_current_user
from app.licence.router import console_only
from app.support.models import SupportTicket

router = APIRouter(prefix="/support", tags=["support"])
internal = APIRouter(prefix="/internal/console", tags=["owner console"], include_in_schema=False, dependencies=[Depends(console_only)])
SHOT_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$")
SHOT_MAX = 1_500_000


def admin(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if "ADMIN" not in current_user.roles:
        raise HTTPException(status_code=403, detail="Only administrators report problems to the portal provider.")
    return current_user


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _check_shot(data: str | None) -> str | None:
    if not data:
        return None
    if not SHOT_RE.match(data):
        raise HTTPException(status_code=422, detail="The screenshot must be a PNG, JPG or WEBP picture.")
    raw = base64.b64decode(data.split(",", 1)[1], validate=True)
    if len(raw) > SHOT_MAX:
        raise HTTPException(status_code=422, detail="The screenshot is too big (1.5 MB at most).")
    ok = raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[:3] == b"\xff\xd8\xff" or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
    if not ok:
        raise HTTPException(status_code=422, detail="That file is not a picture.")
    return data


def _out(t: SupportTicket, full: bool = False) -> dict:
    d = {"id": t.id, "number": t.number, "subject": t.subject, "status": t.status, "page": t.page, "created_at": t.created_at,
         "updated_at": t.updated_at, "messages": t.messages or [], "has_screenshot": bool(t.screenshot)}
    if full:
        d["screenshot"] = t.screenshot
        d["browser"] = t.browser
    return d


async def _get(db, tid: uuid.UUID) -> SupportTicket:
    t = await db.get(SupportTicket, tid)
    if t is None:
        raise HTTPException(status_code=404, detail="No such ticket.")
    return t


class TicketIn(BaseModel):
    subject: str = Field(min_length=3, max_length=160)
    message: str = Field(min_length=3, max_length=4000)
    page: str | None = Field(default=None, max_length=300)
    browser: str | None = Field(default=None, max_length=300)
    screenshot: str | None = Field(default=None, max_length=2_100_000)


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.get("/tickets")
async def tickets(current_user: CurrentUser = Depends(admin), db=Depends(get_db)) -> dict:
    rows = (await db.execute(select(SupportTicket).order_by(SupportTicket.updated_at.desc()).limit(200))).scalars().all()
    return {"items": [_out(t) for t in rows]}


@router.post("/tickets", status_code=201)
async def report(body: TicketIn, current_user: CurrentUser = Depends(admin), db=Depends(get_db)) -> dict:
    shot = _check_shot(body.screenshot)
    n = int((await db.execute(select(func.coalesce(func.max(SupportTicket.number), 0)))).scalar_one()) + 1
    t = SupportTicket(number=n, subject=body.subject.strip(), status="OPEN", page=body.page, browser=body.browser, screenshot=shot,
                      messages=[{"from": "institute", "by": current_user.username, "at": _now().isoformat(), "text": body.message.strip()}],
                      created_by=current_user.id, created_at=_now(), updated_at=_now())
    db.add(t)
    await db.flush()
    return _out(t, True)


@router.get("/tickets/{tid}")
async def one(tid: uuid.UUID, current_user: CurrentUser = Depends(admin), db=Depends(get_db)) -> dict:
    return _out(await _get(db, tid), True)


@router.post("/tickets/{tid}/reply")
async def reply(tid: uuid.UUID, body: ReplyIn, current_user: CurrentUser = Depends(admin), db=Depends(get_db)) -> dict:
    t = await _get(db, tid)
    t.messages = [*(t.messages or []), {"from": "institute", "by": current_user.username, "at": _now().isoformat(), "text": body.text.strip()}]
    t.status, t.updated_at = "OPEN", _now()
    return _out(t, True)


@router.post("/tickets/{tid}/close")
async def close(tid: uuid.UUID, current_user: CurrentUser = Depends(admin), db=Depends(get_db)) -> dict:
    t = await _get(db, tid)
    t.messages = [*(t.messages or []), {"from": "institute", "by": current_user.username, "at": _now().isoformat(), "text": "(marked solved)"}]
    t.status, t.updated_at = "CLOSED", _now()
    return _out(t, True)


# ---------------------------------------------------------------------- the owner console
@internal.get("/tickets")
async def console_tickets(since: str | None = None, db=Depends(get_db)) -> dict:
    q = select(SupportTicket).order_by(SupportTicket.updated_at.desc()).limit(200)
    if since:
        try:
            q = q.where(SupportTicket.updated_at > datetime.fromisoformat(since))
        except ValueError:
            pass
    return {"items": [_out(t, True) for t in (await db.execute(q)).scalars().all()]}


class ProviderReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    close: bool = False


@internal.post("/tickets/{tid}/reply")
async def console_reply(tid: uuid.UUID, body: ProviderReplyIn, db=Depends(get_db)) -> dict:
    from app.notifications.models import NotificationCategory
    from app.notifications.service import create_notification
    from app.licence.console_ops import _admin_users

    t = await _get(db, tid)
    t.messages = [*(t.messages or []), {"from": "provider", "by": "Portal provider", "at": _now().isoformat(), "text": body.text.strip()}]
    t.status, t.updated_at = ("CLOSED" if body.close else "ANSWERED"), _now()
    for u in await _admin_users(db):
        if u.is_active:
            await create_notification(db, user_id=u.id, category=NotificationCategory.GENERAL,
                                      title=f"Support ticket #{t.number} answered", message=body.text.strip()[:300],
                                      link="/dashboard/admin/support")
    return _out(t, True)
