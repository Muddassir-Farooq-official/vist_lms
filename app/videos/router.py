"""Training videos (app/videos/models.py).

/api/v1/videos                  GET  the videos I may watch (administrators: all)
/api/v1/videos/manage           GET  administrators: every video with who sees it, and the roles to choose from
/api/v1/videos/{id}/audience    PUT  administrators: which roles see it (newly added roles are notified)
/internal/console/videos        PUT  (owner console) the full list; who-sees-what set here is kept
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.database import get_db
from app.core.dependencies import CurrentUser, get_current_user
from app.licence.router import console_only
from app.videos.models import TrainingVideo

router = APIRouter(prefix="/videos", tags=["videos"])
internal = APIRouter(prefix="/internal/console", tags=["owner console"], include_in_schema=False, dependencies=[Depends(console_only)])
YT = re.compile(r"^[A-Za-z0-9_-]{11}$")
NOTIFY_MAX = 5000


def _out(v: TrainingVideo, admin: bool = False) -> dict:
    d = {"id": v.id, "title": v.title, "description": v.description, "youtube_id": v.youtube_id}
    if admin:
        d["roles"] = v.roles or []
    return d


async def _all(db) -> list[TrainingVideo]:
    return list((await db.execute(select(TrainingVideo).order_by(TrainingVideo.position, TrainingVideo.id))).scalars().all())


@router.get("")
async def mine(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    roles = set(current_user.roles)
    admin = "ADMIN" in roles
    return {"items": [_out(v) for v in await _all(db) if admin or roles & set(v.roles or [])]}


def _admin(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if "ADMIN" not in current_user.roles:
        raise HTTPException(status_code=403, detail="Only administrators choose who sees the training videos.")
    return current_user


@router.get("/manage")
async def manage(current_user: CurrentUser = Depends(_admin), db=Depends(get_db)) -> dict:
    from app.auth.models import Role

    roles = (await db.execute(select(Role).order_by(Role.name))).scalars().all()
    return {"items": [_out(v, True) for v in await _all(db)],
            "roles": [{"code": r.code, "name": r.name} for r in roles if r.code != "ADMIN"]}


class AudienceIn(BaseModel):
    roles: list[str] = Field(default=[], max_length=40)
    notify: bool = True


@router.put("/{video_id}/audience")
async def audience(video_id: int, body: AudienceIn, current_user: CurrentUser = Depends(_admin), db=Depends(get_db)) -> dict:
    from app.audit.service import AuditService
    from app.auth.models import Role, User, UserRole
    from app.notifications.models import NotificationCategory
    from app.notifications.service import create_notification

    v = await db.get(TrainingVideo, video_id)
    if v is None:
        raise HTTPException(status_code=404, detail="No such video.")
    known = set((await db.execute(select(Role.code))).scalars().all())
    new = sorted(set(body.roles) & known - {"ADMIN"})
    added = set(new) - set(v.roles or [])
    v.roles = new
    told = 0
    if added and body.notify:
        ids = (await db.execute(select(User.id).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
                                .where(Role.code.in_(added), User.is_active.is_(True)).distinct().limit(NOTIFY_MAX))).scalars().all()
        for uid in ids:
            await create_notification(db, user_id=uid, category=NotificationCategory.GENERAL, title="New training video",
                                      message=v.title, link="/dashboard/videos")
        told = len(ids)
    await AuditService(db).log(actor_user_id=current_user.id, action="videos.audience", entity_type="training_video", entity_id=None,
                               metadata={"video": v.title, "roles": new})
    return {**_out(v, True), "told": told}


class VideoIn(BaseModel):
    id: int
    title: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    youtube_id: str = Field(min_length=11, max_length=11)
    position: int = 0


class VideosIn(BaseModel):
    videos: list[VideoIn] = Field(default=[], max_length=300)


@internal.put("/videos")
async def set_videos(body: VideosIn, db=Depends(get_db)) -> dict:
    now = datetime.now(timezone.utc)
    keep = {v.id for v in body.videos}
    for old in await _all(db):
        if old.id not in keep:
            await db.delete(old)
    for v in body.videos:
        if not YT.match(v.youtube_id):
            raise HTTPException(status_code=422, detail=f"Bad YouTube id for {v.title!r}.")
        row = await db.get(TrainingVideo, v.id)
        if row is None:
            db.add(TrainingVideo(id=v.id, title=v.title, description=v.description, youtube_id=v.youtube_id, position=v.position,
                                 roles=[], updated_at=now))
        else:
            row.title, row.description, row.youtube_id, row.position, row.updated_at = v.title, v.description, v.youtube_id, v.position, now
    await db.flush()
    return {"ok": True, "videos": len(body.videos)}
