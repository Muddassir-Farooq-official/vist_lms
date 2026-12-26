"""Payment notices on institutes' portals: a bar at the top that nobody can close, and (ticked) a box once after each
sign-in. A different message for each group: management (administrators, principal, HODs), every other staff portal,
students, parents. Placed on one or many institutes at once, from ready-made wordings you can change.

The institute keeps the bars (app/licence/console_ops.py /internal/console/notices); the console keeps a record of each one
so it can take it down: by hand, on its last day, or by itself when the linked invoice is paid in full (retried every
5 minutes if the institute does not answer).
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from console import billing, service
from console.db import DB, now

GROUPS = {"management": "Management (administrators, principal, HODs)", "staff": "Every other staff portal (teachers, accounts, exams…)",
          "students": "Students", "parents": "Parents"}

TEMPLATES = [
    {"key": "due", "name": "Payment due soon", "tone": "orange", "messages": {
        "management": "Your subscription invoice {invoice} of {amount} is due on {due_date}. Please pay on time so the portal keeps working. {contact}",
        "staff": "", "students": "", "parents": ""}},
    {"key": "overdue", "name": "Payment overdue", "tone": "red", "messages": {
        "management": "Invoice {invoice} of {amount} was due on {due_date} and is still unpaid. Please pay now to avoid any break in service. {contact}",
        "staff": "The institute's portal subscription payment is overdue. The administration has been informed.",
        "students": "", "parents": ""}},
    {"key": "stop", "name": "Service will stop", "tone": "red", "messages": {
        "management": "The portal will become read-only on {stop_date} because invoice {invoice} ({amount}) is unpaid. Pay before then to keep everything working. {contact}",
        "staff": "The portal may become read-only on {stop_date} because of a pending payment by the institute. Please save your work and contact the administration.",
        "students": "The portal may be read-only from {stop_date} for a short time. Your records are safe. Please contact the administration if you need anything.",
        "parents": "The portal may be read-only from {stop_date} for a short time. Your child's records are safe."}},
    {"key": "readonly", "name": "Portal is read-only (payment)", "tone": "red", "messages": {
        "management": "The portal is read-only because invoice {invoice} ({amount}) is unpaid. Everything comes back within minutes of payment. {contact}",
        "staff": "The portal is read-only for now because of a pending payment by the institute. You can still see and download everything.",
        "students": "The portal is read-only for now. You can still see your attendance, results and fees.",
        "parents": "The portal is read-only for now. You can still see your child's attendance, results and fees."}},
]


class NoticeError(Exception):
    pass


def _money(db: DB, v) -> str:
    cur = billing.company(db).get("currency") or "Rs"
    return f"{cur} {Decimal(str(v or 0)):,.0f}"


def _d(v) -> str:
    if not v:
        return ""
    try:
        return date.fromisoformat(str(v)[:10]).strftime("%d %b %Y")
    except ValueError:
        return str(v)


def open_invoice(db: DB, inst_id: int) -> dict | None:
    """The institute's oldest unpaid invoice (the one a notice is about when you do not choose)."""
    invs = [i for i in billing.invoices_for(db, inst_id) if i["status"] in ("ISSUED", "PART_PAID")]
    return sorted(invs, key=lambda i: (i["due_on"], i["id"]))[0] if invs else None


def fill(db: DB, inst: dict, text: str, inv: dict | None, stop_on: str | None) -> str:
    stop = stop_on
    if not stop and inst.get("expires_on"):
        from datetime import timedelta

        stop = (date.fromisoformat(inst["expires_on"]) + timedelta(days=service.days_or(inst.get("grace_days"), 14) + 1)).isoformat()
    vals = {"institute": inst["name"], "invoice": inv["number"] if inv else "", "amount": _money(db, inv["left"]) if inv else "",
            "due_date": _d(inv["due_on"]) if inv else "", "stop_date": _d(stop), "contact": inst.get("licence_contact") or ""}
    out = text
    for k, v in vals.items():
        out = out.replace("{" + k + "}", v)
    return " ".join(out.split())


def preview(db: DB, inst_ids: list[int], messages: dict, invoice_id: int | None, stop_on: str | None) -> list[dict]:
    out = []
    for iid in inst_ids:
        inst = db.one("SELECT * FROM institutes WHERE id = ?", iid)
        if not inst:
            continue
        inv = billing.invoice(db, invoice_id) if invoice_id and len(inst_ids) == 1 else open_invoice(db, iid)
        if inv and inv["institute_id"] != iid:
            inv = None
        filled = {g: fill(db, inst, m, inv, stop_on) for g, m in messages.items() if g in GROUPS and (m or "").strip()}
        missing = sorted({k for g, m in messages.items() for k in ("invoice", "amount", "due_date") if "{" + k + "}" in (m or "")} if not inv else set())
        out.append({"institute_id": iid, "name": inst["name"], "invoice": {"id": inv["id"], "number": inv["number"], "left": inv["left"],
                                                                             "due_on": inv["due_on"]} if inv else None,
                    "messages": filled, "problem": "No unpaid invoice to fill in the amount and date." if missing else None})
    return out


async def place(db: DB, body: dict) -> dict:
    ids = [int(i) for i in body.get("institute_ids") or []][:200]
    if not ids:
        raise NoticeError("Choose at least one institute.")
    msgs = {g: (m or "").strip() for g, m in (body.get("messages") or {}).items() if g in GROUPS and (m or "").strip()}
    if not msgs:
        raise NoticeError("Write a message for at least one group.")
    plans = preview(db, ids, msgs, body.get("invoice_id"), body.get("stop_on"))
    bad = [p for p in plans if p["problem"]]
    if bad:
        raise NoticeError(f"{bad[0]['name']}: {bad[0]['problem']} Remove {{invoice}}, {{amount}} and {{due_date}} from the message, or make an invoice first.")
    for p in plans:
        for g, m in p["messages"].items():
            if not 5 <= len(m) <= 300:
                raise NoticeError(f"{p['name']}: the message for {GROUPS[g].split(' (')[0].lower()} is {len(m)} letters once filled in; keep it to 300.")
    done, failed = [], []
    for p in plans:
        inst = db.one("SELECT * FROM institutes WHERE id = ?", p["institute_id"])
        inv = p["invoice"]
        req = {"messages": p["messages"], "tone": body.get("tone") or "red", "popup": bool(body.get("popup", True)),
               "starts_on": body.get("starts_on") or None, "ends_on": body.get("ends_on") or None,
               "invoice_id": inv["id"] if inv and body.get("invoice_button", True) else None, "notify": bool(body.get("notify", True))}
        try:
            r = await service.call(inst, "POST", "/internal/console/notices", req)
        except service.InstituteError as e:
            failed.append({"name": inst["name"], "error": str(e)})
            continue
        auto = bool(body.get("remove_when_paid", True)) and inv is not None
        db.run("""INSERT INTO notices (institute_id, remote_id, invoice_id, remove_when_paid, messages, tone, popup, starts_on, ends_on, created_at)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", inst["id"], r["id"], inv["id"] if inv else None, 1 if auto else 0,
               json.dumps(p["messages"]), req["tone"], 1 if req["popup"] else 0, req["starts_on"], req["ends_on"], now())
        db.log("notice.placed", f"payment notice for {', '.join(sorted(p['messages']))}" + (f" (invoice {inv['number']}, taken down when paid)" if auto else ""),
               inst["id"])
        done.append(inst["name"])
    return {"placed": done, "failed": failed}


def status(n: dict, today: date | None = None) -> str:
    today = today or date.today()
    if n.get("removed_at"):
        return "REMOVED"
    if n.get("ends_on") and n["ends_on"] < today.isoformat():
        return "ENDED"
    if n.get("starts_on") and n["starts_on"] > today.isoformat():
        return "WAITING"
    return "SHOWING"


def listing(db: DB, inst_id: int | None = None) -> list[dict]:
    rows = db.all("""SELECT n.*, i.name AS institute, v.number AS invoice_number, v.status AS invoice_status FROM notices n
                     JOIN institutes i ON i.id = n.institute_id LEFT JOIN invoices v ON v.id = n.invoice_id
                     WHERE (? IS NULL OR n.institute_id = ?) ORDER BY n.removed_at IS NOT NULL, n.id DESC LIMIT 200""", inst_id, inst_id)
    for r in rows:
        r["messages"] = json.loads(r["messages"] or "{}")
        r["status"] = status(r)
    return rows


async def take_down(db: DB, notice_id: int, why: str = "by you") -> dict:
    n = db.one("SELECT * FROM notices WHERE id = ?", notice_id)
    if not n:
        raise NoticeError("No such notice.")
    if n["removed_at"]:
        return n
    inst = db.one("SELECT * FROM institutes WHERE id = ?", n["institute_id"])
    try:
        await service.call(inst, "DELETE", f"/internal/console/notices/{n['remote_id']}")
    except service.InstituteError as e:
        db.run("UPDATE notices SET remove_error = ? WHERE id = ?", str(e)[:300], notice_id)
        raise
    db.run("UPDATE notices SET removed_at = ?, removed_why = ?, remove_error = NULL WHERE id = ?", now(), why, notice_id)
    db.log("notice.removed", f"payment notice taken down {why}", inst["id"])
    return db.one("SELECT * FROM notices WHERE id = ?", notice_id)


async def after_payment(db: DB, inv_id: int) -> int:
    """An invoice was paid in full: take down the notices linked to it. Returns how many were taken down."""
    n = 0
    for row in db.all("SELECT id FROM notices WHERE invoice_id = ? AND remove_when_paid = 1 AND removed_at IS NULL", inv_id):
        try:
            await take_down(db, row["id"], "by itself: the invoice was paid")
            n += 1
        except service.InstituteError:
            pass                                       # the round tries again
    return n


async def retry_paid(db: DB) -> None:
    """The 5-minute round: notices whose invoice is paid but the institute did not answer when it was."""
    for row in db.all("""SELECT n.invoice_id FROM notices n JOIN invoices v ON v.id = n.invoice_id
                         WHERE n.remove_when_paid = 1 AND n.removed_at IS NULL AND v.status = 'PAID' GROUP BY n.invoice_id"""):
        await after_payment(db, row["invoice_id"])
