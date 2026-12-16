"""Tell the admissions team at once when the bot takes an application or a call-back request.

Who: everyone who holds the "Admission bot" right, and every active administrator. How: the portal's bell
notification (and by email too, when the administrator turned on email for notifications). Never more than one unread
alert of each kind per person every 15 minutes, so a busy day (or someone flooding the public chat) can't bury the
team: the page's counts and lists always show everything.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

QUIET = timedelta(minutes=15)
LINKS = {"application": "/dashboard/admin/admission-bot#apps", "callback": "/dashboard/admin/admission-bot#calls",
         "payment": "/dashboard/admin/admission-bot#apps", "visit": "/dashboard/admin/admission-bot#visits",
         "live": "/dashboard/admin/admission-bot#live"}


async def team(db: AsyncSession) -> list[uuid.UUID]:
    from app.access.resolve import users_with_permission
    from app.auth.models import Role, User, UserRole
    from app.auth.permissions import Permissions, Roles

    ids = set(await users_with_permission(db, Permissions.ADMISSION_BOT_MANAGE))
    admins = (await db.execute(select(User.id).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
                               .where(Role.code == Roles.ADMIN, User.is_active.is_(True)))).scalars().all()
    return sorted(ids | set(admins), key=str)


async def send(db: AsyncSession, kind: str, *, name: str, phone: str, program: str, ref: str | None = None) -> int:
    """`kind` is "application" or "callback". Returns how many people were alerted (0 when everyone already has one)."""
    from app.notifications.models import Notification, NotificationCategory
    from app.notifications.service import create_notification

    link = LINKS[kind]
    who = name or "Someone"
    for_what = f" for {program}" if program and kind != "visit" else ""
    if kind == "application":
        title = f"New admission application {ref or ''}".strip()
        message = f"{who} applied{for_what} through the admission bot. Phone: {phone or 'not given'}."
    elif kind == "payment":
        title = f"Processing fee to confirm: {ref or ''}".strip()
        message = f"{who} sent a processing-fee payment{for_what} (transaction ID and screenshot). Please check and confirm it."
    elif kind == "visit":
        title = "Campus visit booked through the admission bot"
        message = f"{who} booked a campus visit for {program}. Phone: {phone or 'not given'}."
    elif kind == "live":
        title = "Someone is waiting in the admissions live chat"
        message = f"{who} wants to talk to an admission officer now. Open Live chat to reply."
    else:
        title = "Call-back request from the admission bot"
        message = f"{who} asked to be called{for_what}. Phone: {phone or 'not given'}."
    since = datetime.now(timezone.utc) - QUIET
    sent = 0
    for uid in await team(db):
        waiting = (await db.execute(select(Notification.id).where(
            Notification.user_id == uid, Notification.link == link, Notification.is_read.is_(False),
            Notification.created_at >= since).limit(1))).first()
        if waiting:
            continue
        await create_notification(db, user_id=uid, category=NotificationCategory.APPLICATION, title=title[:200], message=message[:1000], link=link)
        sent += 1
    return sent
