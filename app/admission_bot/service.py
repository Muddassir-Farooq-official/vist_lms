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
    q = select(BotSettings).order_by(BotSettings.created_at).limit(1)
    row = (await db.execute(q)).scalar_one_or_none()
    if row is None and create:
        # two requests at once (the admin page loads its settings and the "Try it" chat together) must not both make the
        # settings and starter form: the second waits here, then finds the first one's row
        from sqlalchemy import text

        await db.execute(text("SELECT pg_advisory_xact_lock(4207311)"))
        row = (await db.execute(q)).scalar_one_or_none()
    if row is None and create:
        row = BotSettings(owner_enabled=False, enabled=True, show_on_signin=True, public_link=True, ai_enabled=False,
                          bot_name="Admissions assistant", greeting="", theme="classic", look={}, office_phone="", after_submit="",
                          public_program_ids=[], public_fee_structure_ids=[], admission={})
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


PORTAL_MENU = (("merit", "Check eligibility and merit", "fees"), ("calculator", "Fee calculator and scholarships", "merit"),
               ("status", "Check my application", "apply"), ("visit", "Book a campus visit", "status"),
               ("human", "Talk to an admission officer", "visit"))


async def ensure_portal_items(db: AsyncSession) -> int:
    """When the admission portal is turned on: add its menu items that are missing, each after the item it belongs with
    (never twice, never over the institute's own wording). Returns how many were added."""
    items = list((await db.execute(select(BotMenuItem).order_by(BotMenuItem.position, BotMenuItem.created_at))).scalars().all())
    have = {i.kind for i in items}
    added = 0
    for kind, title, after in PORTAL_MENU:
        if kind in have:
            continue
        at = next((n + 1 for n, i in enumerate(items) if i.kind == after), len(items))
        new = BotMenuItem(position=0, kind=kind, title=title, answer="", is_active=True, extra={})
        items.insert(at, new)
        db.add(new)
        have.add(kind)
        added += 1
    for n, i in enumerate(items):
        i.position = n
    await db.flush()
    return added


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


async def program_rows(db: AsyncSession, s: BotSettings) -> list:
    from app.programs.models import Program

    stmt = select(Program).where(Program.is_active.is_(True)).order_by(Program.name)
    if programs_mode(s) == "chosen":
        wanted = [uuid.UUID(str(i)) for i in (s.public_program_ids or []) if _is_uuid(i)]
        if not wanted:
            return []
        stmt = stmt.where(Program.id.in_(wanted))
    return list((await db.execute(stmt)).scalars().all())


def _program_label(p) -> str:
    years = f" ({p.duration_years} year{'s' if p.duration_years != 1 else ''})" if p.duration_years else ""
    return f"{p.name}{years}"


_STOP = {"of", "in", "and", "the", "for", "with", "years", "year", "program", "programme"}


def _program_keys(p) -> tuple[str, ...]:
    """Words people type for a program: its code, its acronym (BS Nursing -> bsn, BS Computer Science -> bscs,
    Bachelor of Business Administration -> bba) and its distinctive words (nursing, computer...)."""
    words = [w for w in re.split(r"[^a-z0-9]+", (p.name or "").lower()) if w]
    main = [w for w in words if w not in _STOP]
    keys = {(p.code or "").lower()}
    if main:
        first = main[0] if len(main[0]) <= 3 else main[0][0]
        keys.add(first + "".join(w[0] for w in main[1:]))
    keys.update(w for w in main if len(w) > 4 and w not in ("bachelor", "master", "masters", "diploma", "science", "sciences", "studies"))
    return tuple(k for k in keys if len(k) >= 3)


def _rs(v) -> str:
    return f"Rs {float(v):,.0f}"


async def fee_rows(db: AsyncSession, s: BotSettings) -> list:
    """The fee structures the bot may mention: by default the student ones of the newest term (by start date), not
    drafts and not per-course fees; with their fee type, programs and semesters."""
    from sqlalchemy.orm import selectinload

    from app.fees.models import FeeStructure, FeeStructureStatus

    mode = fees_mode(s)
    if mode == "none":
        return []
    base = (select(FeeStructure).options(selectinload(FeeStructure.fee_type), selectinload(FeeStructure.programs), selectinload(FeeStructure.semesters))
            .where(FeeStructure.applies_to_students.is_(True), FeeStructure.course_id.is_(None), FeeStructure.status != FeeStructureStatus.DRAFT))
    if mode == "chosen":
        wanted = [uuid.UUID(str(i)) for i in (s.public_fee_structure_ids or []) if _is_uuid(i)]
        if not wanted:
            return []
        return list((await db.execute(base.where(FeeStructure.id.in_(wanted)).order_by(FeeStructure.name))).scalars().all())
    newest = (await db.execute(base.order_by(FeeStructure.effective_from.desc(), FeeStructure.created_at.desc()).limit(1))).scalar_one_or_none()
    if newest is None:
        return []
    return list((await db.execute(base.where(FeeStructure.term_label == newest.term_label).order_by(FeeStructure.name).limit(60))).scalars().all())


def program_fees(programs: list, fees: list) -> tuple[engine.ProgramFees, ...]:
    """Each program's fees for a newcomer. A fee with no programs applies to every program, and one with no semesters to
    every semester (the fees module's own rules); fees only for later semesters are named, not added to the total."""
    out = []
    for p in programs:
        mine = [f for f in fees if not f.programs or any(x.program_id == p.id for x in f.programs)]
        first = [f for f in mine if not f.semesters or any(x.semester_number == 1 for x in f.semesters)]
        later = [f for f in mine if f not in first]
        if not first and not later:
            continue
        type_count: dict[str, int] = {}
        for f in first:
            t = f.fee_type.name if f.fee_type else f.name
            type_count[t] = type_count.get(t, 0) + 1
        items, amounts = [], []
        for f in sorted(first, key=lambda f: (f.fee_type.name if f.fee_type else f.name)):
            t = f.fee_type.name if f.fee_type else f.name
            label = t if type_count[t] == 1 else f.name
            label = label if label.lower().endswith("fee") or label.lower().endswith("fees") else f"{label} fee"
            plan = f" (in {f.installment_count} instalments)" if (f.installment_count or 1) > 1 else ""
            items.append((label, _rs(f.total_amount) + plan))
            amounts.append((label, int(round(float(f.total_amount)))))
        terms = {f.term_label for f in mine}
        later_names = sorted({(f.fee_type.name if f.fee_type else f.name) for f in later})
        out.append(engine.ProgramFees(program=_program_label(p), items=tuple(items),
                                      total=_rs(sum(float(f.total_amount) for f in first)) if first else "",
                                      term=terms.pop() if len(terms) == 1 else "", later=tuple(later_names), keys=_program_keys(p),
                                      amounts=tuple(amounts)))
    return tuple(out)


def _is_uuid(v) -> bool:
    try:
        uuid.UUID(str(v))
        return True
    except ValueError:
        return False


async def knowledge(db: AsyncSession, s: BotSettings) -> engine.Knowledge:
    from app.admission_bot import applicant

    progs = await program_rows(db, s)
    items = (await db.execute(select(BotMenuItem).where(BotMenuItem.is_active.is_(True)).order_by(BotMenuItem.position, BotMenuItem.created_at))).scalars().all()
    fields = [engine.Field(f.key, f.label, f.prompt, f.type, f.rule, tuple(f.choices or ()))
              for f in (await db.execute(select(BotFormField).order_by(BotFormField.position, BotFormField.created_at))).scalars().all()]
    fee_programs = program_fees(progs, await fee_rows(db, s))
    portal = await applicant.build(db, s, progs, fee_programs)
    if portal is not None:
        # the portal emails every step, so an email address is always asked for (and confirmed with a code)
        if any(f.type == "email" for f in fields):
            fields = [engine.Field(f.key, f.label, f.prompt, f.type, "required", f.choices) if f.type == "email" else f for f in fields]
        else:
            at = next((n + 1 for n, f in enumerate(fields) if f.type == "phone"), len(fields))
            fields.insert(at, engine.Field("email", "Email", "Your email address? We'll send your receipt and every update there.", "email", "required"))
        # merit lists need both marks, as numbers
        keys = {f.key for f in fields}
        at = next((n + 1 for n, f in enumerate(fields) if f.key in ("marks", "qualification")), len(fields))
        for key, label, prompt in (("inter", "FSc / Inter marks", "Your FSc / Inter (or A-level) marks, like 870/1100. Not out yet? Send your Part-1 marks, like 470/550."),
                                   ("matric", "Matric marks", "Your Matric (or O-level) marks, like 950/1100?")):
            if key not in keys:
                fields.insert(at, engine.Field(key, label, prompt, "marks", "required"))
    return engine.Knowledge(
        institute=_institute(), greeting=s.greeting,
        items=tuple(engine.Item(str(i.id), i.kind, i.title, ans, str((i.extra or {}).get("url") or ""))
                    for i in items if (ans := filled(i.answer or "", s)) or i.kind != "text"),
        fields=tuple(fields),
        programs=tuple(_program_label(p) for p in progs), fee_programs=fee_programs,
        office_phone=s.office_phone or "", after_submit=s.after_submit or "", ai_enabled=bool(s.ai_enabled), portal=portal)


BLANK = re.compile(r"\[[^\]\n]{1,30}\]")      # a starter answer's blanks: [year], [name], [map link]...


def filled(answer: str, s: BotSettings) -> str:
    """An answer as visitors see it: [phone] becomes the office phone, and a line that still has a blank is left out
    (never "Principal: [name]" in public). A text answer with nothing left is not offered at all."""
    if s.office_phone:
        answer = answer.replace("[phone]", s.office_phone)
    return "\n".join(line for line in answer.split("\n") if not BLANK.search(line)).strip()


def blanks(answer: str) -> list[str]:
    return sorted(set(BLANK.findall(answer or "")))


def whatsapp_digits(v: str) -> str:
    """A Pakistani mobile number as WhatsApp links want it (923001234567), or "" when it isn't one."""
    d = re.sub(r"\D", "", v or "")
    if d.startswith("0092"):
        d = d[2:]
    if d.startswith("03") and len(d) == 11:
        d = "92" + d[1:]
    return d if re.fullmatch(r"923\d{9}", d) else ""


def whatsapp_shown(d: str) -> str:
    return f"0{d[2:5]}-{d[5:]}" if re.fullmatch(r"923\d{9}", d or "") else ""


VIEWS = ("whatsapp", "easy", "cards", "classic")      # how the chat window looks first; visitors can switch from its menu


def public_config(s: BotSettings | None) -> dict:
    """What a chat window needs before the first message. Nothing private."""
    live = is_live(s)
    look = (s.look or {}) if s else {}
    return {"live": live, "bot_name": s.bot_name if s else "", "theme": s.theme if s else "classic",
            "look": look, "show_on_signin": live and bool(s and s.show_on_signin),
            "public_link": live and bool(s and s.public_link), "view": look.get("view") if look.get("view") in VIEWS else "whatsapp",
            "office_phone": (s.office_phone or "") if s else "", "whatsapp": whatsapp_digits(look.get("whatsapp") or ""), "office_tel": re.sub(r"[^\d+]", "", (s.office_phone or "") if s else "")[:20]}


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


async def chat(db: AsyncSession, *, channel: str, token: str | None, text: str | None = None, choice: int | None = None,
               action: dict | None = None, src: str | None = None, shot: dict | None = None, form: dict | None = None,
               forms: bool | None = None) -> dict:
    """One turn. Returns {"session", "live", "messages": [{"text", "options": [labels], "urls": [url or ""], "upload"}], "chat": live-chat
    state}. `token` is the browser's id for this chat (made here when missing) or a WhatsApp number; only a hash of it is
    stored. `action` comes from the server itself (a file was uploaded; `shot` is the payment screenshot just saved).
    `forms`: the chat window can show the application form as one sheet (the WhatsApp look); `form` is that sheet's answers."""
    from app.admission_bot import applicant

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
        conv = BotConversation(token=key, channel=channel, state={}, last_at=now, turns=0, source=campaign(s, src), live="")
        db.add(conv)
        await db.flush()
    elif src and not conv.source:
        conv.source = campaign(s, src)
    state = dict(conv.state or {})
    if fresh:
        keep = {kk: state[kk] for kk in ("draft", "verified_email", "salt", "preset", "name", "marks", "merit", "reminded") if state.get(kk)} \
            if state.get("mode") in ("apply", "apply_form", "confirm", "verify") or state.get("draft") else {}
        state = engine.start(k, keep).state                   # an application started earlier is kept: "Continue my application"
        conv.live = "" if conv.live != "ENDED" else conv.live
    if forms is not None:
        state["forms"] = bool(forms)
    if action is not None:
        if shot:
            state["shot"] = shot
        turn = engine.respond(k, state, action=action)
    elif form is not None:
        db.add(BotMessage(conversation_id=conv.id, from_bot=False, text="(sent the admission form)", created_at=now))
        turn = engine.respond(k, state, form=form)
    elif text is None and choice is None:
        turn = engine.start(k, {kk: state[kk] for kk in ("name", "draft", "verified_email", "salt", "preset", "marks", "merit", "reminded", "app",
                                                         "forms") if state.get(kk)})
    elif fresh and choice is not None and not text:
        turn = engine.start(k, {"forms": True} if state.get("forms") else None)   # an old button from a chat that has since restarted
    else:
        labels = list(state.get("labels") or [])
        said = text[:engine.MAX_TEXT] if text else (labels[choice - 1] if choice and 1 <= choice <= len(labels) else "")
        if said:
            db.add(BotMessage(conversation_id=conv.id, from_bot=False, text=said, created_at=now))
        if state.get("mode") == "live" and conv.live == "ENDED" and text:
            state["mode"] = None                      # the office ended the chat: back to the bot
        turn = engine.respond(k, state, text=text, choice=choice)
    st = turn.state
    msgs = list(turn.messages)
    ref = None
    app: BotApplication | None = None
    track_app: BotApplication | None = None          # an application to show as a timeline under the last message
    alerts: list[tuple[str, dict]] = []
    for e in turn.effects:
        if e.kind == "application":
            ref = await _next_ref(db)
            d = e.data
            fee = int(d.get("fee") or 0)
            app = BotApplication(ref=ref, name=str(d.get("name", ""))[:150], phone=str(d.get("phone", ""))[:30], program=str(d.get("program", ""))[:200],
                                 answers=dict(d.get("answers") or {}), channel=channel, status="NEW", notes="", conversation_id=conv.id,
                                 email=str(d.get("email", ""))[:254], email_verified=bool(d.get("email")), cnic=str(d.get("cnic", ""))[:20],
                                 source=conv.source or "", fee_due=fee, payment_status="DUE" if fee > 0 else "NONE", merit=dict(d.get("merit") or {}),
                                 matric_pct=_pct((d.get("answers") or {}).get("matric")), inter_pct=_pct((d.get("answers") or {}).get("inter")))
            db.add(app)
            await db.flush()
            track_app = app
            if app.email:
                st["app"] = {**(st.get("app") or {}), "id": str(app.id), "ref": ref, "fee": fee, "prog": app.program}
                await applicant.mail_received(db, app)
            alerts.append(("application", {"name": str(d.get("name", "")), "phone": str(d.get("phone", "")), "program": str(d.get("program", "")), "ref": ref}))
        elif e.kind == "callback":
            d = e.data
            db.add(BotCallback(name=str(d.get("name", ""))[:150], phone=str(d.get("phone", ""))[:30], program=str(d.get("program", ""))[:200],
                               channel=channel, status="NEW", notes="", conversation_id=conv.id))
            alerts.append(("callback", {"name": str(d.get("name", "")), "phone": str(d.get("phone", "")), "program": str(d.get("program", ""))}))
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
        elif e.kind == "send_code":
            err = await applicant.send_code(db, st, str(e.data.get("email", "")), str(e.data.get("purpose", "apply")))
            if err:
                msgs = [engine.Message(err, [engine.Option("Change the email", {"t": "change_email"}), engine.MENU])]
        elif e.kind == "status_lookup":
            found = await applicant.find(db, str(e.data.get("ref", "")))
            st["st_ref"] = str(e.data.get("ref", ""))
            if found is None or not found.email:
                msgs = [engine.Message(f"I couldn't find an application with reference {st['st_ref']}. Please check the number in your email "
                                       "and type it again.", [engine.MENU])]
                st["mode"] = "st_ref"
            else:
                err = await applicant.send_code(db, st, found.email, "status")
                st["st_app"] = str(found.id)
                msgs = [engine.Message(err or f"Found it! To keep it private, I've sent a 6-digit code to {_masked(found.email)}. Please type it here.",
                                       [engine.Option("Send the code again", {"t": "st_resend"}), engine.MENU], input="" if err else "code")]
                st["mode"] = "st_code" if not err else None
        elif e.kind == "status_show":
            sid_ = st.get("st_app") or (st.get("app") or {}).get("id")
            found = await db.get(BotApplication, uuid.UUID(sid_)) if sid_ else None
            if found is None:
                msgs = [engine._menu(k, st)]
            else:
                body, opts, need = await applicant.status_card(db, found, applicant.setup_of(s))
                track_app = found
                st["app"] = {"id": str(found.id), "ref": found.ref, "fee": found.fee_due, "prog": found.program}
                st["need"] = need
                st["vc"] = {}
                msgs = [engine.Message(body, [engine.Option(lab, act, url=url) for lab, act, url in opts] + [engine.MENU])]
        elif e.kind == "payment":
            await applicant.save_payment(db, conv, e.data, st.pop("shot", None) or {})
            if st.get("app", {}).get("id"):
                a = await db.get(BotApplication, uuid.UUID(st["app"]["id"]))
                alerts.append(("payment", {"name": a.name if a else "", "phone": a.phone if a else "", "program": a.program if a else "",
                                           "ref": a.ref if a else ""}))
        elif e.kind == "visit":
            v = await applicant.save_visit(db, conv, e.data)
            alerts.append(("visit", {"name": v.name, "phone": v.phone, "program": str(e.data.get("label") or "")}))
        elif e.kind == "quota" and (st.get("app") or {}).get("id"):
            a = await db.get(BotApplication, uuid.UUID(st["app"]["id"]))
            if a:
                a.quota = str(e.data.get("v") or "")[:30]
        elif e.kind == "book_slot" and (st.get("app") or {}).get("id"):
            a = await db.get(BotApplication, uuid.UUID(st["app"]["id"]))
            said = await applicant.book_slot(db, a, applicant.setup_of(s), str(e.data.get("id"))) if a else "Please open your application again."
            opts = [engine.Option("Download my roll number slip (PDF)", {"t": "link"}, url=applicant.slip_url(a))] if a and a.roll_no else []
            msgs = [engine.Message(said, opts + [engine.Option("Check my application", {"t": "status_again"}), engine.MENU])]
        elif e.kind == "offer_answer" and (st.get("app") or {}).get("id"):
            from app.admission_bot import merit as merit_lists

            a = await db.get(BotApplication, uuid.UUID(st["app"]["id"]))
            said = await merit_lists.answer(db, a, bool(e.data.get("accept"))) if a else "Please open your application again."
            msgs = [engine.Message(said, [engine.MENU])]
        elif e.kind == "live_start":
            conv.live, conv.live_at = "WAITING", now
            alerts.append(("live", {"name": str(e.data.get("name") or ""), "phone": "", "program": ""}))
        elif e.kind == "live_msg":
            conv.live_at = now
            if conv.live in ("", "ENDED"):
                conv.live = "WAITING"
        elif e.kind == "live_end":
            conv.live = "ENDED"
    if app is None and (st.get("app") or {}).get("id"):
        app = await db.get(BotApplication, uuid.UUID(st["app"]["id"]))
    out = []
    for m in msgs:
        body = m.text.replace("{ref}", ref or (app.ref if app else ""))
        urls = [(applicant.receipt_url(app) if (o.url == "{receipt}" and app) else applicant.challan_url(app) if (o.url == "{challan}" and app)
                 else "" if o.url in ("{receipt}", "{challan}") else o.url) for o in m.options]
        out.append({"text": body, "options": [o.label for o in m.options], "urls": urls, "upload": m.upload, "input": m.input, "form": m.form, "more": m.more})
        db.add(BotMessage(conversation_id=conv.id, from_bot=True, text=body, created_at=now))
    if track_app is not None and out:
        out[-1]["track"] = await applicant.tracker(db, track_app, applicant.setup_of(s))
        out[-1]["wa_text"] = f"Assalam o Alaikum. My admission application reference is {track_app.ref} ({track_app.name})."
    shown = msgs[-1].options if msgs else []
    if msgs:
        st["options"] = [o.action for o in shown]
        st["labels"] = [o.label for o in shown]
    conv.state = st
    conv.last_at = now
    conv.turns = (conv.turns or 0) + 1
    await db.flush()
    if alerts:
        from app.admission_bot import alerts as staff_alerts

        for kind, data in alerts:
            try:
                async with db.begin_nested():          # an alert that fails must never lose the application itself
                    await staff_alerts.send(db, kind, **data)
            except Exception:  # noqa: BLE001
                import logging

                logging.getLogger(__name__).exception("admission bot: could not alert the team about a new %s", kind)
    return {"session": token, "live": True, "messages": out, "chat": {"mode": st.get("mode"), "live": conv.live}}


def _pct(v) -> float | None:
    from app.admission_bot import portal as P

    return P.marks(str(v)) if v else None


def _masked(e: str) -> str:
    from app.admission_bot import portal as P

    return P.masked(e)


def campaign(s: BotSettings, src: str | None) -> str:
    """Where a chat came from: a campaign the institute made (?src=facebook), "website" for the embedded chat, else ""."""
    from app.admission_bot import portal as P

    src = (src or "").strip().lower()[:40]
    if not src:
        return ""
    if src == "website":
        return "website"
    return src if any(c.get("slug") == src for c in P.setup(s.admission).get("campaigns") or []) else ""


async def forget_old(db: AsyncSession) -> int:
    """Delete chat logs older than KEEP_MESSAGES (applications and call-backs stay)."""
    from sqlalchemy import delete

    cut = _now() - KEEP_MESSAGES
    res = await db.execute(delete(BotConversation).where(BotConversation.last_at < cut))
    return res.rowcount or 0
