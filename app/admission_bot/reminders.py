"""Reminder emails while the admission portal is on, and seat offers that run out. Runs from the background loop
(app/core/background.py) and does its work at most once every 30 minutes; each reminder goes once.

    r1 / r3        1 and 3 days after applying, while the processing fee isn't paid (or wasn't confirmed) or required
                   documents are missing: one email naming everything still to do
    form1 / form3  an application started with a confirmed email but never sent, 1 and 3 days later
    dl3 / dl0      3 days before the last date, and on it, to everyone with something still to do
Reminders stop once the last date has passed.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admission_bot import applicant
from app.admission_bot import portal as P
from app.admission_bot.models import BotApplication, BotConversation, BotDocument

log = logging.getLogger(__name__)
EVERY = timedelta(minutes=30)
_last: datetime | None = None


def _link() -> str:
    from app.core.config import settings

    return (settings.public_url or "").rstrip("/") + "/admissions-chat"


def _missing(su: dict, docs: list[BotDocument]) -> list[str]:
    have = {d.kind for d in docs if d.status != "REJECTED"}
    return [d["label"] for d in su.get("documents") or [] if d.get("required") and d["key"] not in have]


async def run(db: AsyncSession, *, now: datetime | None = None, force: bool = False) -> dict:
    """One round. Returns what it sent (for tests and the log)."""
    global _last
    from app.admission_bot import merit, service
    from app.core.clock import institute_now
    from app.notifications.email_service import load_config

    now = now or datetime.now(timezone.utc)
    if not force and _last and now - _last < EVERY:
        return {}
    _last = now
    s = await service.get_settings(db, create=False)
    if s is None or not service.is_live(s):
        return {}
    su = applicant.setup_of(s)
    if not su.get("on"):
        return {}
    today = institute_now().date() if not force else now.date()
    out = {"expired": await merit.expire(db, today), "sent": 0}          # seat offers run out whether or not email works
    if not (await load_config(db)).ready:
        return out
    _dl, left = P.deadline_text(su, today)
    if left is not None and left < 0:
        return out
    apps = (await db.execute(select(BotApplication).where(BotApplication.email != "", BotApplication.status.in_(("NEW", "CALLED", "DOCUMENTS")))
                             .order_by(BotApplication.created_at))).scalars().all()
    for a in apps:
        sent = dict(a.reminders or {})
        age = now - a.created_at
        docs = (await db.execute(select(BotDocument).where(BotDocument.application_id == a.id))).scalars().all()
        missing = _missing(su, list(docs))
        unpaid = bool(a.fee_due) and a.payment_status in ("DUE", "REJECTED")
        todo = []
        if unpaid:
            todo.append(f"pay the processing fee of {P.rs(a.fee_due)}")
        if missing:
            todo.append("upload: " + ", ".join(missing))
        if not todo:
            continue
        key = None                                    # one email per stage, naming everything still to do
        if left is not None and left in (3, 0) and f"dl{left}" not in sent:
            key = f"dl{left}"
        elif age >= timedelta(days=3) and "r3" not in sent:
            key = "r3"
        elif age >= timedelta(days=1) and "r1" not in sent:
            key = "r1"
        if not key:
            continue
        when = {"dl3": "The last date to apply is in 3 days.", "dl0": "Today is the last date to apply."}.get(key, "")
        await applicant.email_queue(db, a.email, f"Reminder: complete your application {a.ref}",
                                    f"Dear {applicant._first(a.name)},\n\n{when + ' ' if when else ''}Your application for {a.program or 'admission'} is "
                                    f"almost complete. Please {' and '.join(todo)}.\n\nOpen the admissions chat ({_link()}), choose “Check my application” and "
                                    f"type your reference number {a.ref}.")
        sent[key] = now.isoformat()
        if key == "r3":
            sent.setdefault("r1", sent[key])          # a late first round never sends the day-1 one afterwards
        a.reminders = sent
        out["sent"] += 1

    # applications started (email confirmed) but never sent
    cut = now - timedelta(days=1)
    convs = (await db.execute(select(BotConversation).where(BotConversation.last_at < cut, BotConversation.last_at > now - timedelta(days=10)))).scalars().all()
    applied = {e for (e,) in (await db.execute(select(BotApplication.email).where(BotApplication.email != ""))).all()}
    for c in convs:
        st = dict(c.state or {})
        email = st.get("verified_email") or ""
        if not email or email in applied or not (st.get("draft") or {}) or st.get("mode") not in ("apply", "confirm"):
            continue
        rem = dict(st.get("reminded") or {})
        idle = now - c.last_at
        if left in (3, 0) and f"dl{left}" not in rem:
            key = f"dl{left}"
        elif idle >= timedelta(days=3) and "form3" not in rem:
            key = "form3"
        elif "form1" not in rem:
            key = "form1"
        else:
            continue
        name = (st.get("draft") or {}).get("name") or st.get("name") or ""
        await applicant.email_queue(db, email, "You haven't sent your application yet",
                                    f"Dear {applicant._first(name)},\n\nYou started an application to {applicant._institute()} but haven't sent it yet. "
                                    f"Your answers are saved: open the admissions chat on the same phone or computer ({_link()}) and tap “Continue my application”.")
        rem[key] = now.isoformat()
        st["reminded"] = rem
        c.state = st
        out["sent"] += 1
    await db.flush()
    if out["sent"] or out["expired"]:
        log.info("admission_bot_round sent=%s expired=%s", out["sent"], out["expired"])
    return out
