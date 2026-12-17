"""The admission portal's conversations, used by engine.py while the portal is on. Pure like the engine: no database.

    merit      pick a program -> Matric marks -> FSc/Inter marks -> entry test (if it counts) -> eligible? aggregate
    calculator pick a program -> marks (for a merit scholarship) -> Hafiz-e-Quran? -> sibling / parent here? -> the fee
    apply      (engine.py's form) -> email checked with a 6-digit code -> submit -> documents -> processing fee -> receipt
    status     reference -> 6-digit code to the application's email -> status, receipt, what is still missing
    visit      day -> time -> name -> phone -> email -> booked
    human      office hours: live chat with the admission officer; otherwise a call-back

Things only the server can do (send the code, find an application, save a payment) are Effects; the service adds the
messages that need the database (the status card) and fills {ref} and {receipt}.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from app.admission_bot import portal as P
from app.admission_bot.engine import MENU, Effect, Knowledge, Message, Option, _by_kind, _name, _opt_item, _pick

CODE_MINUTES = 15
CODE_TRIES = 5
MODES = {"m_prog", "m_matric", "m_inter", "m_test", "c_prog", "c_marks", "c_hafiz", "c_family", "verify", "docs", "pay_method", "pay_txn",
         "pay_shot", "st_ref", "st_code", "v_day", "v_time", "v_name", "v_phone", "v_email", "v_confirm", "live", "quota", "book"}
TEXT_MODES = {"m_matric", "m_inter", "m_test", "c_marks", "verify", "pay_txn", "st_ref", "st_code", "v_name", "v_phone", "v_email", "live"}
_ACK = ("Sure!", "Of course!", "Happy to help!", "Great.")


@dataclass(frozen=True)
class Portal:
    """What the portal may use in a chat, prepared by the service from the setup and the database."""
    rules: tuple[tuple[str, dict], ...] = ()                  # (program label, its rule with "fee")
    default_fee: int = 0
    docs: tuple[tuple[str, str, bool], ...] = ()              # (key, label, required)
    accounts: tuple[tuple[str, str, str], ...] = ()           # (JAZZCASH | EASYPAISA | BANK, "JazzCash", details)
    challan: bool = False                                     # a bank account is set: the fee can be paid with a printed challan
    scholarships: dict = field(default_factory=dict)
    fee_items: tuple[tuple[str, tuple[tuple[str, int], ...]], ...] = ()     # (program, ((fee label, rupees), ...)) first semester
    deadline: str = ""
    days_left: int | None = None
    slots: tuple[dict, ...] = ()
    live_on: bool = False
    live_open: bool = False
    hours: str = ""
    now: float = 0.0
    exam_slots: tuple[dict, ...] = ()     # tests and interviews: {id, kind: test|interview, label, left, programs: [ids]}


def portal(k: Knowledge) -> Portal | None:
    return getattr(k, "portal", None)


def code_hash(salt: str, code: str) -> str:
    return hashlib.sha256(f"{salt}:{code.strip()}".encode()).hexdigest()


def _stop(label: str = "Stop and go to menu") -> Option:
    return Option(label, {"t": "menu"})


def _fee_of(p: Portal, program: str) -> int:
    r = next((r for name, r in p.rules if name == program), None)
    return int(r["fee"]) if r and r.get("fee") not in (None, "") else p.default_fee


# ------------------------------------------------------------------ starting a portal item from the menu
def start(k: Knowledge, kind: str, st: dict) -> tuple[list[Message], dict, list[Effect]]:
    p = portal(k)
    if p is None:
        return [Message("That isn't available right now.", [MENU])], {"mode": None}, []
    if kind == "merit":
        progs = [name for name, _ in p.rules]
        if not progs:
            return [Message("The merit criteria for this year haven't been published yet. The admissions office can tell you.", _after(k))], {"mode": None}, []
        if len(progs) == 1:
            return _merit_ask_matric(k, st, progs[0])
        return [Message(f"{_pick(_ACK, st)} Let's check your eligibility and merit. Which program?",
                        [Option(n, {"t": "m_prog", "v": n}) for n in progs] + [MENU])], {"mode": "m_prog", "mt": {}}, []
    if kind == "calculator":
        progs = [name for name, _ in p.fee_items]
        if not progs:
            return [Message("The fees for this year haven't been published yet. The admissions office can tell you.", _after(k))], {"mode": None}, []
        return [Message("Let's work out your fee, with any scholarship you may get. Which program?",
                        [Option(n, {"t": "c_prog", "v": n}) for n in progs] + [MENU])], {"mode": "c_prog", "ct": {}}, []
    if kind == "status":
        return [Message("Please type your application reference number, like ADM-2027-0012. You'll find it in the email we sent you.",
                        [MENU])], {"mode": "st_ref"}, []
    if kind == "visit":
        if not p.slots:
            return [Message("There are no visit slots open right now. Would you like the office to call you instead?", _after(k, callback_first=True))], \
                {"mode": None}, []
        days = []
        for s in p.slots:
            if s["day"] not in [d["day"] for d in days]:
                days.append(s)
        return [Message("You're welcome to visit the campus and meet our admission counsellor. Which day suits you?",
                        [Option(s["label"].split(",")[0], {"t": "v_day", "v": s["day"]}) for s in days[:10]] + [MENU])], {"mode": "v_day", "vt": {}}, []
    if kind == "human":
        if not p.live_on or not p.live_open:
            hrs = f" The admission office is available here {p.hours}." if p.hours and p.live_on else ""
            return [Message(f"Our admission officer isn't online right now.{hrs} Would you like them to call you back?", _after(k, callback_first=True))], \
                {"mode": None}, []
        return [Message("Connecting you to an admission officer… Please type your question, and they will reply here in a few minutes.",
                        [Option("End the chat", {"t": "live_end"})])], {"mode": "live"}, [Effect("live_start", {"name": st.get("name") or ""})]
    return [Message("That isn't available right now.", [MENU])], {"mode": None}, []


def _after(k: Knowledge, *, callback_first: bool = False) -> list[Option]:
    out = []
    for kind in (("callback", "apply") if callback_first else ("apply", "callback")):
        it = _by_kind(k, kind)
        if it:
            out.append(_opt_item(it))
    return out + [MENU]


# ------------------------------------------------------------------ merit
def _rule(p: Portal, program: str) -> dict | None:
    return next((r for name, r in p.rules if name == program), None)


def _merit_ask_matric(k: Knowledge, st: dict, program: str) -> tuple[list[Message], dict, list[Effect]]:
    known = (st.get("marks") or {}).get("matric")
    mt = {"prog": program}
    if known is not None:
        mt["matric"] = known
        return _merit_ask_inter(k, st, mt)
    return [Message(f"{program}. What were your Matric (or O-level) marks? For example 950/1100 or 86%.", [MENU], input="marks")], {"mode": "m_matric", "mt": mt}, []


def _merit_ask_inter(k: Knowledge, st: dict, mt: dict) -> tuple[list[Message], dict, list[Effect]]:
    known = (st.get("marks") or {}).get("inter")
    if known is not None:
        mt["inter"] = known
        return _merit_ask_test(k, st, mt)
    return [Message("And your FSc / Inter (or A-level) marks? If the final result isn't out yet, send your Part-1 marks, like 470/550.",
                    [Option("Result not out yet", {"t": "m_inter_none"}), MENU], input="marks")], {"mode": "m_inter", "mt": mt}, []


def _merit_ask_test(k: Knowledge, st: dict, mt: dict) -> tuple[list[Message], dict, list[Effect]]:
    r = _rule(portal(k), mt["prog"]) or {}
    if float(r.get("w_test") or 0) > 0:
        return [Message(f"The entry test counts {P.pct(float(r['w_test']))} of the merit. If you've taken it, send your score like 65/100.",
                        [Option("Not taken yet", {"t": "m_test_none"}), MENU], input="marks")], {"mode": "m_test", "mt": mt}, []
    return _merit_result(k, st, mt)


def _merit_result(k: Knowledge, st: dict, mt: dict) -> tuple[list[Message], dict, list[Effect]]:
    p = portal(k)
    r = _rule(p, mt["prog"]) or dict(P.RULE_DEFAULT)
    m = P.merit(r, mt.get("matric"), mt.get("inter"), mt.get("test"))
    text = P.merit_text(mt["prog"], r, m)
    others = []
    if not m["eligible"]:
        for name, rr in p.rules:
            if name != mt["prog"] and P.merit(rr, mt.get("matric"), mt.get("inter"), mt.get("test"))["eligible"]:
                others.append(name)
        if others:
            text += "\n\nWith these marks you can apply for: " + ", ".join(others[:6]) + "."
    if p.deadline:
        text += f"\n\nLast date to apply: {p.deadline}" + (f" ({p.days_left} days left)." if p.days_left is not None and p.days_left >= 0 else ".")
    text += "\n\nThis is a guide; the admissions office confirms the final merit."
    opts = []
    ap = _by_kind(k, "apply")
    if ap and m["eligible"]:
        opts.append(Option("Apply for this program", {"t": "apply_for", "v": mt["prog"]}))
    calc = _by_kind(k, "calculator")
    if calc:
        opts.append(_opt_item(calc, "Work out my fee and scholarship"))
    opts.append(Option("Check another program", {"t": "m_again"}))
    opts.append(MENU)
    marks = {kk: mt[kk] for kk in ("matric", "inter") if mt.get(kk) is not None}
    snap = {"program": mt["prog"], "matric": mt.get("matric"), "inter": mt.get("inter"), "test": mt.get("test"),
            "aggregate": m["aggregate"], "eligible": m["eligible"]}
    return [Message(text, opts)], {"mode": None, "marks": {**(st.get("marks") or {}), **marks}, "merit": snap}, []


# ------------------------------------------------------------------ fee calculator
def _calc_next(k: Knowledge, st: dict, ct: dict) -> tuple[list[Message], dict, list[Effect]]:
    sch = portal(k).scholarships or {}
    marks = st.get("marks") or {}
    if sch.get("merit") and "marks" not in ct:
        known = marks.get("inter", marks.get("matric"))
        if known is not None:
            ct["marks"] = known
        else:
            return [Message("Merit scholarships go by your marks. What were your FSc / Inter marks (or Matric, if Inter isn't out yet)? "
                            "For example 870/1100 or 79%.", [Option("Skip", {"t": "c_skip_marks"}), MENU], input="marks")], {"mode": "c_marks", "ct": ct}, []
    if float(sch.get("hafiz") or 0) and "hafiz" not in ct:
        return [Message("Are you a Hafiz-e-Quran?", [Option("Yes", {"t": "c_hafiz", "v": True}), Option("No", {"t": "c_hafiz", "v": False}), MENU])], \
            {"mode": "c_hafiz", "ct": ct}, []
    fam = [(key, label) for key, label in (("sibling", "A brother or sister studies here"), ("employee", "A parent works here")) if float(sch.get(key) or 0)]
    if fam and "family" not in ct:
        return [Message("Does any of these apply to you?", [Option(label, {"t": "c_family", "v": key}) for key, label in fam] +
                        [Option("None of these", {"t": "c_family", "v": ""}), MENU])], {"mode": "c_family", "ct": ct}, []
    return _calc_result(k, st, ct)


def _calc_result(k: Knowledge, st: dict, ct: dict) -> tuple[list[Message], dict, list[Effect]]:
    p = portal(k)
    sch = p.scholarships or {}
    items = list(next((it for name, it in p.fee_items if name == ct["prog"]), ()))
    off, reasons, how = P.scholarship(sch, marks_pct=ct.get("marks"), hafiz=bool(ct.get("hafiz")), family=ct.get("family") or "")
    rows, before, after = P.apply_discount(items, off, sch.get("applies_to") or "tuition")
    lines = [f"First semester for {ct['prog']}:", ""]
    for label, amt, disc in rows:
        lines.append(f"• {label}: {P.rs(amt)}" + (f"  − {P.rs(disc)}" if disc else ""))
    lines.append("")
    if off:
        lines.append("Scholarship: " + "; ".join(reasons) + ".")
        if how == "largest" and len(reasons) > 1:
            lines.append(f"Only the largest one applies: {P.pct(off)}.")
        lines.append(f"Total before scholarship: {P.rs(before)}")
        lines.append(f"You would pay: {P.rs(after)} (you save {P.rs(before - after)})")
    else:
        lines.append(f"Total: {P.rs(before)}")
    if sch.get("need_note"):
        lines.append("")
        lines.append(f"Need-based / orphan support: {sch['need_note']}")
    fee = _fee_of(p, ct["prog"])
    if fee:
        lines.append("")
        lines.append(f"The application processing fee is {P.rs(fee)}, paid when you apply.")
    lines.append("")
    lines.append("This is an estimate; the admissions office confirms scholarships after checking your documents.")
    opts = []
    if _by_kind(k, "apply"):
        opts.append(Option("Apply for this program", {"t": "apply_for", "v": ct["prog"]}))
    opts += [Option("Another program", {"t": "c_again"}), MENU]
    return [Message("\n".join(lines), opts)], {"mode": None}, []


# ------------------------------------------------------------------ after the form: email code, documents, payment
def send_code(k: Knowledge, st: dict, email: str, purpose: str, lead: str = "") -> tuple[list[Message], dict, list[Effect]]:
    msg = Message(f"{lead}I've sent a 6-digit code to {P.masked(email)}. Please type it here to confirm your email. "
                  "(It can take a minute; check your spam folder too.)",
                  [Option("Send the code again", {"t": "resend"}), Option("Change the email", {"t": "change_email"}), _stop()], input="code")
    return [msg], {"mode": "verify", "vfor": purpose, "vemail": email}, [Effect("send_code", {"email": email, "purpose": purpose})]


def verify(k: Knowledge, st: dict, typed: str) -> tuple[bool, str]:
    """(ok, message when not ok). The service put the code's hash, its expiry and the salt in the state."""
    vc = st.get("vc") or {}
    code = re.sub(r"\D", "", typed)
    if not vc:
        return False, "The code could not be sent. Tap “Send the code again”."
    if (portal(k).now or 0) > float(vc.get("exp") or 0):
        return False, "That code has expired. Tap “Send the code again” for a new one."
    if int(vc.get("tries") or 0) >= CODE_TRIES:
        return False, "Too many wrong tries. Tap “Send the code again” for a new code."
    if len(code) != 6 or code_hash(st.get("salt") or "", code) != vc.get("h"):
        left = CODE_TRIES - int(vc.get("tries") or 0) - 1
        st["vc"] = {**vc, "tries": int(vc.get("tries") or 0) + 1}
        return False, f"That code isn't right. Please check the email and try again ({left} {'try' if left == 1 else 'tries'} left)."
    return True, ""


def after_submit(k: Knowledge, st: dict, program: str) -> tuple[list[Message], dict]:
    """The application was saved ({ref}); now a quota seat (when the program has any), the documents, then the fee."""
    p = portal(k)
    app = {"prog": program, "fee": _fee_of(p, program)}
    head = (f"Thank you{_name(st)}! Your application has been received.\nReference number: {{ref}}\n"
            "We've emailed you a copy. Please keep the reference number.\n\n")
    quotas = (_rule(p, program) or {}).get("quotas") or []
    if quotas:
        opts = [Option(q.get("name") or q["key"], {"t": "quota", "v": q["key"]}) for q in quotas if q.get("key")]
        return [Message(head + "Are you applying for a reserved (quota) seat? You'll need to show proof to the admissions office.",
                        opts + [Option("No, open merit", {"t": "quota", "v": ""})])], {"app": app, "mode": "quota"}
    return after_quota(k, st, app, head)


def after_quota(k: Knowledge, st: dict, app: dict, head: str = "") -> tuple[list[Message], dict]:
    p = portal(k)
    need = [key for key, _, _ in p.docs]
    if need:
        m, upd = doc_ask(k, {**st, "need": need, "app": app}, 0, head + "Next, please upload your documents (a photo or PDF, up to 5 MB each).\n\n")
        return m, {**upd, "app": app, "need": need}
    m, upd = pay_start(k, {**st, "app": app}, head)
    return m, {**upd, "app": app}


def doc_ask(k: Knowledge, st: dict, i: int, lead: str = "") -> tuple[list[Message], dict]:
    p = portal(k)
    need = list(st.get("need") or [])
    if i >= len(need):
        return pay_start(k, st, lead)
    key = need[i]
    label, required = next(((lab, req) for kk, lab, req in p.docs if kk == key), (key, False))
    hint = " Please use a clear photo with a plain background." if key == "photo" else ""
    opts = [Option("Upload later" if required else "Skip", {"t": "doc_skip"}), _stop("Stop (upload later)")]
    msg = Message(f"{lead}{i + 1} of {len(need)}: {label}{'' if required else ' (optional)'}.{hint} Tap 📎 Upload to choose the file.",
                  opts, upload={"kind": key, "label": label, "accept": "image/jpeg,image/png,application/pdf"})
    return [msg], {"mode": "docs", "di": i}


def pay_start(k: Knowledge, st: dict, lead: str = "") -> tuple[list[Message], dict]:
    p = portal(k)
    app = st.get("app") or {}
    fee = int(app.get("fee") or 0)
    if fee <= 0 or not (p.accounts or p.challan):
        return finish(k, st, lead)
    ways = "\n".join(f"• {label}: {details}" for _, label, details in p.accounts)
    if p.challan:
        ways += ("\n" if ways else "") + "• Bank challan: download it below, print it and pay at any branch of the bank on it"
    text = (f"{lead}Last step: the application processing fee of {P.rs(fee)}.\n\nPay it in any of these ways:\n{ways}\n\n"
            f"Please write your reference number {app.get('ref') or '{ref}'} in the payment note if you can. How did you pay?")
    opts = [Option("Download fee challan (PDF)", {"t": "link"}, url="{challan}")] if p.challan else []
    opts += [Option(f"I paid by {label}", {"t": "pay_method", "v": code}) for code, label, _ in p.accounts]
    if p.challan:
        opts.append(Option("I paid the challan at the bank", {"t": "pay_method", "v": "CHALLAN"}))
    opts += [Option("I'll pay later", {"t": "pay_later"}), _stop()]
    return [Message(text, opts)], {"mode": "pay_method"}


def finish(k: Knowledge, st: dict, lead: str = "") -> tuple[list[Message], dict]:
    app = st.get("app") or {}
    ref = app.get("ref") or "{ref}"
    text = (f"{lead}You're all set{_name(st)}! 🎉\n\nReference: {ref}\nYou can download your application receipt below, and check your "
            "application at any time: choose “Check my application” in the menu and type your reference number.\n\n"
            "We'll email you at every step.")
    opts = [Option("Download my application receipt (PDF)", {"t": "link"}, url="{receipt}")]
    st_it = _by_kind(k, "status")
    if st_it:
        opts.append(_opt_item(st_it, "Check my application"))
    opts.append(MENU)
    return [Message(text, opts)], {"mode": None, "need": [], "di": 0}


# ------------------------------------------------------------------ one turn while in a portal mode, or a portal action
def handle(k: Knowledge, st: dict, action: dict | None, t: str) -> tuple[list[Message], dict, list[Effect]] | None:
    p = portal(k)
    if p is None:
        return None
    mode = st.get("mode")
    a = action or {}
    at = a.get("t")

    # ---- merit
    if at == "m_prog":
        return _merit_ask_matric(k, st, str(a.get("v")))
    if at == "m_again":
        return start(k, "merit", {**st, "marks": st.get("marks")})
    if mode == "m_matric" and not action:
        v = P.marks(t)
        if v is None:
            return [Message("Please send your marks like 950/1100 or 86%.", [MENU])], {}, []
        return _merit_ask_inter(k, st, {**(st.get("mt") or {}), "matric": v})
    if at == "m_inter_none":
        return _merit_ask_test(k, st, {**(st.get("mt") or {}), "inter": None})
    if mode == "m_inter" and not action:
        v = P.marks(t)
        if v is None:
            return [Message("Please send your marks like 870/1100 or 79%.", [Option("Result not out yet", {"t": "m_inter_none"}), MENU])], {}, []
        return _merit_ask_test(k, st, {**(st.get("mt") or {}), "inter": v})
    if at == "m_test_none":
        return _merit_result(k, st, {**(st.get("mt") or {}), "test": None})
    if mode == "m_test" and not action:
        v = P.marks(t)
        if v is None:
            return [Message("Please send your score like 65/100 or 65%.", [Option("Not taken yet", {"t": "m_test_none"}), MENU])], {}, []
        return _merit_result(k, st, {**(st.get("mt") or {}), "test": v})

    # ---- fee calculator
    if at == "c_prog":
        return _calc_next(k, st, {"prog": str(a.get("v"))})
    if at == "c_again":
        return start(k, "calculator", st)
    if at == "c_skip_marks":
        return _calc_next(k, st, {**(st.get("ct") or {}), "marks": None})
    if mode == "c_marks" and not action:
        v = P.marks(t)
        if v is None:
            return [Message("Please send your marks like 870/1100 or 79%, or tap Skip.", [Option("Skip", {"t": "c_skip_marks"}), MENU])], {}, []
        return _calc_next(k, {**st, "marks": {**(st.get("marks") or {}), "inter": v}}, {**(st.get("ct") or {}), "marks": v})
    if at == "c_hafiz":
        return _calc_next(k, st, {**(st.get("ct") or {}), "hafiz": bool(a.get("v"))})
    if at == "c_family":
        return _calc_next(k, st, {**(st.get("ct") or {}), "family": str(a.get("v") or "")})

    # ---- email code (application form)
    if at == "resend":
        return send_code(k, st, st.get("vemail") or "", st.get("vfor") or "apply", "New code on its way. ")
    if mode == "verify" and not action:
        ok, why = verify(k, st, t)
        if not ok:
            return [Message(why, [Option("Send the code again", {"t": "resend"}), Option("Change the email", {"t": "change_email"}), _stop()], input="code")], \
                {"vc": st.get("vc")}, []
        return None                                   # the engine carries on with the form (email confirmed)

    # ---- quota seat (right after applying)
    if at == "quota" and mode == "quota":
        app = st.get("app") or {}
        m, upd = after_quota(k, st, app, "Noted. " if a.get("v") else "Open merit it is. ")
        return m, upd, [Effect("quota", {"v": str(a.get("v") or "")})]

    # ---- entry test and interview: pick a slot (after the fee is confirmed)
    if at == "p_book":
        kind = a.get("v") or "test"
        pid = next((r.get("pid") for name, r in p.rules if name == (st.get("app") or {}).get("prog")), None)
        free = [x for x in p.exam_slots if x["kind"] == kind and x["left"] > 0 and (not x.get("programs") or str(pid) in [str(i) for i in x["programs"]])]
        what = "entry test" if kind == "test" else "interview"
        if not free:
            return [Message(f"There are no {what} slots free right now. We'll email you when new ones open, or contact the admissions office.", [MENU])], \
                {"mode": None}, []
        return [Message(f"Choose a time for your {what}:", [Option(x["label"] + (f" ({x['left']} left)" if x["left"] <= 5 else ""), {"t": "book", "v": x["id"]})
                                                            for x in free[:12]] + [MENU])], {"mode": "book"}, []
    if at == "book":
        return [], {"mode": None}, [Effect("book_slot", {"id": str(a.get("v") or "")})]

    # ---- a seat offered on a merit list
    if at == "offer":
        prog = (st.get("app") or {}).get("prog") or "the program"
        if a.get("v") == "accept":
            return [Message(f"Accept your seat in {prog}? This confirms your admission.", [Option("Yes, accept my seat", {"t": "offer_yes"}),
                                                                                           Option("Not yet", {"t": "menu"})])], {"mode": None}, []
        return [Message(f"Decline your seat in {prog}? The seat will go to the next applicant, and this can't be undone.",
                        [Option("Yes, decline the seat", {"t": "offer_no"}), Option("No, keep it", {"t": "menu"})])], {"mode": None}, []
    if at == "status_again" and (st.get("st_app") or (st.get("app") or {}).get("id")):
        return [], {"mode": None}, [Effect("status_show", {})]
    if at in ("offer_yes", "offer_no"):
        return [], {"mode": None}, [Effect("offer_answer", {"accept": at == "offer_yes"})]

    # ---- documents and payment
    if at == "doc_skip" and mode == "docs":
        i = int(st.get("di") or 0) + 1
        m, upd = doc_ask(k, st, i, "OK, you can upload it later from “Check my application”. ")
        return m, upd, []
    if at == "uploaded" and mode == "docs":
        i = int(st.get("di") or 0) + 1
        m, upd = doc_ask(k, st, i, _pick(("Got it, thank you! ", "Received. ", "Uploaded. ", "Perfect. "), st))
        return m, upd, []
    if mode == "docs" and not action:
        return [Message("Please tap 📎 Upload to send the file, or choose an option.", (doc_ask(k, st, int(st.get("di") or 0))[0][0]).options,
                        upload=doc_ask(k, st, int(st.get("di") or 0))[0][0].upload)], {}, []
    if at == "p_docs":
        m, upd = doc_ask(k, st, 0, "Let's upload what's still missing.\n\n")
        return m, upd, []
    if at == "p_pay":
        m, upd = pay_start(k, st)
        return m, upd, []
    if at == "pay_later":
        m, upd = finish(k, st, "No problem. You can pay later and send the transaction ID from “Check my application”.\n\n")
        return m, upd, []
    if at == "pay_method" and a.get("v") == "CHALLAN":
        return [Message("Thanks! Please type the number the bank stamped or wrote on your copy of the challan "
                        "(the transaction or deposit slip number).", [Option("Back", {"t": "p_pay"}), _stop()])], \
            {"mode": "pay_txn", "pay": {"method": "CHALLAN"}}, []
    if at == "pay_method":
        label = next((lab for code, lab, _ in p.accounts if code == a.get("v")), "the account")
        return [Message(f"Thanks! Please type the transaction ID (TID) from your {label} message or bank receipt.",
                        [Option("Back", {"t": "p_pay"}), _stop()])], {"mode": "pay_txn", "pay": {"method": a.get("v")}}, []
    if mode == "pay_txn" and not action:
        tid = re.sub(r"\s+", "", t).upper()
        if not re.fullmatch(r"[A-Z0-9-]{6,30}", tid):
            return [Message("A transaction ID is 6 to 30 letters or digits, like 1234567890 or FT23456ABC. Please check and type it again.",
                            [Option("Back", {"t": "p_pay"}), _stop()])], {}, []
        challan = (st.get("pay") or {}).get("method") == "CHALLAN"
        return [Message(f"Transaction ID {tid}. Now please upload " + ("a photo of your stamped copy of the challan." if challan else
                                                                         "a screenshot of the payment (or a photo of the bank receipt)."),
                        [Option("I don't have a photo" if challan else "I don't have a screenshot", {"t": "pay_noshot"}), _stop()],
                        upload={"kind": "payment", "label": "Stamped challan" if challan else "Payment screenshot",
                                "accept": "image/jpeg,image/png,application/pdf"})], \
            {"mode": "pay_shot", "pay": {**(st.get("pay") or {}), "txn": tid}}, []
    if mode == "pay_shot" and (at in ("uploaded", "pay_noshot")):
        pay = {**(st.get("pay") or {}), "amount": int((st.get("app") or {}).get("fee") or 0)}
        m, upd = finish(k, st, "Thank you! We've received your payment details. The accounts office will confirm it, and we'll email you.\n\n")
        return m, {**upd, "pay": {}}, [Effect("payment", pay)]
    if mode == "pay_shot" and not action:
        return [Message("Please tap 📎 Upload to send the screenshot.", [Option("I don't have a screenshot", {"t": "pay_noshot"}), _stop()],
                        upload={"kind": "payment", "label": "Payment screenshot", "accept": "image/jpeg,image/png,application/pdf"})], {}, []

    # ---- check my application
    if mode == "st_ref" and not action:
        ref = re.sub(r"\s+", "", t).upper()
        if not re.fullmatch(r"(ADM-)?\d{4}-\d{1,6}", ref):
            return [Message("A reference number looks like ADM-2027-0012. Please check and type it again.", [MENU])], {}, []
        return [], {"mode": "st_ref"}, [Effect("status_lookup", {"ref": ref if ref.startswith("ADM-") else "ADM-" + ref})]
    if mode == "st_code" and not action:
        ok, why = verify(k, st, t)
        if not ok:
            return [Message(why, [Option("Send the code again", {"t": "st_resend"}), MENU], input="code")], {"vc": st.get("vc")}, []
        return [], {"mode": None}, [Effect("status_show", {})]
    if at == "st_resend":
        return [], {"mode": "st_ref"}, [Effect("status_lookup", {"ref": st.get("st_ref") or ""})]

    # ---- campus visit
    if at == "v_day":
        times = [s for s in p.slots if s["day"] == a.get("v")]
        return [Message(f"{times[0]['label'].split(',')[0]}. Which time?" if times else "That day is full now. Please pick another.",
                        [Option(P.nice_time(s["time"]) + (f" ({s['left']} left)" if s["left"] <= 2 else ""), {"t": "v_time", "v": s["time"]}) for s in times]
                        + [Option("Another day", {"t": "v_again"}), MENU])], {"mode": "v_time", "vt": {"day": a.get("v")}}, []
    if at == "v_again":
        return start(k, "visit", st)
    if at == "v_time":
        vt = {**(st.get("vt") or {}), "time": a.get("v")}
        if st.get("name"):
            vt["name"] = st["name"]
            return [Message(f"Great. What's the best phone number to reach you, {st['name'].split(' ')[0]}?", [MENU], input="phone")], {"mode": "v_phone", "vt": vt}, []
        return [Message("Great. What's your name?", [MENU])], {"mode": "v_name", "vt": vt}, []
    if mode == "v_name" and not action:
        if len(t) < 2:
            return [Message("What name should we book it under?", [MENU])], {}, []
        return [Message(f"Thanks, {t.split(' ')[0]}! Your phone number?", [MENU], input="phone")], {"mode": "v_phone", "vt": {**(st.get("vt") or {}), "name": t[:150]},
                                                                                    "name": st.get("name") or t[:150]}, []
    if mode == "v_phone" and not action:
        ph = P.phone(t)
        if not ph:
            return [Message("Please send a phone number like 0300-1234567.", [MENU], input="phone")], {}, []
        return [Message("And your email address? We'll send the booking there.", [MENU], input="email")], {"mode": "v_email", "vt": {**(st.get("vt") or {}), "phone": ph}}, []
    if mode == "v_email" and not action:
        em = P.email(t)
        if not em:
            return [Message("That doesn't look like an email address, like name@gmail.com. Please try again.", [MENU], input="email")], {}, []
        vt = {**(st.get("vt") or {}), "email": em}
        slot = next((s for s in p.slots if s["day"] == vt.get("day") and s["time"] == vt.get("time")), None)
        if not slot:
            return [Message("Sorry, that slot was just taken. Please pick another time.", [Option("Choose again", {"t": "v_again"}), MENU])], {}, []
        return [Message(f"Please confirm your visit:\n\n{slot['label']}\n{vt['name']} · {vt['phone']}\n{em}",
                        [Option("Confirm the visit", {"t": "v_book"}), Option("Change", {"t": "v_again"}), MENU])], {"mode": "v_confirm", "vt": vt}, []
    if at == "v_book":
        vt = st.get("vt") or {}
        slot = next((s for s in p.slots if s["day"] == vt.get("day") and s["time"] == vt.get("time")), None)
        if not slot:
            return [Message("Sorry, that slot was just taken. Please pick another time.", [Option("Choose again", {"t": "v_again"}), MENU])], {}, []
        text = (f"Booked! We look forward to seeing you on {slot['label']}{_name(st)}.\n\nWe've emailed you the details. Please bring your "
                "result cards if you'd like advice on programs and merit.")
        opts = _after(k)
        return [Message(text, opts)], {"mode": None, "vt": {}}, [Effect("visit", {**vt, "label": slot["label"]})]

    # ---- live chat
    if mode == "live" and at == "live_end":
        return [Message("Chat ended. Thank you for talking to us! Anything else I can help with?", _after(k))], {"mode": None}, [Effect("live_end", {})]
    if mode == "live" and not action and t:
        return [], {}, [Effect("live_msg", {"text": t})]
    return None
