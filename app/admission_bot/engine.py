"""The admission bot's conversation, independent of any channel and of the database.

    turn = respond(knowledge, state, text="2")          # or choice=1 for the first option shown last time
    turn.messages  -> what to show: text plus options (buttons on the website, a numbered list on WhatsApp)
    turn.state     -> store it and pass it back next time
    turn.effects   -> what to save: an application, a call-back request, a question it could not answer

Everything the bot says comes from `Knowledge`, which holds only what the institute has made public. Nothing here can
read a student record, so no wording of a question can make the bot reveal one.

The tone is friendly and varied (it changes its words from turn to turn and uses the person's first name once known),
and every answer ends with next steps, so the person never reaches a dead end.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_TEXT = 500


@dataclass(frozen=True)
class Item:
    id: str
    kind: str                     # text | programs | fees | apply | ai | callback | link
    title: str
    answer: str = ""
    url: str = ""


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    prompt: str
    type: str = "text"            # text | phone | cnic | email | marks | program | choice | number
    rule: str = "required"        # required | optional | off
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProgramFees:
    """One program's fees for a newcomer: what is charged in the first semester, and what comes later."""
    program: str                                   # "BS Nursing (4 years)"
    items: tuple[tuple[str, str], ...]             # ("Tuition fee", "Rs 90,000 (in 2 instalments)")
    total: str = ""                                # "Rs 120,000"
    term: str = ""                                 # "Fall 2026"
    later: tuple[str, ...] = ()                    # fee names charged only in later semesters
    keys: tuple[str, ...] = ()                     # words people may type for it: "bsn", "nursing"


@dataclass(frozen=True)
class Knowledge:
    institute: str
    greeting: str
    items: tuple[Item, ...]
    fields: tuple[Field, ...]
    programs: tuple[str, ...] = ()
    fee_programs: tuple[ProgramFees, ...] = ()
    office_phone: str = ""
    after_submit: str = ""
    ai_enabled: bool = False


@dataclass
class Option:
    label: str
    action: dict


@dataclass
class Message:
    text: str
    options: list[Option] = field(default_factory=list)


@dataclass
class Effect:
    kind: str                     # application | callback | unanswered
    data: dict


@dataclass
class Turn:
    messages: list[Message]
    state: dict
    effects: list[Effect] = field(default_factory=list)


# ------------------------------------------------------------------ wording
_ACK = ("Sure!", "Of course!", "Happy to help!", "Great question!", "Here you go.")
_MORE = ("Anything else I can help you with{name}?", "What would you like to do next{name}?", "Is there anything else you'd like to know{name}?")
_GOT_IT = ("Got it.", "Thanks!", "Perfect.", "Noted.", "Great.")
QUALIFICATIONS = ("Matric / O-level", "FSc / FA / ICS / ICom / A-level", "Bachelor's", "Other")
_WORDS = {      # what people type -> which kind of answer they mean (English, Roman Urdu, Urdu)
    "fees": r"\b(fee|fees|charges|dues|kitni|kitna|paise|qeemat|cost|price)\b|فیس",
    "programs": r"\b(program|programs|programme|course|courses|degree|subjects?|kon kon|konse|kaunse|admission kis)\b|پروگرام|کورس",
    "apply": r"\b(apply|application|form|enrol|enroll|dakhla|daakhla|register)\b|داخلہ",
    "callback": r"\b(call me|callback|call back|contact me|phone me|rabta)\b",
}
# someone's own record (attendance, result, marks, dues): never answered here, whoever asks
_RECORD = r"\b(attendance|haazri|hazri|result|results|marks|gpa|cgpa|grade|grades|dues|challan|fine)\b"
_SOMEONE = r"\d{4,}|\broll\b|\b(my|mera|meri|mere|his|her|son|daughter|beta|beti|student)\b"
_CONTACT = r"\b(contact|phone|number|address|location|where|kahan|kahaan|timing|timings|office)\b|پتہ|رابطہ"
_DOCS = r"\b(document|documents|papers|required|requirements|merit|eligibility|criteria|last date|deadline|date|dates|kab)\b"


def _pick(bank: tuple[str, ...], state: dict) -> str:
    return bank[int(state.get("turn", 0)) % len(bank)]


def _name(state: dict) -> str:
    n = (state.get("name") or "").strip().split(" ")[0]
    return f", {n}" if n else ""


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


# ------------------------------------------------------------------ menu and answers
def menu_items(k: Knowledge) -> list[Item]:
    return [i for i in k.items if i.kind != "ai" or k.ai_enabled]


def _by_kind(k: Knowledge, kind: str) -> Item | None:
    return next((i for i in menu_items(k) if i.kind == kind), None)


def _opt_item(it: Item, label: str | None = None) -> Option:
    return Option(label or it.title, {"t": "item", "id": it.id})


MENU = Option("Back to menu", {"t": "menu"})


def _menu(k: Knowledge, state: dict, lead: str | None = None) -> Message:
    text = lead if lead is not None else (k.greeting or f"Assalam-o-Alaikum! Welcome to {k.institute} admissions. How can I help you today?")
    return Message(text, [_opt_item(i) for i in menu_items(k)])


def _next_steps(k: Knowledge, after: str) -> list[Option]:
    out: list[Option] = []

    def add(kind: str, label: str | None = None) -> None:
        it = _by_kind(k, kind)
        if it and all(o.action.get("id") != it.id for o in out):
            out.append(_opt_item(it, label))

    if after == "programs":
        add("fees", "See the fee structure")
        add("apply")
    elif after == "fees":
        add("apply")
        add("callback")
    elif after in ("apply_done", "callback_done"):
        add("programs")
        add("fees")
    elif after == "ai":
        out.append(Option("Ask another question", {"t": "ask"}))
        add("apply")
    else:
        add("apply")
        add("callback")
    out.append(MENU)
    return out


def _answer(k: Knowledge, it: Item, state: dict) -> tuple[list[Message], dict]:
    more = _pick(_MORE, state).format(name=_name(state))
    if it.kind == "programs":
        office = f" at {k.office_phone}" if k.office_phone else ""
        body = "\n".join(f"• {p}" for p in k.programs) if k.programs else f"For the programs we offer this year, please contact the admissions office{office}."
        head = f"{_pick(_ACK, state)} These are the programs we offer:\n\n" if k.programs else ""
        return [Message(f"{head}{body}\n\n{more}", _next_steps(k, "programs"))], {}
    if it.kind == "fees":
        if not k.fee_programs:
            office = f" at {k.office_phone}" if k.office_phone else ""
            return [Message(f"For the current fees, please contact the admissions office{office}; they will give you the exact amount for "
                            f"your program.\n\n{more}", _next_steps(k, "fees"))], {}
        if len(k.fee_programs) == 1:
            return [_fee_card(k, 0, state)], {}
        return [_fee_pick(k, state)], {}
    if it.kind == "apply":
        return _start_apply(k, state)
    if it.kind == "callback":
        return [Message("Sure, someone from the admissions office will call you. What's your name?", [Option("Cancel", {"t": "menu"})])], {"mode": "cb_name"}
    if it.kind == "ai":
        return [Message("Go ahead, ask me anything about admissions. You can write in English, Urdu or Roman Urdu.", [MENU])], {"mode": "ask"}
    if it.kind == "link":
        return [Message(f"{it.answer or it.title}\n{it.url}\n\n{more}", _next_steps(k, "text"))], {}
    return [Message(f"{it.answer or 'This answer has not been written yet. Please ask the admissions office.'}\n\n{more}", _next_steps(k, "text"))], {}


def _fee_pick(k: Knowledge, state: dict, lead: str = "") -> Message:
    opts = [Option(pf.program, {"t": "fees_for", "i": i}) for i, pf in enumerate(k.fee_programs)] + [MENU]
    return Message(lead or f"{_pick(_ACK, state)} Each program has its own fees. Which program would you like the fees for?", opts)


def _fee_card(k: Knowledge, i: int, state: dict) -> Message:
    pf = k.fee_programs[i]
    lines = "\n".join(f"• {label}: {amount}" for label, amount in pf.items) or "• No fee is set for the first semester yet."
    term = f", {pf.term}" if pf.term else ""
    text = f"Fees for {pf.program}{term}:\n\n{lines}"
    if pf.total and len(pf.items) > 1:
        text += f"\n\nTotal for the first semester: {pf.total}"
    if pf.later:
        text += f"\nLater semesters also have: {', '.join(pf.later)}."
    text += "\n\nFees can change; the admissions office will confirm the exact amount when you apply."
    opts: list[Option] = []
    ap = _by_kind(k, "apply")
    if ap:
        opts.append(_opt_item(ap, "Apply for this program"))
    if len(k.fee_programs) > 1:
        opts.append(Option("Fees of another program", {"t": "fees_pick"}))
    cb = _by_kind(k, "callback")
    if cb:
        opts.append(_opt_item(cb))
    opts.append(MENU)
    return Message(text, opts)


def fee_program_in(k: Knowledge, text: str) -> int | None:
    """Which program a typed fee question names ("fee kitni hai bsn", "nursing ki fees"), if exactly one."""
    words = set(re.split(r"[^a-z0-9]+", _norm(text)))
    hits = [i for i, pf in enumerate(k.fee_programs) if any(w in words for w in pf.keys)]
    return hits[0] if len(hits) == 1 else None


# ------------------------------------------------------------------ the application form
def active_fields(k: Knowledge) -> list[Field]:
    return [f for f in k.fields if f.rule != "off"]


def _field_choices(k: Knowledge, f: Field) -> tuple[str, ...]:
    if f.type == "program":
        return k.programs
    if f.type == "choice":
        return f.choices or QUALIFICATIONS
    return ()


def _ask(k: Knowledge, i: int, state: dict, lead: str = "") -> Message:
    fs = active_fields(k)
    f = fs[i]
    opts = [Option(c, {"t": "val", "v": c}) for c in _field_choices(k, f)]
    if f.rule == "optional":
        opts.append(Option("Skip", {"t": "skip"}))
    if i > 0:
        opts.append(Option("Back", {"t": "back"}))
    opts.append(Option("Stop and go to menu", {"t": "menu"}))
    hint = " (optional)" if f.rule == "optional" else ""
    return Message(f"{lead}{i + 1} of {len(fs)}. {f.prompt}{hint}", opts)


def _start_apply(k: Knowledge, state: dict) -> tuple[list[Message], dict]:
    fs = active_fields(k)
    if not fs:
        return [Message("Applications through this chat aren't open right now. Please contact the admissions office.", _next_steps(k, "fees"))], {}
    intro = f"Wonderful{_name(state)}! I'll take your application in {len(fs)} quick questions. You can go back or stop at any time.\n\n"
    return [_ask(k, 0, state, intro)], {"mode": "apply", "step": 0, "draft": {}}


def check(f: Field, value: str) -> str | None:
    v = value.strip()
    digits = re.sub(r"\D", "", v)
    if f.type == "phone" and not (10 <= len(digits) <= 13):
        return "Please send a phone number like 03001234567."
    if f.type == "cnic" and len(digits) != 13:
        return "A CNIC or B-form number has 13 digits, like 35202-1234567-1."
    if f.type == "email" and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", v):
        return "That doesn't look like an email address. Please try again" + (", or choose Skip." if f.rule == "optional" else ".")
    if f.type == "marks" and not re.search(r"\d", v):
        return "Please send your marks like 870/1100 or 79%."
    if f.type == "number" and not re.fullmatch(r"\d+(\.\d+)?", v):
        return "Please send a number."
    if len(v) < 2:
        return "That seems a little short. Please try again."
    if len(v) > 200:
        return "That's a bit long. Please keep it under 200 characters."
    return None


def _summary(k: Knowledge, draft: dict) -> Message:
    lines = "\n".join(f"{f.label}: {draft.get(f.key) or '—'}" for f in active_fields(k))
    return Message(f"Almost done! Please check your application:\n\n{lines}\n\nIs everything correct?",
                   [Option("Yes, submit my application", {"t": "submit"}), Option("Change something (start again)", {"t": "apply"}),
                    Option("Cancel", {"t": "menu"})])


def _apply_value(k: Knowledge, state: dict, value: str) -> tuple[list[Message], dict]:
    fs = active_fields(k)
    step = int(state.get("step", 0))
    if step >= len(fs):
        return [_summary(k, state.get("draft") or {})], {"mode": "confirm"}
    f = fs[step]
    choices = _field_choices(k, f)
    if choices and value not in choices:
        match = next((c for c in choices if _norm(c) == _norm(value)), None)
        if match is None and f.type != "choice":
            return [_ask(k, step, state, "Please pick one of the options below.\n\n")], {}
        value = match or value
    err = check(f, value)
    if err:
        return [_ask(k, step, state, err + "\n\n")], {}
    draft = dict(state.get("draft") or {})
    draft[f.key] = value.strip()
    extra: dict = {"draft": draft}
    if f.key == "name" and not state.get("name"):
        extra["name"] = value.strip()
    if step + 1 < len(fs):
        nstate = {**state, **extra}
        return [_ask(k, step + 1, nstate, _pick(_GOT_IT, state) + " ")], {**extra, "step": step + 1}
    return [_summary(k, draft)], {**extra, "mode": "confirm"}


# ------------------------------------------------------------------ free questions
def match(k: Knowledge, text: str) -> Item | None:
    """The menu answer a typed question most likely means. Used when AI answers are off, and before asking the AI."""
    t = _norm(text)
    for kind, rx in _WORDS.items():
        if re.search(rx, t):
            it = _by_kind(k, kind)
            if it:
                return it
    texts = [i for i in menu_items(k) if i.kind == "text"]
    for rx in (_CONTACT, _DOCS):
        if re.search(rx, t):
            hit = (next((i for i in texts if re.search(rx, _norm(i.title))), None)            # "Contact and location" first,
                   or next((i for i in texts if re.search(rx, _norm(i.answer))), None))      # then an answer that mentions it
            if hit:
                return hit
    words = {w for w in re.split(r"[^a-z0-9؀-ۿ]+", t) if len(w) > 3}
    best, score = None, 0
    for i in texts:
        hay = _norm(i.title + " " + i.answer)
        s = sum(1 for w in words if w in hay) + 2 * sum(1 for w in words if w in _norm(i.title))
        if s > score:
            best, score = i, s
    return best if score >= 2 else None


# ------------------------------------------------------------------ one turn
def start(k: Knowledge, state: dict | None = None) -> Turn:
    st = {"turn": 0, **(state or {})}
    msg = _menu(k, st)
    st.update(mode=None, options=[o.action for o in msg.options], labels=[o.label for o in msg.options])
    return Turn([msg], st)


def respond(k: Knowledge, state: dict | None, text: str | None = None, choice: int | None = None) -> Turn:
    """One message from the person: typed `text`, or `choice` = 1-based number of an option shown last time."""
    st = dict(state or {})
    st["turn"] = int(st.get("turn", 0)) + 1
    effects: list[Effect] = []
    t = (text or "").strip()[:MAX_TEXT]
    last = list(st.get("options") or [])
    mode = st.get("mode")

    action: dict | None = None
    if choice is not None:
        action = last[choice - 1] if 1 <= choice <= len(last) else None
    elif t == "0" or re.fullmatch(r"(menu|main menu|start|restart|hi|hello|hey|salam|salaam|aoa|assalam.*|السلام.*)", t.lower()):
        action = {"t": "menu"}
    elif mode in ("apply", "cb_name", "cb_phone"):
        low = t.lower()
        if mode == "apply" and low in ("back", "skip"):
            action = next((a for a in last if a.get("t") == low), {"t": low})     # "skip" on a required one: says so
        elif re.fullmatch(r"\d{1,2}", t) and _expects_choice(k, st):
            n = int(t)
            action = last[n - 1] if 1 <= n <= len(last) else None
    elif re.fullmatch(r"\d{1,2}", t):
        n = int(t)
        action = last[n - 1] if 1 <= n <= len(last) else {"t": "bad_number"}

    msgs: list[Message]
    upd: dict = {}
    if action is not None:
        msgs, upd, effects = _act(k, st, action)
    elif mode == "apply":
        msgs, upd = _apply_value(k, st, t) if t else ([_ask(k, int(st.get("step", 0)), st)], {})
    elif mode == "confirm":
        msgs = [Message("Please choose one of the options below.", _summary(k, st.get("draft") or {}).options)]
    elif mode == "cb_name":
        if len(t) < 2:
            msgs = [Message("What name should the office ask for?", [Option("Cancel", {"t": "menu"})])]
        else:
            first = t.split(" ")[0]
            msgs, upd = [Message(f"Nice to meet you, {first}! What's the best phone number to reach you?", [Option("Cancel", {"t": "menu"})])], \
                {"mode": "cb_phone", "cb": {"name": t[:150]}, "name": st.get("name") or t[:150]}
    elif mode == "cb_phone":
        if not (10 <= len(re.sub(r"\D", "", t)) <= 13):
            msgs = [Message("Please send a phone number like 03001234567.", [Option("Cancel", {"t": "menu"})])]
        else:
            cb = {**(st.get("cb") or {}), "phone": t[:30]}
            opts = [Option(p, {"t": "cb_prog", "v": p}) for p in k.programs] + [Option("Not sure yet", {"t": "cb_prog", "v": ""})]
            msgs, upd = [Message("Which program are you interested in?", opts)], {"mode": "cb_prog", "cb": cb}
    elif mode == "cb_prog":
        msgs, upd, effects = _act(k, st, {"t": "cb_prog", "v": t[:200]})
    elif not t:
        msgs = [_menu(k, st)]
    else:
        msgs, upd, effects = _free(k, st, t)

    st.update(upd)
    shown = msgs[-1].options if msgs else []
    st["options"] = [o.action for o in shown]
    st["labels"] = [o.label for o in shown]
    return Turn(msgs, st, effects)


def _expects_choice(k: Knowledge, st: dict) -> bool:
    if st.get("mode") != "apply":
        return False
    fs = active_fields(k)
    step = int(st.get("step", 0))
    return step < len(fs) and bool(_field_choices(k, fs[step]))


def _act(k: Knowledge, st: dict, a: dict) -> tuple[list[Message], dict, list[Effect]]:
    t = a.get("t")
    if t == "menu":
        return [_menu(k, st, None if st.get("turn", 0) <= 1 else f"Here's the menu again{_name(st)}. What would you like to know?")], \
            {"mode": None, "step": 0, "draft": {}, "cb": {}}, []
    if t == "bad_number":
        return [Message("Hmm, I don't have that number. Please pick one of these:", _menu(k, st).options)], {"mode": None}, []
    if t == "item":
        it = next((i for i in k.items if i.id == a.get("id")), None)
        if not it:
            return [_menu(k, st, "That option has changed. Here's the latest menu:")], {"mode": None}, []
        msgs, upd = _answer(k, it, st)
        return msgs, {"mode": None, **upd}, []
    if t == "ask":
        it = _by_kind(k, "ai")
        return ([Message("Sure, what would you like to know?", [MENU])], {"mode": "ask"}, []) if it else \
            ([_menu(k, st)], {"mode": None}, [])
    if t == "fees_for":
        i = int(a.get("i", -1))
        if 0 <= i < len(k.fee_programs):
            return [_fee_card(k, i, st)], {"mode": None}, []
        return [_menu(k, st)], {"mode": None}, []
    if t == "fees_pick":
        return [_fee_pick(k, st, "Sure. Which program?")], {"mode": None}, []
    if t == "apply":
        msgs, upd = _start_apply(k, st)
        return msgs, upd, []
    if t == "val":
        msgs, upd = _apply_value(k, st, str(a.get("v", "")))
        return msgs, upd, []
    if t == "skip":
        fs, step = active_fields(k), int(st.get("step", 0))
        if step < len(fs) and fs[step].rule == "optional":
            if step + 1 < len(fs):
                return [_ask(k, step + 1, st, "No problem. ")], {"step": step + 1}, []
            return [_summary(k, st.get("draft") or {})], {"mode": "confirm"}, []
        return [_ask(k, step, st, "This one is needed, sorry. ")], {}, []
    if t == "back":
        step = max(0, int(st.get("step", 0)) - 1)
        return [_ask(k, step, st)], {"step": step, "mode": "apply"}, []
    if t == "submit":
        draft = dict(st.get("draft") or {})
        fs = active_fields(k)
        missing = [f for f in fs if f.rule == "required" and not draft.get(f.key)]
        if missing:
            i = fs.index(missing[0])
            return [_ask(k, i, st, "One thing is still missing. ")], {"mode": "apply", "step": i}, []
        name = draft.get("name") or st.get("name") or ""
        prog = next((draft[f.key] for f in fs if f.type == "program" and draft.get(f.key)), "")
        phone = next((draft[f.key] for f in fs if f.type == "phone" and draft.get(f.key)), "")
        after = k.after_submit or "The admissions office will contact you soon."
        text = (f"Thank you{_name(st)}! Your application has been received.\nReference number: {{ref}}\n\n{after}\n\n"
                "Please keep your reference number. Is there anything else I can help you with?")
        eff = Effect("application", {"name": name, "phone": phone, "program": prog, "answers": draft})
        return [Message(text, _next_steps(k, "apply_done"))], {"mode": None, "step": 0, "draft": {}}, [eff]
    if t == "cb_prog":
        cb = {**(st.get("cb") or {}), "program": str(a.get("v", ""))}
        if not cb.get("name") or not cb.get("phone"):
            return [_menu(k, st)], {"mode": None, "cb": {}}, []
        first = cb["name"].split(" ")[0]
        msg = (f"Done, {first}! The admissions office will call you on {cb['phone']}" + (f" about {cb['program']}" if cb["program"] else "") +
               ".\n\nWhile you wait, would you like to apply now? It only takes a couple of minutes.")
        opts = _next_steps(k, "callback_done")
        ap = _by_kind(k, "apply")
        if ap:
            opts.insert(0, _opt_item(ap, "Yes, apply now"))
        return [Message(msg, opts)], {"mode": None, "cb": {}}, [Effect("callback", cb)]
    return [_menu(k, st)], {"mode": None}, []


def _free(k: Knowledge, st: dict, t: str) -> tuple[list[Message], dict, list[Effect]]:
    """Something typed that is not a menu number. Answers from the menu when it can; otherwise it says so, honestly."""
    low = _norm(t)
    if re.search(_RECORD, low) and re.search(_SOMEONE, low):
        return ([Message("I can't look up anyone's attendance, results, marks or fees here, to keep every student's information private. "
                         "Students and parents can see all of that by signing in to the portal with their own account.\n\n"
                         + _pick(_MORE, st).format(name=_name(st)), _next_steps(k, "text"))], {"mode": None}, [])
    it = match(k, t)
    if it and it.kind == "fees":
        i = fee_program_in(k, t)
        if i is not None:
            return [_fee_card(k, i, st)], {"mode": None}, []
    if it:
        msgs, upd = _answer(k, it, st)
        return msgs, {"mode": None, **upd}, []
    cb = _by_kind(k, "callback")
    phone = f" at {k.office_phone}" if k.office_phone else ""
    opts = ([_opt_item(cb)] if cb else []) + [o for o in _next_steps(k, "ai") if not (cb and o.action.get("id") == cb.id)]
    return ([Message(f"Sorry{_name(st)}, I don't have that information yet. The admissions office{phone} can help you with it.", opts)],
            {"mode": None}, [Effect("unanswered", {"question": t[:500]})])
