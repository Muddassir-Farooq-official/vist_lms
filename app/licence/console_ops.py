"""What the owner console can do to this institute, besides its licence and invoices (app/licence/router.py).

/internal/console/admins               GET   the administrator accounts (username, last sign-in, two-step on, active)
/internal/console/admin-password       PUT   set an administrator's password (the owner types it); ends their sessions
/internal/console/admin-two-step-reset POST  switch off an administrator's sign-in code app (lost phone / deleted the entry);
                                             their password stays; they scan a new QR code at their next sign-in
/internal/console/activity             GET   recent sign-ins, failed sign-ins, who is active, the latest activity-log lines
/internal/console/messages             GET   the owner's messages shown here (top bars);  POST  a new one;
/internal/console/messages/{id}        DELETE  take one down
/internal/console/exports              POST  prepare the complete package (database + uploaded files + restore guide, one ZIP)
/internal/console/exports/{id}         GET   how that is going;  /download  the file itself (streams; 1 hour)

Same protection as the rest of /internal/console/: the institute's own key (X-Console-Token), 404 to anything else, and
nginx refuses /internal/ from the internet. Every change is in the institute's activity log as "owner console".
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.database import get_db
from app.licence.router import console_only

ops = APIRouter(prefix="/internal/console", tags=["owner console"], include_in_schema=False, dependencies=[Depends(console_only)])
BY = "owner console"
MESSAGE_TAG = "[owner] "                 # the top bars the console made carry this name prefix (only those are listed / removed)


async def _admin_users(db):
    from app.auth.models import Role, User, UserRole
    from app.auth.permissions import Roles

    q = (select(User).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
         .where(Role.code == Roles.ADMIN).distinct().order_by(User.username))
    return list((await db.execute(q)).scalars().all())


async def _audit(db, action: str, entity_id=None, meta: dict | None = None) -> None:
    from app.audit.service import AuditService

    await AuditService(db).log(actor_user_id=None, action=action, entity_type="owner_console", entity_id=entity_id,
                               metadata={"by": BY, **(meta or {})})


# ---------------------------------------------------------------------- administrators and their passwords
@ops.get("/admins")
async def admins(db=Depends(get_db)) -> dict:
    return {"admins": [{"username": u.username, "active": u.is_active, "last_login_at": u.last_login_at,
                        "two_step": u.totp_enabled_at is not None and bool(u.totp_secret_enc),
                        "must_change_password": u.must_change_password} for u in await _admin_users(db)]}


class PasswordIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=10, max_length=256)
    end_sessions: bool = True
    reset_two_step: bool = False


@ops.put("/admin-password")
async def set_admin_password(body: PasswordIn, db=Depends(get_db)) -> dict:
    from app.auth.repository import AuthRepository
    from app.core.security import hash_password

    user = next((u for u in await _admin_users(db) if u.username.lower() == body.username.strip().lower()), None)
    if user is None:
        raise HTTPException(status_code=422, detail="No administrator with that username here.")
    if body.password.strip().lower() == user.username.lower() or len(set(body.password)) < 5:
        raise HTTPException(status_code=422, detail="That password is too easy to guess.")
    user.password_hash = hash_password(body.password)
    user.must_change_password = False
    user.temp_password = None
    user.is_active = True
    if body.reset_two_step:
        user.totp_secret_enc = None
        user.totp_pending_enc = None
        user.totp_enabled_at = None
    if body.end_sessions:
        await AuthRepository(db).revoke_all_for_user(user.id)
    try:                                                   # wrong-password limits on this account start again
        from app.core.redis import get_redis

        redis = get_redis()
        keys = [f"ratelimit:login:global:{user.username}"]
        async for k in redis.scan_iter(match=f"ratelimit:login:{user.username}:*"):
            keys.append(k)
        await redis.delete(*keys)
    except Exception:  # noqa: BLE001 - only a convenience
        pass
    await _audit(db, "auth.password_set_by_owner", user.id, {"username": user.username, "sessions_ended": body.end_sessions,
                                                            "two_step_reset": body.reset_two_step})
    await db.flush()
    return {"ok": True, "username": user.username}


class TwoStepResetIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)


@ops.post("/admin-two-step-reset")
async def reset_admin_two_step(body: TwoStepResetIn, db=Depends(get_db)) -> dict:
    """An administrator lost the code app (new phone, deleted the entry): switch it off so they set it up again at their
    next sign-in. The password is not changed. Remembered browsers and open sessions end; wrong-code limits start again."""
    from app.auth import two_factor as tf

    user = next((u for u in await _admin_users(db) if u.username.lower() == body.username.strip().lower()), None)
    if user is None:
        raise HTTPException(status_code=422, detail="No administrator with that username here.")
    was_on = user.totp_secret_enc is not None
    await tf.reset(db, user, actor_id=None, how=BY)
    try:
        from app.core.redis import get_redis

        await get_redis().delete(f"2fa:fail:{user.id}")
    except Exception:  # noqa: BLE001 - only a convenience
        pass
    await _audit(db, "auth.two_factor_reset_by_owner", user.id, {"username": user.username, "was_on": was_on})
    await db.flush()
    return {"ok": True, "username": user.username, "was_on": was_on}


# ---------------------------------------------------------------------- sign-ins and activity
@ops.get("/activity")
async def activity(db=Depends(get_db)) -> dict:
    from app.audit.models import AuditLog
    from app.auth.models import LoginAttempt, User

    now = datetime.now(timezone.utc)

    async def count(q) -> int:
        return int((await db.execute(q)).scalar_one() or 0)

    day, week = now - timedelta(days=1), now - timedelta(days=7)
    attempts = (await db.execute(select(LoginAttempt).order_by(LoginAttempt.created_at.desc()).limit(40))).scalars().all()
    failed_by_name = (await db.execute(select(LoginAttempt.username_attempted, func.count()).where(
        LoginAttempt.success.is_(False), LoginAttempt.created_at >= day).group_by(LoginAttempt.username_attempted)
        .order_by(func.count().desc()).limit(8))).all()
    names: dict = {}
    recent = (await db.execute(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(30))).scalars().all()
    ids = {a.actor_user_id for a in recent if a.actor_user_id}
    if ids:
        names = {u.id: u.username for u in (await db.execute(select(User).where(User.id.in_(ids)))).scalars()}
    return {
        "counts": {
            "signed_in_24h": await count(select(func.count(func.distinct(LoginAttempt.username_attempted))).where(
                LoginAttempt.success.is_(True), LoginAttempt.created_at >= day)),
            "signed_in_7d": await count(select(func.count()).select_from(User).where(User.last_login_at >= week)),
            "failed_24h": await count(select(func.count()).select_from(LoginAttempt).where(
                LoginAttempt.success.is_(False), LoginAttempt.created_at >= day)),
            "failed_7d": await count(select(func.count()).select_from(LoginAttempt).where(
                LoginAttempt.success.is_(False), LoginAttempt.created_at >= week)),
            "active_users": await count(select(func.count()).select_from(User).where(User.is_active.is_(True))),
        },
        "failed_by_username_24h": [{"username": n, "count": c} for n, c in failed_by_name],
        "sign_ins": [{"at": a.created_at, "username": a.username_attempted, "ok": a.success,
                      "ip": str(a.ip_address) if a.ip_address else None, "device": (a.user_agent or "")[:90] or None} for a in attempts],
        "activity": [{"at": a.created_at, "who": names.get(a.actor_user_id) or ("owner console" if (a.log_metadata or {}).get("by") == BY else "system"),
                      "action": a.action, "what": a.entity_type} for a in recent],
        "admins": (await admins(db))["admins"],
    }


# ---------------------------------------------------------------------- messages (top bars + notifications)
class MessageIn(BaseModel):
    message: str = Field(min_length=3, max_length=300)
    audience: str = Field(pattern="^(ADMINS|EVERYONE)$")
    days: int = Field(default=3, ge=1, le=60)
    tone: str = Field(default="orange", pattern="^(blue|green|orange|red|purple|teal|ink|yellow)$")
    notify_admins: bool = True


@ops.get("/messages")
async def messages(db=Depends(get_db)) -> dict:
    from app.banners.models import TopBanner

    now = datetime.now(timezone.utc)
    rows = (await db.execute(select(TopBanner).where(TopBanner.name.like(MESSAGE_TAG + "%")).order_by(TopBanner.created_at.desc())
                             .limit(30))).scalars().all()
    return {"messages": [{"id": b.id, "message": b.message, "audience": "EVERYONE" if (b.audience or {}).get("everyone") else "ADMINS",
                          "tone": b.tone, "starts_at": b.starts_at, "ends_at": b.ends_at,
                          "showing": b.is_active and (b.ends_at is None or b.ends_at > now)} for b in rows]}


@ops.post("/messages", status_code=201)
async def send_message(body: MessageIn, db=Depends(get_db)) -> dict:
    from app.banners.models import TopBanner
    from app.notifications.models import NotificationCategory
    from app.notifications.service import create_notification

    now = datetime.now(timezone.utc)
    b = TopBanner(name=(MESSAGE_TAG + body.message)[:120], message=body.message.strip(), tone=body.tone,
                  audience={"everyone": True} if body.audience == "EVERYONE" else {"roles": ["ADMIN"]},
                  starts_at=now, ends_at=now + timedelta(days=body.days), is_active=True, dismissible=True, position=-1)
    db.add(b)
    await db.flush()
    told = 0
    if body.notify_admins:
        for u in await _admin_users(db):
            if u.is_active:
                await create_notification(db, user_id=u.id, category=NotificationCategory.GENERAL,
                                          title="Message from your portal provider", message=body.message.strip())
                told += 1
    await _audit(db, "owner.message_sent", b.id, {"audience": body.audience, "days": body.days})
    return {"id": b.id, "told": told}


@ops.delete("/messages/{banner_id}")
async def remove_message(banner_id: uuid.UUID, db=Depends(get_db)) -> dict:
    from app.banners.models import TopBanner

    b = await db.get(TopBanner, banner_id)
    if b is None or not b.name.startswith(MESSAGE_TAG):
        raise HTTPException(status_code=404, detail="No such message.")
    b.is_active = False
    b.ends_at = datetime.now(timezone.utc)
    await _audit(db, "owner.message_removed", b.id)
    return {"ok": True}


# ---------------------------------------------------------------------- the complete package (sites.sh jobs: EXPORT_FULL)
@ops.post("/exports", status_code=201)
async def ask_export(db=Depends(get_db)) -> dict:
    from app.backups.models import ServerJob

    open_ = (await db.execute(select(ServerJob).where(ServerJob.kind == "EXPORT_FULL", ServerJob.status.in_(("PENDING", "RUNNING")))
                              .limit(1))).scalar_one_or_none()
    if open_ is not None:
        return {"id": open_.id, "status": open_.status, "already": True}
    job = ServerJob(kind="EXPORT_FULL", status="PENDING", detail="Asked for from the owner console.")
    db.add(job)
    await db.flush()
    await _audit(db, "backups.full_package_requested", job.id)
    return {"id": job.id, "status": job.status, "already": False}


async def _job(db, job_id: uuid.UUID):
    from app.backups.models import ServerJob

    job = await db.get(ServerJob, job_id)
    if job is None or job.kind != "EXPORT_FULL":
        raise HTTPException(status_code=404, detail="No such package.")
    return job


@ops.get("/exports/{job_id}")
async def export_status(job_id: uuid.UUID, db=Depends(get_db)) -> dict:
    j = await _job(db, job_id)
    ready = j.status == "DONE" and bool(j.file_name) and j.expires_at is not None and j.expires_at > datetime.now(timezone.utc)
    return {"id": j.id, "status": j.status, "detail": j.detail, "created_at": j.created_at, "started_at": j.started_at,
            "finished_at": j.finished_at, "file_name": j.file_name if ready else None, "file_bytes": j.file_bytes,
            "expires_at": j.expires_at, "ready": ready, "downloaded_at": j.downloaded_at}


@ops.get("/exports/{job_id}/download")
async def export_download(job_id: uuid.UUID, db=Depends(get_db)):
    from app.backups.router import exports_dir

    j = await _job(db, job_id)
    now = datetime.now(timezone.utc)
    if j.status != "DONE" or not j.file_name or j.expires_at is None or j.expires_at <= now:
        raise HTTPException(status_code=404, detail="Not ready, or expired (kept 1 hour).")
    base = exports_dir()
    path = (base / j.file_name).resolve()
    if path.parent != base or not path.is_file():
        raise HTTPException(status_code=404, detail="The file is no longer on the server.")
    j.downloaded_at = now
    await _audit(db, "backups.full_package_downloaded", j.id, {"bytes": j.file_bytes})
    await db.commit()
    return FileResponse(os.fspath(path), media_type="application/zip", filename=j.file_name,
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
