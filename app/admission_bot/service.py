"""Admission bot: settings, what it may say (Knowledge), and one chat turn with its saving.

Defaults: the first time the bot is used, a starter menu and application form are created, ready for the institute
to edit. The bot answers only when the owner console AND the institute have it switched on.
"""
from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admission_bot import engine
from app.admission_bot.models import (BotApplication, BotCallback, BotConversation, BotFormField, BotMenuItem, BotMessage,
                                      BotSettings, BotUnanswered)

IDLE_RESTART = timedelta(hours=12)       # a chat left this long starts again from the menu
KEEP_MESSAGES = timedelta(days=90)

STARTER_MENU = (
    ("text", "About the institute", "{institute} was established in [year].\nManaging Director: [name]\nPrincipal: [name]\nAddress: [address]"),
    ("programs", "Programs we offer", ""),
    ("fees", "Fee structure", ""),
    ("text", "Admission dates and documents", "Admissions open: [date] to [date].\nPlease bring: CNIC or B-form copy, last result card, 4 photos, domicile."),
    ("apply", "Apply for admission", ""),
    ("text", "Contact and location", "Phone: [phone]\nOffice hours: Monday to Saturday, 9:00 to 3:00\nLocation: [map link]"),
    ("ai", "Ask any other question", ""),
    ("callback", "Ask the office to call me", ""),
)
STARTER_FIELDS = (
    ("name", "Full name", "What is the applicant's full name (as on the CNIC or B-form)?", "text", "required"),
    ("guardian", "Father or guardian", "Father's or guardian's name?", "text", "required"),
    ("program", "Program", "Which program would you like to apply for?", "program", "required"),
    ("phone", "Phone", "A phone number we can call (for example 03001234567)?", "phone", "required"),
    ("cnic", "CNIC or B-form", "The applicant's CNIC or B-form number (13 digits)?", "cnic", "optional"),
    ("email", "Email", "Email address?", "email", "optional"),
    ("qualification", "Last qualification", "Last qualification passed?", "choice", "required"),
    ("marks", "Marks", "Marks in that exam (for example 870/1100 or 79%)?", "marks", "required"),
    ("city", "City", "Which city do you live in?", "text", "optional"),
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _institute() -> str:
    try:
        from app.core import brand

        return brand.name() or "our institute"
    except Exception:  # noqa: BLE001
        return "our institute"


async def get_settings(db: AsyncSession, *, create: bool = True) -> BotSettings | None:
    row = (await db.execute(select(BotSettings).order_by(BotSettings.created_at).limit(1))).scalar_one_or_none()
    if row is None and create:
        row = BotSettings(owner_enabled=False, enabled=True, show_on_signin=True, public_link=True, ai_enabled=False,
                          bot_name="Admissions assistant", greeting="", theme="classic", look={}, office_phone="", after_submit="",
                          public_program_ids=[], public_fee_structure_ids=[])
        db.add(row)
        await db.flush()
        await ensure_starters(db)
    return row


async def ensure_starters(db: AsyncSession) -> None:
    """A starter menu and form, only when there is none yet (never over the institute's own)."""
    if not (await db.execute(select(func.count()).select_from(BotMenuItem))).scalar():
        for i, (kind, title, answer) in enumerate(STARTER_MENU):
            db.add(BotMenuItem(position=i, kind=kind, title=title, answer=answer.replace("{institute}", _institute()), is_active=True, extra={}))
    if not (await db.execute(select(func.count()).select_from(BotFormField))).scalar():
        for i, (key, label, prompt, typ, rule) in enumerate(STARTER_FIELDS):
            db.add(BotFormField(position=i, key=key, label=label, prompt=prompt, type=typ, rule=rule, choices=[]))
    await db.flush()


def is_live(s: BotSettings | None) -> bool:
    return bool(s and s.owner_enabled and s.enabled)


PROGRAMS_MODES = ("all", "chosen")             # every active program (default) / only the ticked ones
FEES_MODES = ("latest", "chosen", "none")      # newest term's student fee structures (default) / ticked / none


def programs_mode(s: BotSettings) -> str:
    m = (s.look or {}).get("programs_mode")
    return m if m in PROGRAMS_MODES else "all"


def fees_mode(s: BotSettings) -> str:
    m = (s.look or {}).get("fees_mode")
    return m if m in FEES_MODES else "latest"


async def _programs(db: AsyncSession, s: BotSettings) -> tuple[str, ...]:
    from app.programs.models import Program

    stmt = select(Program).where(Program.is_active.is_(True)).order_by(Program.name)
    if programs_mode(s) == "chosen":
        wanted = [uuid.UUID(str(i)) for i in (s.public_program_ids or []) if _is_uuid(i)]
        if not wanted:
            return ()
        stmt = stmt.where(Program.id.in_(wanted))
    out = []
    for p in (await db.execute(stmt)).scalars().all():
        years = f" ({p.duration_years} year{'s' if p.duration_years != 1 else ''})" if p.duration_years else ""
        out.append(f"{p.name}{years}")
    return tuple(out)


async def fee_rows(db: AsyncSession, s: BotSettings) -> list:
    """The fee structures the bot may mention: by default the student ones of the newest term (by start date)."""
    from app.fees.models import FeeStructure

    mode = fees_mode(s)
    if mode == "none":
        return []
    if mode == "chosen":
        wanted = [uuid.UUID(str(i)) for i in (s.public_fee_structure_ids or []) if _is_uuid(i)]
        if not wanted:
            return []
        return list((await db.execute(select(FeeStructure).where(FeeStructure.id.in_(wanted)).order_by(FeeStructure.name))).scalars().all())
    newest = (await db.execute(select(FeeStructure).where(FeeStructure.applies_to_students.is_(True))
                               .order_by(FeeStructure.effective_from.desc(), FeeStructure.created_at.desc()).limit(1))).scalar_one_or_none()
    if newest is None:
        return []
    return list((await db.execute(select(FeeStructure).where(FeeStructure.applies_to_students.is_(True), FeeStructure.term_label == newest.term_label)
                                  .order_by(FeeStructure.name).limit(40))).scalars().all())


async def _fees(db: AsyncSession, s: BotSettings) -> tuple[str, ...]:
    out = []
    for f in await fee_rows(db, s):
        amount = f"Rs {float(f.total_amount):,.0f}"
        plan = f", in {f.installment_count} instalments" if (f.installment_count or 1) > 1 else ""
        out.append(f"{f.name}: {amount}{plan}")
    return tuple(out)


def _is_uuid(v) -> bool:
    try:
        uuid.UUID(str(v))
        return True
    except ValueError:
        return False


async def knowledge(db: AsyncSession, s: BotSettings) -> engine.Knowledge:
    items = (await db.execute(select(BotMenuItem).where(BotMenuItem.is_active.is_(True)).order_by(BotMenuItem.position, BotMenuItem.created_at))).scalars().all()
    fields = (await db.execute(select(BotFormField).order_by(BotFormField.position, BotFormField.created_at))).scalars().all()
    return engine.Knowledge(
        institute=_institute(), greeting=s.greeting,
        items=tuple(engine.Item(str(i.id), i.kind, i.title, i.answer or "", str((i.extra or {}).get("url") or "")) for i in items),
        fields=tuple(engine.Field(f.key, f.label, f.prompt, f.type, f.rule, tuple(f.choices or ())) for f in fields),
        programs=await _programs(db, s), fees=await _fees(db, s),
        office_phone=s.office_phone or "", after_submit=s.after_submit or "", ai_enabled=bool(s.ai_enabled))


def public_config(s: BotSettings | None) -> dict:
    """What a chat window needs before the first message. Nothing private."""
    live = is_live(s)
    return {"live": live, "bot_name": s.bot_name if s else "", "theme": s.theme if s else "classic",
            "look": (s.look or {}) if s else {}, "show_on_signin": live and bool(s and s.show_on_signin),
            "public_link": live and bool(s and s.public_link)}


def _token_hash(channel: str, token: str) -> str:
    return channel + ":" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:60]


async def _next_ref(db: AsyncSession) -> str:
    year = _now().year
    prefix = f"ADM-{year}-"
    n = (await db.execute(select(func.count()).select_from(BotApplication).where(BotApplication.ref.like(prefix + "%")))).scalar() or 0
    while True:
        n += 1
        ref = f"{prefix}{n:04d}"
        if not (await db.execute(select(BotApplication.id).where(BotApplication.ref == ref))).first():
            return ref


def _normalise(q: str) -> str:
    return re.sub(r"[^a-z0-9؀-ۿ ]+", "", re.sub(r"\s+", " ", q.lower())).strip()[:500]


async def chat(db: AsyncSession, *, channel: str, token: str | None, text: str | None = None, choice: int | None = None) -> dict:
    """One turn. Returns {"session", "messages": [{"text", "options": [labels]}]}. `token` is the browser's id for this chat
    (made here when missing) or a WhatsApp number; only a hash of it is stored."""
    s = await get_settings(db)
    if not is_live(s):
        return {"session": token, "live": False, "messages": []}
    k = await knowledge(db, s)
    token = token if token and re.fullmatch(r"[A-Za-z0-9_-]{16,80}", token) else uuid.uuid4().hex + uuid.uuid4().hex[:8]
    key = _token_hash(channel, token)
    conv = (await db.execute(select(BotConversation).where(BotConversation.token == key))).scalar_one_or_none()
    now = _now()
    fresh = conv is None or conv.last_at < now - IDLE_RESTART
    if conv is None:
        conv = BotConversation(token=key, channel=channel, state={}, last_at=now, turns=0)
        db.add(conv)
        await db.flush()
    state = dict(conv.state or {})
    if fresh:
        state = engine.start(k).state
    if text is None and choice is None:
        turn = engine.start(k, {"name": state.get("name")})
    elif fresh and choice is not None and not text:
        turn = engine.start(k)                        # an old button from a chat that has since restarted
    else:
        labels = list(state.get("labels") or [])
        said = text[:engine.MAX_TEXT] if text else (labels[choice - 1] if choice and 1 <= choice <= len(labels) else "")
        if said:
            db.add(BotMessage(conversation_id=conv.id, from_bot=False, text=said, created_at=now))
        turn = engine.respond(k, state, text=text, choice=choice)
    ref = None
    for e in turn.effects:
        if e.kind == "application":
            ref = await _next_ref(db)
            d = e.data
            db.add(BotApplication(ref=ref, name=str(d.get("name", ""))[:150], phone=str(d.get("phone", ""))[:30], program=str(d.get("program", ""))[:200],
                                  answers=dict(d.get("answers") or {}), channel=channel, status="NEW", notes="", conversation_id=conv.id))
        elif e.kind == "callback":
            d = e.data
            db.add(BotCallback(name=str(d.get("name", ""))[:150], phone=str(d.get("phone", ""))[:30], program=str(d.get("program", ""))[:200],
                               channel=channel, status="NEW", conversation_id=conv.id))
        elif e.kind == "unanswered":
            q = str(e.data.get("question", ""))[:500]
            norm = _normalise(q)
            if norm:
                row = (await db.execute(select(BotUnanswered).where(BotUnanswered.normalised == norm))).scalar_one_or_none()
                if row:
                    row.times += 1
                    row.resolved = False
                else:
                    db.add(BotUnanswered(question=q, normalised=norm, times=1, channel=channel, resolved=False))
    out = []
    for m in turn.messages:
        body = m.text.replace("{ref}", ref or "")
        out.append({"text": body, "options": [o.label for o in m.options]})
        db.add(BotMessage(conversation_id=conv.id, from_bot=True, text=body, created_at=now))
    conv.state = turn.state
    conv.last_at = now
    conv.turns = (conv.turns or 0) + 1
    await db.flush()
    return {"session": token, "live": True, "messages": out}


async def forget_old(db: AsyncSession) -> int:
    """Delete chat logs older than KEEP_MESSAGES (applications and call-backs stay)."""
    from sqlalchemy import delete

    cut = _now() - KEEP_MESSAGES
    res = await db.execute(delete(BotConversation).where(BotConversation.last_at < cut))
    return res.rowcount or 0
