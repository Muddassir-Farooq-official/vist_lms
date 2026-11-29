"""Licence API.

/api/v1/licence/me              (anyone signed in) what the banners show, and which pages are off, for the menus
/internal/console/status        (owner console only) health, version, size, backups, server, licence
/internal/console/licence  PUT  (owner console only) set the licence
/internal/console/jobs     POST (owner console only) ask the server for a backup now / a restore test
/internal/console/catalog       (owner console only) the module catalog

The /internal/console/* routes need the institute's own secret in the X-Console-Token header (settings.console_token, set
by sites.sh console-link) and answer 404 to anything else, as if they did not exist. nginx also refuses /internal/ from
the internet (scripts/server/sites.sh), so only the console on the server itself can reach them.
"""
from __future__ import annotations

import hmac
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import CurrentUser, get_current_user
from app.licence import state
from app.licence.catalog import ALL, MODULES, disabled_parts

router = APIRouter(prefix="/licence", tags=["licence"])
internal = APIRouter(prefix="/internal/console", tags=["owner console"], include_in_schema=False)


# ---------------------------------------------------------------------- for everyone signed in
@router.get("/me", summary="The licence banner (if any) and the pages switched off by the plan")
async def my_licence(current_user: CurrentUser = Depends(get_current_user)) -> dict:
    lic = await state.current()
    st = lic.state()
    admin = "ADMIN" in current_user.roles
    off = disabled_parts(lic.modules)
    out = {"set": lic.set, "state": st["state"], "days_left": st["days_left"], "read_only_from": st["read_only_from"],
           "contact": lic.contact, "reason": lic.read_only_reason if st["state"] == "READ_ONLY" else None,
           "off_pages": sorted(off["pages"]), "off_portals": sorted(off["portals"])}
    if admin:
        out.update(expires_on=lic.expires_on, plan_name=lic.plan_name,
                   modules=[{"key": k, "label": m["label"], "on": lic.modules is None or k in lic.modules} for k, m in MODULES.items()])
    return out


# ---------------------------------------------------------------------- the owner console's private API
def console_only(x_console_token: str | None = Header(default=None)) -> None:
    want = settings.console_token or ""
    if len(want) < 32 or not x_console_token or not hmac.compare_digest(x_console_token.encode(), want.encode()):
        raise HTTPException(status_code=404, detail="Not Found")


class LicenceIn(BaseModel):
    customer_name: str | None = Field(default=None, max_length=160)
    plan_code: str | None = Field(default=None, max_length=40)
    plan_name: str | None = Field(default=None, max_length=80)
    modules: list[str] | None = None                       # None = every module
    expires_on: date | None = None
    warn_days: int = Field(default=15, ge=0, le=90)
    grace_days: int = Field(default=14, ge=0, le=90)
    read_only: bool = False
    read_only_reason: str | None = Field(default=None, max_length=300)
    contact: str | None = Field(default=None, max_length=200)

    @field_validator("modules")
    @classmethod
    def _known(cls, v):
        if v is None:
            return v
        bad = [m for m in v if m not in ALL]
        if bad:
            raise ValueError(f"unknown modules: {', '.join(bad)}")
        return sorted(set(v))


def _licence_out(lic: state.Licence) -> dict:
    st = lic.state()
    return {"set": lic.set, "customer_name": lic.customer_name, "plan_code": lic.plan_code, "plan_name": lic.plan_name,
            "modules": lic.modules, "expires_on": lic.expires_on, "warn_days": lic.warn_days, "grace_days": lic.grace_days,
            "read_only": lic.read_only_forced, "read_only_reason": lic.read_only_reason, "contact": lic.contact,
            "state": st["state"], "days_left": st["days_left"], "read_only_from": st["read_only_from"]}


@internal.get("/catalog", dependencies=[Depends(console_only)])
async def catalog() -> dict:
    return {"modules": [{"key": k, "label": m["label"], "about": m["about"]} for k, m in MODULES.items()]}


@internal.put("/licence", dependencies=[Depends(console_only)])
async def set_licence(payload: LicenceIn, db=Depends(get_db)) -> dict:
    from app.audit.service import AuditService
    from app.licence.models import InstituteLicence

    row = await db.get(InstituteLicence, 1)
    before = None if row is None else _licence_out(state.from_row(row))
    if row is None:
        row = InstituteLicence(id=1, updated_at=datetime.now(timezone.utc))
        db.add(row)
    for k, v in payload.model_dump().items():
        setattr(row, k, v)
    row.updated_at = datetime.now(timezone.utc)
    await db.flush()
    lic = state.from_row(row)
    state.remember(lic)
    await AuditService(db).log(actor_user_id=None, action="licence.updated", entity_type="institute_licence", entity_id=None,
                               before=before and {k: str(v) for k, v in before.items()},
                               after={k: str(v) for k, v in _licence_out(lic).items()})
    return _licence_out(lic)


class JobIn(BaseModel):
    kind: str = Field(pattern="^(BACKUP_NOW|VERIFY)$")


@internal.post("/jobs", dependencies=[Depends(console_only)])
async def ask_server(payload: JobIn, db=Depends(get_db)) -> dict:
    from app.backups.models import ServerJob

    open_ = (await db.execute(select(ServerJob).where(ServerJob.kind == payload.kind, ServerJob.status.in_(("PENDING", "RUNNING")))
                              .limit(1))).scalar_one_or_none()
    if open_ is not None:
        return {"id": open_.id, "status": open_.status, "already": True}
    job = ServerJob(kind=payload.kind, status="PENDING", detail="Asked for from the owner console.")
    db.add(job)
    await db.flush()
    return {"id": job.id, "status": job.status, "already": False}


@internal.get("/status", dependencies=[Depends(console_only)])
async def status(db=Depends(get_db)) -> dict:
    from app.auth.models import User
    from app.backups.models import BackupRun, ServerJob
    from app.core.releases import build, current_version
    from app.employees.models import Employee, EmployeeStatus
    from app.notifications.email_models import ServiceHeartbeat
    from app.serverhealth.models import ServerHealth
    from app.serverhealth.service import problems
    from app.licence.models import InstituteLicence
    from app.students.models import Student, StudentStatus

    now = datetime.now(timezone.utc)

    async def count(q) -> int:
        return int((await db.execute(q)).scalar_one() or 0)

    students = await count(select(func.count()).select_from(Student).where(Student.status == StudentStatus.ACTIVE))
    staff = await count(select(func.count()).select_from(Employee).where(Employee.status.in_((EmployeeStatus.ACTIVE, EmployeeStatus.ON_LEAVE))))
    users = await count(select(func.count()).select_from(User).where(User.is_active.is_(True)))
    week_logins = await count(select(func.count()).select_from(User).where(User.last_login_at > now - timedelta(days=7)))

    def run(r):
        return None if r is None else {"kind": r.kind, "ok": r.ok, "finished_at": r.finished_at, "detail": r.detail,
                                       "db_bytes": r.db_bytes, "files_bytes": r.files_bytes, "remote_bytes": r.remote_bytes}

    last = (await db.execute(select(BackupRun).where(BackupRun.kind != "VERIFY").order_by(BackupRun.finished_at.desc()).limit(1))).scalar_one_or_none()
    last_ok = (await db.execute(select(BackupRun).where(BackupRun.kind != "VERIFY", BackupRun.ok.is_(True))
                                .order_by(BackupRun.finished_at.desc()).limit(1))).scalar_one_or_none()
    verify = (await db.execute(select(BackupRun).where(BackupRun.kind == "VERIFY").order_by(BackupRun.finished_at.desc()).limit(1))).scalar_one_or_none()
    failed30 = await count(select(func.count()).select_from(BackupRun).where(BackupRun.ok.is_(False), BackupRun.finished_at > now - timedelta(days=30)))
    jobs = (await db.execute(select(ServerJob).where(ServerJob.kind.in_(("BACKUP_NOW", "VERIFY"))).order_by(ServerJob.created_at.desc()).limit(5))).scalars().all()
    helper = await db.get(ServiceHeartbeat, "server-jobs")
    sh = await db.get(ServerHealth, "latest")
    lic = state.from_row(await db.get(InstituteLicence, 1))
    b = build()
    return {
        "now": now, "institute_name": settings.institute_name, "public_url": settings.public_url,
        "version": current_version(), "commit": (b.get("commit") or "")[:12] or None, "built_at": b.get("built_at"),
        "counts": {"students": students, "staff": staff, "users": users, "signed_in_last_7_days": week_logins},
        "backups": {"last": run(last), "last_ok": run(last_ok), "verify": run(verify), "failed_last_30_days": failed30},
        "helper_last_seen": helper.last_seen_at if helper else None,
        "server": None if sh is None else {"taken_at": sh.taken_at, "data": sh.data, "problems": problems(sh, now)},
        "jobs": [{"id": j.id, "kind": j.kind, "status": j.status, "created_at": j.created_at, "finished_at": j.finished_at, "detail": j.detail}
                 for j in jobs],
        "licence": _licence_out(lic),
    }
