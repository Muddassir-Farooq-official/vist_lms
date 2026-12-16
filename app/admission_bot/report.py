"""Admission bot → Report: where people stop in the chat (a drop-off funnel) for the chats started in a date range.

Built only from what the chat already keeps: each chat's last state (admission_bot_conversations.state), the
applications it made and their documents and payments. Nothing new is recorded.

Steps, each counted out of the chats started in the range:
  opened the chat → asked or tapped something → started the application form → answered every question →
  sent the application → sent every required document* → paid the processing fee* → fee confirmed*
(* only when the institute uses documents / a fee). The biggest drop between two steps is marked. For chats that
started the form and stopped before the end, `stopped_at` says at which question.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admission_bot import engine, service
from app.admission_bot.models import BotApplication, BotConversation, BotDocument

MAX_DAYS = 366
FORM_MODES = ("apply", "apply_form", "verify", "confirm")


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return (datetime.combine(start, time.min, tzinfo=timezone.utc),
            datetime.combine(end + timedelta(days=1), time.min, tzinfo=timezone.utc))


async def funnel(db: AsyncSession, start: date, end: date) -> dict:
    s = await service.get_settings(db)
    k = await service.knowledge(db, s)
    fs = engine.active_fields(k)
    su = _setup(s)
    lo, hi = _bounds(start, end)
    convs = (await db.execute(select(BotConversation.id, BotConversation.state, BotConversation.turns)
                              .where(BotConversation.created_at >= lo, BotConversation.created_at < hi))).all()
    ids = [c.id for c in convs]
    apps = (await db.execute(select(BotApplication).where(BotApplication.conversation_id.in_(ids)))).scalars().all() if ids else []
    by_conv = {a.conversation_id: a for a in apps}

    asked = started = answered = 0
    stopped: Counter = Counter()
    for c in convs:
        st = c.state or {}
        if (c.turns or 0) >= 2:
            asked += 1
        made = c.id in by_conv
        if made or st.get("draft") or st.get("mode") in FORM_MODES:
            started += 1
        else:
            continue
        if made or st.get("mode") in ("verify", "confirm"):
            answered += 1
            continue
        if st.get("mode") == "apply_form":
            stopped["The form sheet (opened, not sent)"] += 1
            continue
        draft = st.get("draft") or {}
        step = st.get("step")
        if isinstance(step, int) and 0 <= step < len(fs):
            stopped[fs[step].label] += 1
        else:
            nxt = next((f for f in fs if f.key not in draft), None)
            stopped[nxt.label if nxt else "Before the first question"] += 1

    steps = [("Opened the chat", len(convs)), ("Asked or tapped something", asked), ("Started the application form", started),
             ("Answered every question", answered), ("Sent the application", len(apps))]
    required = [d["key"] for d in (su.get("documents") or []) if d.get("required")]
    if required and apps:
        rows = (await db.execute(select(BotDocument.application_id, BotDocument.kind).where(BotDocument.application_id.in_([a.id for a in apps])))).all()
        have: dict = {}
        for aid, kind in rows:
            have.setdefault(aid, set()).add(kind)
        steps.append(("Sent every required document", sum(1 for a in apps if set(required) <= have.get(a.id, set()))))
    elif required:
        steps.append(("Sent every required document", 0))
    if any(a.fee_due for a in apps) or int(su.get("fee") or 0) > 0:
        steps.append(("Paid the processing fee", sum(1 for a in apps if a.payment_status in ("SUBMITTED", "PAID"))))
        steps.append(("Fee confirmed", sum(1 for a in apps if a.payment_status == "PAID")))

    first = steps[0][1] or 0
    out, biggest, worst = [], None, 0
    for i, (label, n) in enumerate(steps):
        prev = steps[i - 1][1] if i else n
        lost = max(0, prev - n) if i else 0
        out.append({"label": label, "count": n, "of_start": round(100 * n / first, 1) if first else 0.0,
                    "lost": lost, "lost_pct": round(100 * lost / prev, 1) if i and prev else 0.0})
        if i and lost > worst:
            worst, biggest = lost, i
    return {"from": start.isoformat(), "to": end.isoformat(), "steps": out, "biggest": biggest,
            "stopped_at": [{"label": lab, "count": n} for lab, n in stopped.most_common()]}


def _setup(s) -> dict:
    from app.admission_bot import applicant

    return applicant.setup_of(s)
