"""Activity records: the daily reminder round (app/core/background.py calls it every few minutes; it acts once a day).

  * N days after an activity (activity_remind_after_days): its coordinators, if the evidence checklist is still incomplete.
  * M days after (activity_escalate_after_days): everyone who verifies activities, one notice listing those still incomplete.
  * K days before a proposed activity nobody has decided (activity_approval_reminder_days): the approvers.
Each is sent once per activity (the date is kept on the activity). Never raises.
"""
from __future__ import annotations

from datetime import timedelta

import structlog
from sqlalchemy import select

from app.activities.models import Activity

logger = structlog.get_logger(__name__)
FROM_HOUR = 9
LIMIT = 300


async def daily_round(session, *, now=None) -> dict:
    sent = {"coordinators": 0, "verifiers": 0, "approvers": 0}
    try:
        async with session.begin_nested():
            from app.access.resolve import users_with_permission
            from app.activities.service import ActivityService
            from app.auth.permissions import Permissions as P
            from app.core.clock import institute_now
            from app.core.config import settings
            from app.notifications.models import NotificationCategory
            from app.notifications.service import create_notification

            local = now or institute_now()
            if local.hour < FROM_HOUR:
                return sent
            today = local.date()
            svc = ActivityService(session)
            await svc.settle_dates()

            remind = int(getattr(settings, "activity_remind_after_days", 3) or 0)
            if remind > 0:
                rows = list((await session.execute(select(Activity).where(Activity.status == "HELD", Activity.reminded_on.is_(None),
                                                                         Activity.end_date <= today - timedelta(days=remind))
                                                   .order_by(Activity.end_date).limit(LIMIT))).scalars())
                ev = await svc.evidence_for(rows)
                for a in rows:
                    if ev[a.id]["complete"]:
                        continue
                    missing = ", ".join(ev[a.id]["missing"][:6])
                    await svc._tell_team(a, f"Evidence missing: {a.title}",
                                         f"Held {a.end_date:%d %b %Y}. Still missing: {missing}. Add it while it is fresh, then ask for verification.")
                    a.reminded_on = today
                    sent["coordinators"] += 1

            escalate = int(getattr(settings, "activity_escalate_after_days", 7) or 0)
            if escalate > 0:
                rows = list((await session.execute(select(Activity).where(Activity.status == "HELD", Activity.escalated_on.is_(None),
                                                                         Activity.end_date <= today - timedelta(days=escalate))
                                                   .order_by(Activity.end_date).limit(LIMIT))).scalars())
                ev = await svc.evidence_for(rows)
                late = [a for a in rows if not ev[a.id]["complete"]]
                if late:
                    names = "; ".join(f"{a.title} ({a.end_date:%d %b})" for a in late[:5]) + (f"; and {len(late) - 5} more" if len(late) > 5 else "")
                    for uid in await users_with_permission(session, P.ACTIVITY_VERIFY):
                        await create_notification(session, user_id=uid, category=NotificationCategory.TASK,
                                                  title=f"{len(late)} activit{'y' if len(late) == 1 else 'ies'} still missing evidence",
                                                  message=f"More than {escalate} days after: {names}."[:1000],
                                                  link="/dashboard/activities#missing")
                    for a in late:
                        a.escalated_on = today
                    sent["verifiers"] = len(late)

            before = int(getattr(settings, "activity_approval_reminder_days", 2) or 0)
            if before > 0:
                rows = list((await session.execute(select(Activity).where(Activity.status == "PROPOSED", Activity.approval_reminded_on.is_(None),
                                                                         Activity.start_date <= today + timedelta(days=before))
                                                   .order_by(Activity.start_date).limit(LIMIT))).scalars())
                for a in rows:
                    for uid in await users_with_permission(session, P.ACTIVITY_APPROVE):
                        if uid == a.created_by:
                            continue
                        days = (a.start_date - today).days
                        when = "today" if days == 0 else ("tomorrow" if days == 1 else (f"in {days} days" if days > 0 else f"{-days} days ago"))
                        await create_notification(session, user_id=uid, category=NotificationCategory.TASK,
                                                  title=f"Still waiting for approval: {a.title}",
                                                  message=f"It starts {when} ({a.start_date:%d %b %Y}). Approve it or return it with a note.",
                                                  link=f"/dashboard/activities#a/{a.id}")
                    a.approval_reminded_on = today
                    sent["approvers"] += 1
            await session.flush()
    except Exception as exc:  # noqa: BLE001 - a reminder problem must not stop the other jobs
        logger.warning("activity_reminders_failed", error=str(exc)[:300])
    return sent
