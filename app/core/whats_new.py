"""After an update: one notification to the administrators and the principal saying what changed (once per version).
The first run after this was added only remembers the version (nobody is told about an update they did not just get).
Called by the background round (app/core/background.py); never raises."""
from __future__ import annotations

from datetime import datetime, timezone

import structlog
from sqlalchemy import select

logger = structlog.get_logger(__name__)
KEY = "whats-new"


async def whats_new_round(session) -> int:
    try:
        async with session.begin_nested():
            from app.auth.models import Role, User, UserRole
            from app.core.releases import current_version, releases
            from app.notifications.email_models import ServiceHeartbeat
            from app.notifications.models import NotificationCategory
            from app.notifications.service import create_notification

            v = current_version()
            row = await session.get(ServiceHeartbeat, KEY)
            now = datetime.now(timezone.utc)
            if row is not None and row.detail == v:
                return 0
            first = row is None
            if row is None:
                row = ServiceHeartbeat(name=KEY, last_seen_at=now, detail=v)
                session.add(row)
            old, row.detail, row.last_seen_at = row.detail, v, now
            if first:
                await session.flush()
                return 0
            newer = []
            for r in releases():
                if r.get("version") == old:
                    break
                newer.append(r)
            top = newer[0] if newer else {"title": "", "summary": ""}
            n_changes = sum(len(r.get("changes") or []) for r in newer)
            title = f"Your portal was updated to v{v}" + (f": {top['title']}" if top.get("title") else "")
            msg = (top.get("summary") or "See what's new.") + (f" ({n_changes} changes in all; see What's new.)" if n_changes > 1 else "")
            users = (await session.execute(select(User.id).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
                                           .where(Role.code.in_(("ADMIN", "PRINCIPAL")), User.is_active.is_(True)).distinct())).scalars().all()
            for uid in users:
                await create_notification(session, user_id=uid, category=NotificationCategory.GENERAL, title=title[:200], message=msg[:1000],
                                          link="/health#whats-new")
            await session.flush()
            return len(users)
    except Exception as exc:  # noqa: BLE001 - must never stop the other jobs
        logger.warning("whats_new_round_failed", error=str(exc)[:300])
        return 0
