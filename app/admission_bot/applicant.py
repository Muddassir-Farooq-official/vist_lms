"""The admission portal's server side: what a chat may use (flows.Portal), what its effects do (codes, applications,
payments, visits, live chat), the status card, uploads, the receipt link, and every email to the applicant.

Emails to applicants are required by design: the email address is confirmed with a code before an application is sent,
and every step (received, payment received / confirmed / not confirmed, document not accepted, status change, visit
booked) is emailed. A code goes out at once; the rest go through the portal's email queue.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admission_bot import flows
from app.admission_bot import portal as P
from app.admission_bot.models import BotApplication, BotConversation, BotDocument, BotPayment, BotSettings, BotVisit

log = logging.getLogger(__name__)
STATUS_WORDS = {"NEW": "Received, under review", "CALLED": "The office has contacted you", "DOCUMENTS": "Documents needed",
                "INTERVIEW": "Interview / entry test", "ADMITTED": "Admitted 🎉", "NOT_ADMITTED": "Not admitted", "WITHDRAWN": "Withdrawn"}
PAY_WORDS = {"NONE": "No fee", "DUE": "Not paid yet", "SUBMITTED": "Payment received, being checked", "PAID": "Paid ✓",
             "REJECTED": "Payment not confirmed: please check and send it again"}
ACCOUNT_LABELS = {"JAZZCASH": "JazzCash", "EASYPAISA": "Easypaisa", "BANK": "Bank transfer", "CHALLAN": "Bank challan"}


def setup_of(s: BotSettings) -> dict:
    return P.setup(s.admission)


def is_on(s: BotSettings) -> bool:
    return bool(setup_of(s).get("on"))


def _challan_on(su: dict) -> bool:
    from app.admission_bot import receipt

    return bool(receipt.challan_bank(su))


def _accounts(su: dict) -> tuple[tuple[str, str, str], ...]:
    a = su.get("accounts") or {}
    out = []
    for code, key in (("JAZZCASH", "jazzcash"), ("EASYPAISA", "easypaisa")):
        acc = a.get(key) or {}
        if (acc.get("number") or "").strip():
            out.append((code, ACCOUNT_LABELS[code], f"{acc['number'].strip()}" + (f" ({acc['title'].strip()})" if (acc.get("title") or "").strip() else "")))
    b = a.get("bank") or {}
    if (b.get("account") or b.get("iban") or "").strip():
        parts = [b.get("bank", "").strip(), f"Account title: {b['title'].strip()}" if (b.get("title") or "").strip() else "",
                 f"Account no: {b['account'].strip()}" if (b.get("account") or "").strip() else "", f"IBAN: {b['iban'].strip()}" if (b.get("iban") or "").strip() else ""]
        out.append(("BANK", "Bank transfer", ", ".join(x for x in parts if x)))
    return tuple(out)


async def build(db: AsyncSession, s: BotSettings, progs: list, fee_programs: tuple) -> flows.Portal | None:
    """What a chat may use, or None while the portal is off."""
    from app.core.clock import institute_now

    su = setup_of(s)
    if not su.get("on"):
        return None
    from app.admission_bot.service import _program_label

    rules = []
    for p in progs:
        raw = (su.get("programs") or {}).get(str(p.id))
        if raw is not None:
            rules.append((_program_label(p), {**P.rule(su, str(p.id)), "fee": P.fee_for(su, str(p.id)), "pid": str(p.id)}))
    fee_items = tuple((pf.program, tuple(pf.amounts)) for pf in fee_programs if getattr(pf, "amounts", ()))
    now = institute_now()
    today = now.date()
    booked: dict = {}
    if (su.get("visits") or {}).get("on"):
        rows = (await db.execute(select(BotVisit.day, BotVisit.time, func.count()).where(BotVisit.day >= today, BotVisit.status != "CANCELLED")
                                 .group_by(BotVisit.day, BotVisit.time))).all()
        booked = {(d, t): n for d, t, n in rows}
    dl, left = P.deadline_text(su, today)
    exam = []
    if (su.get("tests") or {}).get("on"):
        used = {}
        for col in (BotApplication.test_slot, BotApplication.interview_slot):
            for sid, n in (await db.execute(select(col, func.count()).where(col != "").group_by(col))).all():
                used[sid] = used.get(sid, 0) + n
        for x in (su["tests"].get("slots") or []):
            try:
                if date.fromisoformat(x["day"]) < today:
                    continue
            except (KeyError, ValueError):
                continue
            exam.append({"id": x["id"], "kind": x.get("kind", "test"), "label": P.slot_label(x), "programs": x.get("programs") or [],
                         "left": max(0, int(x.get("capacity") or 0) - used.get(x["id"], 0))})
    return flows.Portal(rules=tuple(rules), default_fee=P.fee_for(su, None),
                        docs=tuple((d["key"], d["label"], bool(d.get("required"))) for d in su.get("documents") or [] if d.get("key")),
                        accounts=_accounts(su), challan=_challan_on(su), scholarships=su.get("scholarships") or {}, fee_items=fee_items, deadline=dl, days_left=left,
                        slots=tuple(P.visit_slots(su.get("visits") or {}, today, booked, now=now)),
                        live_on=bool((su.get("live") or {}).get("on")), live_open=P.live_open(su.get("live") or {}, now),
                        hours=P.hours_text(su.get("live") or {}), now=time.time(), exam_slots=tuple(exam))


# ------------------------------------------------------------------ receipt link (no sign-in: a key only the applicant gets)
def receipt_key(app_id: uuid.UUID) -> str:
    from app.core.config import settings

    return hmac.new((settings.jwt_secret or "x").encode(), f"admission-receipt:{app_id}".encode(), hashlib.sha256).hexdigest()[:32]


def receipt_url(app: BotApplication, *, absolute: bool = False) -> str:
    path = f"/api/v1/admission-bot/receipt/{app.ref}.pdf?k={receipt_key(app.id)}"
    if absolute:
        from app.core.config import settings

        return (settings.public_url or "").rstrip("/") + path
    return path


# ------------------------------------------------------------------ emails to the applicant
def _institute() -> str:
    from app.admission_bot.service import _institute as name

    return name()


async def email_now(db: AsyncSession, to: str, title: str, message: str, *, footer: str | None = None) -> str | None:
    """Send at once (a code). Returns an error to show, or None when it went."""
    from starlette.concurrency import run_in_threadpool

    from app.notifications.email_models import EmailOutbox
    from app.notifications.email_service import load_config, plain_error, render, send_one_now

    cfg = await load_config(db, fresh=True)
    if not cfg.ready:
        return "Emails can't be sent right now (the institute hasn't set up email yet). Please contact the admissions office."
    subject, text, body = render(title, message, None, footer=footer or f"Sent by the {_institute()} admissions chat.")
    try:
        await run_in_threadpool(send_one_now, cfg, to, subject, text, body)
    except Exception as exc:  # noqa: BLE001
        db.add(EmailOutbox(to_email=to, subject="Admission code (hidden)", body_text="(the code is not kept)", kind="OTP", status="FAILED",
                           attempts=1, last_error=plain_error(exc)))
        return "The email couldn't be sent. Please check the address, or try again in a few minutes."
    db.add(EmailOutbox(to_email=to, subject="Admission code (hidden)", body_text="(the code is not kept)", kind="OTP", status="SENT", attempts=1,
                       sent_at=datetime.now(timezone.utc)))
    return None


async def email_queue(db: AsyncSession, to: str, title: str, message: str, link: str | None = None) -> None:
    from app.notifications.email_models import EmailOutbox
    from app.notifications.email_service import render

    if not to:
        return
    subject, text, body = render(title, message, link, footer=f"You get this email because you applied to {_institute()} through its admissions chat.")
    db.add(EmailOutbox(to_email=to, subject=subject, body_text=text, body_html=body, kind="DIRECT"))
    await db.flush()


def _first(name: str) -> str:
    return (name or "").split(" ")[0] or "there"


async def _settings(db: AsyncSession) -> BotSettings:
    from app.admission_bot.service import get_settings

    return await get_settings(db)


async def mail_received(db: AsyncSession, app: BotApplication) -> None:
    fee = f"\n\nProcessing fee: {P.rs(app.fee_due)}." if app.fee_due else ""
    challan = (f"To pay at a bank, print your fee challan and pay at any branch: {challan_url(app, absolute=True)}\n\n"
               if app.fee_due and _challan_on(setup_of(await _settings(db))) else "")
    await email_queue(db, app.email, f"Application received: {app.ref}",
                      f"Dear {_first(app.name)},\n\nThank you for applying to {_institute()} for {app.program or 'admission'}.\n\n"
                      f"Reference number: {app.ref}{fee}\n\nDownload your application receipt: {receipt_url(app, absolute=True)}\n\n"
                      f"{challan}To upload documents, pay the fee or check your application, open the admissions chat and choose “Check my application”.")


async def mail_payment(db: AsyncSession, app: BotApplication, pay: BotPayment, state: str) -> None:
    words = {"SUBMITTED": ("Payment received", "We've received your payment details. The accounts office will check them and confirm."),
             "CONFIRMED": ("Payment confirmed", "Your processing fee payment has been confirmed. Thank you!"),
             "REJECTED": ("Payment not confirmed", "We couldn't confirm your payment" + (f": {pay.note}" if pay.note else "") +
                          ". Please check it and send the details again from “Check my application” in the admissions chat.")}
    title, body = words[state]
    await email_queue(db, app.email, f"{title}: {app.ref}",
                      f"Dear {_first(app.name)},\n\n{body}\n\nAmount: {P.rs(pay.amount)} · {ACCOUNT_LABELS.get(pay.method, pay.method)} · "
                      f"Transaction ID {pay.txn_id}\n\nReceipt: {receipt_url(app, absolute=True)}")


async def mail_document(db: AsyncSession, app: BotApplication, doc: BotDocument) -> None:
    await email_queue(db, app.email, f"Please upload your {doc.label} again: {app.ref}",
                      f"Dear {_first(app.name)},\n\nWe couldn't accept your {doc.label}" + (f": {doc.note}" if doc.note else "") +
                      ".\n\nPlease upload it again: open the admissions chat, choose “Check my application” and type your reference number.")


async def mail_status(db: AsyncSession, app: BotApplication) -> None:
    extra = {"ADMITTED": "Congratulations! The admissions office will contact you about the next steps.",
             "DOCUMENTS": "Please upload the documents still needed from “Check my application” in the admissions chat.",
             "INTERVIEW": "The admissions office will tell you the date and time of your interview / entry test."}.get(app.status, "")
    await email_queue(db, app.email, f"Application {app.ref}: {STATUS_WORDS.get(app.status, app.status)}",
                      f"Dear {_first(app.name)},\n\nYour application for {app.program or 'admission'} is now: {STATUS_WORDS.get(app.status, app.status)}."
                      + (f"\n\n{extra}" if extra else "") + f"\n\nReceipt: {receipt_url(app, absolute=True)}")


async def mail_visit(db: AsyncSession, v: BotVisit, label: str) -> None:
    await email_queue(db, v.email, "Campus visit booked",
                      f"Dear {_first(v.name)},\n\nYour visit to {_institute()} is booked for {label}.\n\nPlease bring your result cards if you'd "
                      "like advice on programs and merit. If you can't come, please call the admissions office.")


# ------------------------------------------------------------------ effects of one turn
CODES_PER_CHAT = 5            # an hour
CODES_PER_EMAIL = 6           # an hour, from every chat together: nobody can flood an applicant's inbox


async def _email_limit_hit(email: str) -> bool:
    try:
        from app.core.redis import get_redis

        r, key = get_redis(), "ratelimit:admission-code:" + hashlib.sha256(email.encode()).hexdigest()[:32]
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, 3600)
        return n > CODES_PER_EMAIL
    except Exception:  # noqa: BLE001 - Redis down: the per-chat limit still applies
        return False


async def send_code(db: AsyncSession, state: dict, email: str, purpose: str) -> str | None:
    """Make a code, keep only its hash (with a salt) in the chat's state, and email it."""
    now = time.time()
    sent = [t for t in (state.get("codes") or []) if now - float(t) < 3600]
    if len(sent) >= CODES_PER_CHAT or await _email_limit_hit(email):
        return "Too many codes have been sent. Please wait an hour and try again, or contact the admissions office."
    state["codes"] = sent + [now]
    code = f"{secrets.randbelow(10**6):06d}"
    state["salt"] = state.get("salt") or secrets.token_hex(8)
    state["vc"] = {"h": flows.code_hash(state["salt"], code), "exp": time.time() + flows.CODE_MINUTES * 60, "tries": 0}
    what = "confirm your email for your application" if purpose == "apply" else "open your application"
    return await email_now(db, email, f"Your code: {code}",
                           f"Type this code in the {_institute()} admissions chat to {what}:\n\n{code}\n\nIt works for {flows.CODE_MINUTES} minutes. "
                           "If you didn't ask for it, you can ignore this email.")


async def find(db: AsyncSession, ref: str) -> BotApplication | None:
    return (await db.execute(select(BotApplication).where(BotApplication.ref == ref))).scalar_one_or_none()


async def status_card(db: AsyncSession, app: BotApplication, su: dict) -> tuple[str, list[tuple[str, dict, str]], list[str]]:
    """(text, options as (label, action, url), the document keys still missing or not accepted)."""
    docs = (await db.execute(select(BotDocument).where(BotDocument.application_id == app.id).order_by(BotDocument.created_at))).scalars().all()
    latest: dict[str, BotDocument] = {}
    for d in docs:
        latest[d.kind] = d
    lines = [f"Application {app.ref}", f"{app.name} · {app.program or '—'}", "", f"Status: {STATUS_WORDS.get(app.status, app.status)}"]
    if app.fee_due:
        lines.append(f"Processing fee {P.rs(app.fee_due)}: {PAY_WORDS.get(app.payment_status, app.payment_status)}")
    need = []
    if su.get("documents"):
        lines.append("")
        lines.append("Documents:")
        for d in su["documents"]:
            got = latest.get(d["key"])
            if got is None:
                mark = "missing" if d.get("required") else "not sent (optional)"
                need.append(d["key"])
            elif got.status == "REJECTED":
                mark = "not accepted, please send again" + (f" ({got.note})" if got.note else "")
                need.append(d["key"])
            else:
                mark = "accepted ✓" if got.status == "ACCEPTED" else "received"
            lines.append(f"• {d['label']}: {mark}")
    opts: list[tuple[str, dict, str]] = []
    # entry test, interview, merit list
    from app.admission_bot import merit

    pid = await program_id(db, app.program)
    slots = {x["id"]: x for x in (su.get("tests") or {}).get("slots") or []}
    fee_ok = not app.fee_due or app.payment_status == "PAID"
    exam_lines = []
    if P.needs_test(su, pid):
        if app.test_slot in slots:
            res = "absent" if app.test_absent else (f"result {P.pct(app.test_score)}" if app.test_score is not None else "result not out yet")
            exam_lines.append(f"Entry test: {P.slot_label(slots[app.test_slot])} ({res})")
        elif fee_ok and app.status not in ("WITHDRAWN", "NOT_ADMITTED"):
            exam_lines.append("Entry test: choose your time below")
            opts.append(("Book my entry test", {"t": "p_book", "v": "test"}, ""))
        else:
            exam_lines.append("Entry test: you can book it once your fee is confirmed")
    if P.needs_interview(su, pid):
        test_done = not P.needs_test(su, pid) or (app.test_score is not None and not app.test_absent)
        if app.interview_slot in slots:
            res = {"PASS": "passed ✓", "FAIL": "not passed", "ABSENT": "absent"}.get(app.interview_result, "result not out yet")
            exam_lines.append(f"Interview: {P.slot_label(slots[app.interview_slot])} ({res})")
        elif fee_ok and test_done and app.status not in ("WITHDRAWN", "NOT_ADMITTED"):
            exam_lines.append("Interview: choose your time below")
            opts.append(("Book my interview", {"t": "p_book", "v": "interview"}, ""))
        else:
            exam_lines.append("Interview: after your entry test result")
    if exam_lines:
        lines[4:4] = exam_lines
    if app.roll_no:
        lines.insert(4, f"Roll number: {app.roll_no}")
        opts.append(("Download my roll number slip (PDF)", {"t": "link"}, slip_url(app)))
    got = await merit.current_offer(db, app)
    if got:
        o, ml = got
        on = "open merit" if not o.quota else f"{o.quota} quota"
        if o.status == "OFFERED":
            lines[4:4] = [f"🎉 You're on merit list {ml.number} ({on}, position {o.position}). Please accept your seat by "
                          f"{ml.accept_by.strftime('%d %B %Y')}.", ""]
            opts[0:0] = [("Accept my seat", {"t": "offer", "v": "accept"}, ""), ("Decline the seat", {"t": "offer", "v": "decline"}, "")]
        elif o.status == "ACCEPTED":
            lines.insert(4, f"Seat accepted on merit list {ml.number} ✓")
        elif o.status == "EXPIRED":
            lines.insert(4, f"Your seat offer on merit list {ml.number} ended on {ml.accept_by.strftime('%d %B %Y')}.")
    if need:
        opts.append(("Upload documents", {"t": "p_docs"}, ""))
    if app.fee_due and app.payment_status in ("DUE", "REJECTED"):
        opts.append(("Pay the processing fee", {"t": "p_pay"}, ""))
    opts.append(("Download my application receipt (PDF)", {"t": "link"}, receipt_url(app)))
    return "\n".join(lines), opts, need


async def tracker(db: AsyncSession, app: BotApplication, su: dict) -> list[dict]:
    """Where an application is up to, as steps for the chat's timeline: [{label, state, note}], state one of
    done / now / todo / fail. Steps the institute doesn't use (documents, fee, test, interview) are left out."""
    from app.admission_bot import merit

    closed = app.status in ("WITHDRAWN", "NOT_ADMITTED")
    sent = app.__dict__.get("created_at") or datetime.now(timezone.utc)       # not loaded yet just after it was saved
    steps = [{"label": "Application sent", "state": "done", "note": sent.strftime("%d %b %Y")}]
    if su.get("documents"):
        docs = (await db.execute(select(BotDocument).where(BotDocument.application_id == app.id).order_by(BotDocument.created_at))).scalars().all()
        latest = {d.kind: d for d in docs}
        req = [d for d in su["documents"] if d.get("required")]
        bad = [d for d in req if latest.get(d["key"]) is not None and latest[d["key"]].status == "REJECTED"]
        missing = [d for d in req if d["key"] not in latest]
        ok = all(latest.get(d["key"]) is not None and latest[d["key"]].status == "ACCEPTED" for d in req)
        steps.append({"label": "Documents", "state": "done" if ok else "fail" if bad else "now",
                      "note": "accepted" if ok else f"{len(bad)} to send again" if bad else f"{len(missing)} still to send" if missing else "being checked"})
    if app.fee_due:
        ps = app.payment_status
        steps.append({"label": "Processing fee", "state": "done" if ps == "PAID" else "fail" if ps == "REJECTED" else "now",
                      "note": {"PAID": "confirmed", "SUBMITTED": "being checked", "REJECTED": "not confirmed: send again"}.get(ps, "not paid yet")})
    pid = await program_id(db, app.program)
    if P.needs_test(su, pid):
        done = app.test_score is not None or app.test_absent
        steps.append({"label": "Entry test", "state": ("fail" if app.test_absent else "done") if done else "now" if app.test_slot else "todo",
                      "note": "absent" if app.test_absent else P.pct(app.test_score) if app.test_score is not None else "booked" if app.test_slot else ""})
    if P.needs_interview(su, pid):
        r = app.interview_result
        steps.append({"label": "Interview", "state": "done" if r == "PASS" else "fail" if r in ("FAIL", "ABSENT") else "now" if app.interview_slot else "todo",
                      "note": {"PASS": "passed", "FAIL": "not passed", "ABSENT": "absent"}.get(r or "", "booked" if app.interview_slot else "")})
    got = await merit.current_offer(db, app)
    o = got[0] if got else None
    seat = app.status == "ADMITTED" or (o is not None and o.status == "ACCEPTED")
    steps.append({"label": "Merit list", "state": "done" if seat else "now" if o is not None and o.status == "OFFERED" else "fail" if o is not None and o.status == "EXPIRED" else "todo",
                  "note": f"list {got[1].number}: accept your seat" if o is not None and o.status == "OFFERED" else f"list {got[1].number}" if seat and got else ""})
    steps.append({"label": "Admitted", "state": "done" if app.status == "ADMITTED" else "fail" if closed else "todo",
                  "note": "" if not closed else STATUS_WORDS.get(app.status, "").lower()})
    if closed:                                          # nothing is still going on: the open steps just stop
        for s_ in steps:
            if s_["state"] == "now":
                s_["state"] = "todo"
    else:                                               # only the first unfinished step is "now"
        first = next((s_ for s_ in steps if s_["state"] in ("now", "todo", "fail")), None)
        for s_ in steps:
            if s_["state"] == "now" and s_ is not first:
                s_["state"] = "todo"
        if first is not None and first["state"] == "todo":
            first["state"] = "now"
    return steps


async def program_id(db: AsyncSession, label: str) -> str | None:
    from app.admission_bot import service

    s = await service.get_settings(db)
    for p in await service.program_rows(db, s):
        if service._program_label(p) == label:
            return str(p.id)
    return None


def challan_url(app: BotApplication, *, absolute: bool = False) -> str:
    path = f"/api/v1/admission-bot/challan/{app.ref}.pdf?k={receipt_key(app.id)}"
    if absolute:
        from app.core.config import settings

        return (settings.public_url or "").rstrip("/") + path
    return path


def slip_url(app: BotApplication, *, absolute: bool = False) -> str:
    path = f"/api/v1/admission-bot/slip/{app.ref}.pdf?k={receipt_key(app.id)}"
    if absolute:
        from app.core.config import settings

        return (settings.public_url or "").rstrip("/") + path
    return path


async def book_slot(db: AsyncSession, app: BotApplication, su: dict, slot_id: str) -> str:
    """Give the applicant this test or interview slot (if still free and theirs to take) and a roll number. Returns what to say."""
    slots = {x["id"]: x for x in (su.get("tests") or {}).get("slots") or []}
    x = slots.get(slot_id)
    if x is None:
        return "That time isn't available any more. Please choose another."
    pid = await program_id(db, app.program)
    if x.get("programs") and str(pid) not in [str(p) for p in x["programs"]]:
        return "That time isn't for your program. Please choose another."
    if app.fee_due and app.payment_status != "PAID":
        return "You can book once your processing fee is confirmed."
    kind = x.get("kind", "test")
    col = BotApplication.test_slot if kind == "test" else BotApplication.interview_slot
    taken = (await db.execute(select(func.count()).select_from(BotApplication).where(col == slot_id))).scalar() or 0
    if taken >= int(x.get("capacity") or 0):
        return "Sorry, that time just filled up. Please choose another."
    if kind == "test":
        if app.test_slot:
            return "Your entry test is already booked."
        app.test_slot = slot_id
    else:
        if app.interview_slot:
            return "Your interview is already booked."
        app.interview_slot = slot_id
    if not app.roll_no:
        app.roll_no = await next_roll(db, su)
    await db.flush()
    what = "entry test" if kind == "test" else "interview"
    await email_queue(db, app.email, f"Your {what}: {P.slot_label(x)}",
                      f"Dear {_first(app.name)},\n\nYour {what} for {app.program} is booked:\n\n{P.slot_label(x)}\nRoll number: {app.roll_no}\n\n"
                      f"Download your roll number slip: {slip_url(app, absolute=True)}\n\nPlease bring the slip and your original CNIC / B-form, "
                      "and arrive 30 minutes early.")
    return (f"Booked ✓ Your {what}: {P.slot_label(x)}.\nRoll number: {app.roll_no}\n\nPlease bring your roll number slip and your original "
            "CNIC / B-form, and arrive 30 minutes early. We've emailed you the slip too.")


async def next_roll(db: AsyncSession, su: dict) -> str:
    from app.core.clock import institute_now

    prefix = ((su.get("tests") or {}).get("roll_prefix") or f"T{institute_now().strftime('%y')}-").upper()[:10]
    n = (await db.execute(select(func.count()).select_from(BotApplication).where(BotApplication.roll_no.like(prefix + "%")))).scalar() or 0
    while True:
        n += 1
        roll = f"{prefix}{n:04d}"
        if not (await db.execute(select(BotApplication.id).where(BotApplication.roll_no == roll))).first():
            return roll


async def mail_result(db: AsyncSession, app: BotApplication, kind: str) -> None:
    if kind == "test":
        res = "You were marked absent." if app.test_absent else f"Your score: {P.pct(app.test_score)}."
        title = "Entry test result"
    else:
        res = {"PASS": "You passed the interview. ✓", "FAIL": "Unfortunately you did not pass the interview.",
               "ABSENT": "You were marked absent from the interview."}.get(app.interview_result, "")
        title = "Interview result"
    nxt = ""
    if kind == "test" and not app.test_absent:
        nxt = "\n\nIf your program has an interview, book it now: open the admissions chat, choose “Check my application” and type your reference number."
    await email_queue(db, app.email, f"{title}: {app.ref}", f"Dear {_first(app.name)},\n\n{title} for {app.program}: {res}{nxt}")


async def save_upload(db: AsyncSession, conv: BotConversation, kind: str, content: bytes, filename: str, content_type: str) -> dict:
    """A file sent in the chat: a document of the application this chat is working on, or the payment screenshot.
    Returns what to keep in the chat's state for the payment."""
    from app.core.storage import save_uploaded_file

    st = conv.state or {}
    app_id = (st.get("app") or {}).get("id")
    if not app_id:
        raise ValueError("There's no application in this chat yet.")
    key, safe = save_uploaded_file(category="admission-applications", entity_id=uuid.UUID(app_id), content=content, original_filename=filename,
                                   content_type=content_type, allowed_content_types=P.UPLOAD_TYPES, max_bytes=P.UPLOAD_MAX)
    if kind == "payment":
        return {"key": key, "name": safe, "type": content_type}
    su = P.setup((await db.execute(select(BotSettings.admission).order_by(BotSettings.created_at).limit(1))).scalar_one_or_none())
    label = next((d["label"] for d in su.get("documents") or [] if d.get("key") == kind), kind)
    db.add(BotDocument(application_id=uuid.UUID(app_id), kind=kind[:30], label=label[:80], storage_key=key, filename=safe, content_type=content_type,
                       size=len(content), status="PENDING", note=""))
    app = await db.get(BotApplication, uuid.UUID(app_id))
    if app and app.status == "DOCUMENTS":
        pass                                                     # the office moves it on when it has checked them
    await db.flush()
    return {}


async def save_payment(db: AsyncSession, conv: BotConversation, data: dict, shot: dict) -> BotPayment | None:
    app_id = ((conv.state or {}).get("app") or {}).get("id")
    if not app_id:
        return None
    app = await db.get(BotApplication, uuid.UUID(app_id))
    if app is None:
        return None
    pay = BotPayment(application_id=app.id, amount=int(data.get("amount") or app.fee_due or 0), method=str(data.get("method") or "BANK")[:20],
                     txn_id=str(data.get("txn") or "")[:60], screenshot_key=shot.get("key", ""), screenshot_name=shot.get("name", ""),
                     screenshot_type=shot.get("type", ""), status="SUBMITTED", note="")
    db.add(pay)
    app.payment_status = "SUBMITTED"
    await db.flush()
    await mail_payment(db, app, pay, "SUBMITTED")
    return pay


async def save_visit(db: AsyncSession, conv: BotConversation, data: dict) -> BotVisit:
    v = BotVisit(name=str(data.get("name", ""))[:150], phone=str(data.get("phone", ""))[:30], email=str(data.get("email", ""))[:254],
                 program="", day=date.fromisoformat(str(data["day"])), time=str(data["time"])[:5], status="BOOKED", source=conv.source or "",
                 notes="", conversation_id=conv.id)
    db.add(v)
    await db.flush()
    await mail_visit(db, v, str(data.get("label") or ""))
    return v


def first_doc_photo(docs: list[BotDocument]) -> BotDocument | None:
    return next((d for d in reversed(docs) if d.kind == "photo" and d.content_type in ("image/jpeg", "image/png") and d.status != "REJECTED"), None)


def ago(dt: datetime | None) -> str:
    if not dt:
        return ""
    s = (datetime.now(timezone.utc) - dt).total_seconds()
    return "just now" if s < 90 else f"{int(s // 60)} min ago" if s < 3600 else f"{int(s // 3600)} h ago" if s < 86400 else dt.date().isoformat()

