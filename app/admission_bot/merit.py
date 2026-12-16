"""Merit lists: who stands where in a program, the next list (open merit first, then each quota; quota seats nobody
qualifies for go back to open merit), publishing it (offers with an accept-by date, emailed), accepting or declining a
seat in the chat, and offers that run out.

Who is on a list: applied for the program, fee confirmed (when there is one), the entry test taken (when the program has
test slots), the interview passed (when it has interview slots), the minimum marks met, not withdrawn or refused, and not
already offered a seat in this program (an offer declined or run out is not made again).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admission_bot import applicant
from app.admission_bot import portal as P
from app.admission_bot.models import BotApplication, BotMeritList, BotOffer, BotSettings

LIVE = ("OFFERED", "ACCEPTED")


async def programs(db: AsyncSession, s: BotSettings) -> dict[str, tuple[str, dict]]:
    """{program label: (program id, its rule)} for programs with merit rules."""
    from app.admission_bot import service

    su = applicant.setup_of(s)
    out = {}
    for p in await service.program_rows(db, s):
        if str(p.id) in (su.get("programs") or {}):
            out[service._program_label(p)] = (str(p.id), P.rule(su, str(p.id)))
    return out


def aggregate(r: dict, a: BotApplication) -> float:
    return P.merit(r, a.matric_pct, a.inter_pct, a.test_score)["aggregate"]


def why_not(su: dict, pid: str, r: dict, a: BotApplication) -> str:
    """Why an applicant is not on the merit list yet ("" when they are a candidate)."""
    if a.status in ("WITHDRAWN", "NOT_ADMITTED"):
        return "withdrawn or not admitted"
    if a.fee_due and a.payment_status != "PAID":
        return "fee not confirmed"
    if a.matric_pct is None or a.inter_pct is None:
        return "marks missing"
    m = P.merit(r, a.matric_pct, a.inter_pct, a.test_score)
    if not m["eligible"]:
        return "below the minimum marks"
    if P.needs_test(su, pid) and (a.test_score is None or a.test_absent):
        return "absent from the test" if a.test_absent else "no test result yet"
    if P.needs_interview(su, pid) and a.interview_result != "PASS":
        return {"FAIL": "did not pass the interview", "ABSENT": "absent from the interview"}.get(a.interview_result, "no interview result yet")
    return ""


async def standing(db: AsyncSession, s: BotSettings, program: str) -> dict:
    """Seats, seats taken, candidates in merit order, and who is waiting for what."""
    progs = await programs(db, s)
    if program not in progs:
        raise ValueError("This program has no merit rules.")
    pid, r = progs[program]
    su = applicant.setup_of(s)
    apps = (await db.execute(select(BotApplication).where(BotApplication.program == program))).scalars().all()
    offers = (await db.execute(select(BotOffer, BotMeritList).join(BotMeritList, BotMeritList.id == BotOffer.list_id)
                               .where(BotMeritList.program == program))).all()
    offered = {o.application_id for o, _ in offers}                               # anyone offered once is not offered again
    taken: dict[str, int] = {}
    for o, _ in offers:
        if o.status in LIVE:
            taken[o.quota] = taken.get(o.quota, 0) + 1
    plan = P.seat_plan(r)
    candidates, waiting = [], []
    for a in apps:
        if a.id in offered:
            continue
        why = why_not(su, pid, r, a)
        (waiting if why else candidates).append((a, why))
    candidates.sort(key=lambda x: (-aggregate(r, x[0]), -(x[0].inter_pct or 0), -(x[0].matric_pct or 0), x[0].created_at))
    lists = (await db.execute(select(func.count()).select_from(BotMeritList).where(BotMeritList.program == program))).scalar() or 0
    return {"program": program, "pid": pid, "rule": r, "plan": plan, "taken": taken, "candidates": [a for a, _ in candidates],
            "waiting": waiting, "lists": lists, "quotas": P.quota_names(r)}


def next_list(st: dict) -> list[tuple[BotApplication, str]]:
    """Who the next list offers seats to: (application, "" for open merit or the quota key)."""
    r, plan, taken = st["rule"], st["plan"], st["taken"]
    pool = list(st["candidates"])
    picked: list[tuple[BotApplication, str]] = []
    free_open = max(0, plan.get("", 0) - taken.get("", 0))
    for a in pool[:free_open]:
        picked.append((a, ""))
    pool = pool[free_open:]
    extra_open = 0
    for q in [k for k in plan if k]:
        free = max(0, plan[q] - taken.get(q, 0))
        mine = [a for a in pool if a.quota == q][:free]
        picked += [(a, q) for a in mine]
        pool = [a for a in pool if a not in mine]
        extra_open += free - len(mine)                                           # nobody for these quota seats: open merit
    for a in pool[:extra_open]:
        picked.append((a, ""))
    order = {a.id: n for n, a in enumerate(st["candidates"])}
    return sorted(picked, key=lambda x: order[x[0].id])


async def publish(db: AsyncSession, s: BotSettings, program: str, accept_by: date, user_id: uuid.UUID | None) -> BotMeritList:
    st = await standing(db, s, program)
    chosen = next_list(st)
    if not chosen:
        raise ValueError("No seats are free, or nobody is eligible yet.")
    ml = BotMeritList(program=program, number=st["lists"] + 1, accept_by=accept_by, seats=st["plan"], published_by=user_id)
    db.add(ml)
    await db.flush()
    r = st["rule"]
    for n, (a, quota) in enumerate(chosen, start=1):
        db.add(BotOffer(list_id=ml.id, application_id=a.id, quota=quota, position=n, aggregate=aggregate(r, a), status="OFFERED"))
        await mail_offer(db, a, ml, quota, st["quotas"], aggregate(r, a))
    await db.flush()
    return ml


async def current_offer(db: AsyncSession, a: BotApplication) -> tuple[BotOffer, BotMeritList] | None:
    row = (await db.execute(select(BotOffer, BotMeritList).join(BotMeritList, BotMeritList.id == BotOffer.list_id)
                            .where(BotOffer.application_id == a.id).order_by(BotOffer.created_at.desc()).limit(1))).first()
    return (row[0], row[1]) if row else None


async def answer(db: AsyncSession, a: BotApplication, accept: bool) -> str:
    """The applicant accepts or declines the seat offered. Returns what to tell them."""
    from app.core.clock import institute_now

    got = await current_offer(db, a)
    if got is None or got[0].status != "OFFERED":
        return "There's no seat offer waiting for you right now."
    o, ml = got
    if ml.accept_by < institute_now().date():
        o.status = "EXPIRED"
        await db.flush()
        return "Sorry, the date to accept this seat has passed."
    o.status, o.decided_at = ("ACCEPTED" if accept else "DECLINED"), datetime.now(timezone.utc)
    if accept:
        a.status = "ADMITTED"
    await db.flush()
    await applicant.email_queue(db, a.email, f"Seat {'accepted' if accept else 'declined'}: {a.ref}",
                                f"Dear {applicant._first(a.name)},\n\n" + (
                                    f"Welcome to {applicant._institute()}! You have accepted your seat in {a.program}. Your admission is confirmed.\n\n"
                                    "The admissions office will contact you about the admission fee and when classes begin."
                                    if accept else f"You have declined your seat in {a.program}. We wish you the very best."))
    return (f"Congratulations{', ' + applicant._first(a.name) if a.name else ''}! 🎉 You've accepted your seat in {a.program}. Your admission is "
            "confirmed, and we've emailed you. The admissions office will contact you about the admission fee and classes."
            if accept else "You've declined the seat. Thank you for letting us know, and best of luck!")


async def expire(db: AsyncSession, today: date) -> int:
    rows = (await db.execute(select(BotOffer, BotMeritList, BotApplication).join(BotMeritList, BotMeritList.id == BotOffer.list_id)
                             .join(BotApplication, BotApplication.id == BotOffer.application_id)
                             .where(BotOffer.status == "OFFERED", BotMeritList.accept_by < today))).all()
    for o, _ml, a in rows:
        o.status = "EXPIRED"
        await applicant.email_queue(db, a.email, f"Seat offer ended: {a.ref}",
                                    f"Dear {applicant._first(a.name)},\n\nThe last date to accept your seat in {a.program} has passed, so the offer has "
                                    "ended. If you still want to join, please contact the admissions office.")
    await db.flush()
    return len(rows)


async def mail_offer(db: AsyncSession, a: BotApplication, ml: BotMeritList, quota: str, names: dict, agg: float) -> None:
    on = f"the {names.get(quota, quota)} quota" if quota else "open merit"
    await applicant.email_queue(db, a.email, f"Congratulations! You're on the merit list: {a.ref}",
                                f"Dear {applicant._first(a.name)},\n\nYou have been selected for {a.program} in merit list {ml.number} "
                                f"({on}, aggregate {P.pct(agg)}).\n\nPlease accept your seat by {ml.accept_by.strftime('%d %B %Y')}: open the admissions "
                                "chat, choose “Check my application”, type your reference number and tap “Accept my seat”. If you don't accept by "
                                "then, the seat goes to the next applicant.")
