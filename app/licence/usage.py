"""How much each module is used, day by day, for the owner console (Usage page): the licence guard counts every API call
and page of a module as it passes (no database work on the request), and the counts are added to module_usage about
once a minute.

  reads   -- pages opened and GET calls
  writes  -- changes (POST / PUT / PATCH / DELETE)
  blocked -- tries to open a module the plan switches off (a sign they want it)
"core" is everything that is not an optional module (students, teaching, attendance, results...).
Counts are per worker process and added together, so they are close, not exact. Kept for 400 days.
"""
from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta, timezone

import structlog

from app.licence.catalog import MODULES

logger = structlog.get_logger(__name__)
FLUSH_SECONDS = 60
KEEP_DAYS = 400
SKIP_API = ("auth", "notifications", "push", "banners", "licence", "view-as", "health", "i18n", "me")

_API = {a: k for k, m in MODULES.items() for a in m["api"]}
_PAGES = {p: k for k, m in MODULES.items() for p in m["pages"]}
_PORTALS = {p: k for k, m in MODULES.items() for p in m["portals"]}
_counts: dict[tuple[str, str], list[int]] = {}
_last = time.monotonic()
_task: asyncio.Task | None = None


def module_for(path: str) -> str | None:
    """The module a request belongs to ("core" for the rest), or None for what is not counted (sign-in, static...)."""
    parts = path.split("/")
    if path.startswith("/api/v1/") and len(parts) > 3:
        if parts[3] in SKIP_API:
            return None
        return _API.get(parts[3], "core")
    if path.startswith("/dashboard/") and len(parts) > 2:
        return _PORTALS.get(parts[2]) or (_PAGES.get(parts[3]) if len(parts) > 3 else None) or "core"
    return None


def hit(path: str, method: str, *, blocked: bool = False) -> None:
    mod = module_for(path)
    if mod is None:
        return
    row = _counts.setdefault((date.today().isoformat(), mod), [0, 0, 0])
    if blocked:
        row[2] += 1
    elif method in ("GET", "HEAD"):
        row[0] += 1
    elif method != "OPTIONS":
        row[1] += 1
    maybe_flush()


def maybe_flush() -> None:
    global _last, _task
    from app.core.config import settings

    if settings.app_env == "test" or time.monotonic() - _last < FLUSH_SECONDS or (_task and not _task.done()):
        return
    _last = time.monotonic()
    try:
        _task = asyncio.get_running_loop().create_task(_flush_own())
    except RuntimeError:
        pass


async def _flush_own() -> None:
    from app.core.database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as s:
            await flush(s)
            await s.commit()
    except Exception as exc:  # noqa: BLE001 - counting must never disturb anyone
        logger.warning("module_usage_flush_failed", error=str(exc)[:200])


async def flush(session) -> int:
    """Add what was counted since the last time to module_usage. Returns how many rows changed."""
    from sqlalchemy import text

    global _counts
    data, _counts = _counts, {}
    for (day, mod), (r, w, b) in data.items():
        await session.execute(text(
            "INSERT INTO module_usage (day, module, reads, writes, blocked) VALUES (:d, :m, :r, :w, :b) "
            "ON CONFLICT (day, module) DO UPDATE SET reads = module_usage.reads + :r, writes = module_usage.writes + :w, "
            "blocked = module_usage.blocked + :b"), {"d": date.fromisoformat(day), "m": mod, "r": r, "w": w, "b": b})
    if data:
        await session.execute(text("DELETE FROM module_usage WHERE day < :d"), {"d": date.today() - timedelta(days=KEEP_DAYS)})
    return len(data)


async def summary(session, days: int = 30) -> dict:
    """For the owner console: each module over the last N days and the N before, sign-ins by day, who is active, and
    when an administrator last signed in."""
    from sqlalchemy import func, select

    from app.auth.models import LoginAttempt, Role, User, UserRole
    from app.licence.models import ModuleUsage

    await flush(session)
    today = date.today()
    since, before = today - timedelta(days=days - 1), today - timedelta(days=2 * days - 1)
    mods: dict[str, dict] = {}
    rows = (await session.execute(select(ModuleUsage).where(ModuleUsage.day >= before))).scalars().all()
    for r in rows:
        m = mods.setdefault(r.module, {"reads": 0, "writes": 0, "blocked": 0, "reads_before": 0, "writes_before": 0, "last_used": None})
        if r.day >= since:
            m["reads"] += r.reads
            m["writes"] += r.writes
            m["blocked"] += r.blocked
        else:
            m["reads_before"] += r.reads
            m["writes_before"] += r.writes
        if (r.reads or r.writes) and (m["last_used"] is None or r.day.isoformat() > m["last_used"]):
            m["last_used"] = r.day.isoformat()
    ever = dict((await session.execute(select(ModuleUsage.module, func.max(ModuleUsage.day)).where(
        (ModuleUsage.reads > 0) | (ModuleUsage.writes > 0)).group_by(ModuleUsage.module))).all())
    for k, d in ever.items():
        mods.setdefault(k, {"reads": 0, "writes": 0, "blocked": 0, "reads_before": 0, "writes_before": 0, "last_used": None})["last_used"] = d.isoformat()
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=2 * days)
    day_col = func.date_trunc("day", LoginAttempt.created_at)
    by_day = {d.date().isoformat(): n for d, n in (await session.execute(
        select(day_col, func.count()).where(LoginAttempt.success.is_(True), LoginAttempt.created_at >= start).group_by(day_col))).all()}
    signins = [{"day": (today - timedelta(days=i)).isoformat(), "n": by_day.get((today - timedelta(days=i)).isoformat(), 0)}
               for i in range(2 * days - 1, -1, -1)]
    active = dict((await session.execute(
        select(Role.code, func.count(func.distinct(User.id))).join(UserRole, UserRole.role_id == Role.id).join(User, User.id == UserRole.user_id)
        .where(User.is_active.is_(True), User.last_login_at >= now - timedelta(days=days)).group_by(Role.code))).all())
    admin_last = (await session.execute(select(func.max(User.last_login_at)).join(UserRole, UserRole.user_id == User.id)
                                        .join(Role, Role.id == UserRole.role_id).where(Role.code == "ADMIN"))).scalar_one_or_none()
    tracked_from = (await session.execute(select(func.min(ModuleUsage.day)))).scalar_one_or_none()
    return {"days": days, "today": today.isoformat(), "tracked_from": tracked_from.isoformat() if tracked_from else None,
            "modules": mods, "signins": signins, "active_by_role": active, "admin_last_sign_in": admin_last}
