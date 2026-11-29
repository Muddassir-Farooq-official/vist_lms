"""Billing: what each institute pays you, its invoices and the payments you record.

  * Each institute has a billing profile: the agreed amount per period (custom for each institute), how often it pays
    (every 1, 3, 6 or 12 months), when its next period starts, and a billing contact (email / WhatsApp).
  * Invoices are made by themselves `invoice_days_before` (15) days before a period starts, due when it starts (at least 7
    days after the invoice). You can also make one by hand (a setup fee, training, anything), with or without a period.
  * You record payments by hand (bank transfer, JazzCash, Easypaisa, cash, cheque). When an invoice with a period is paid in
    full, the institute's licence end date moves to the end of that period by itself and is sent to the institute; if the
    institute cannot be reached it is sent again every round until it arrives.
  * Reminders: the institute's administrators see the open invoices in the portal (banner, notification, the invoice to
    print or save as PDF); the billing contact gets the invoice by email and/or WhatsApp when it is made, 3 days before it
    is due, on the day after it is due and every 7 days after that (at most 4 times); you get "Who owes me" and an alert
    when an invoice becomes overdue.

Money is kept as text (Decimal), never as floats.
"""
from __future__ import annotations

import hashlib
import json
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from app.licence.invoice import money, status_of
from console.db import DB, now

CYCLES = {1: "Monthly", 3: "Every 3 months", 6: "Every 6 months", 12: "Yearly"}
METHODS = ("BANK", "JAZZCASH", "EASYPAISA", "CASH", "CHEQUE", "OTHER")
METHOD_TEXT = {"BANK": "Bank transfer", "JAZZCASH": "JazzCash", "EASYPAISA": "Easypaisa", "CASH": "Cash", "CHEQUE": "Cheque", "OTHER": "Other"}
COMPANY_DEFAULTS = {"name": "", "address": "", "phone": "", "email": "", "bank_details": "", "footer": "", "currency": "Rs", "prefix": "INV"}
MIN_DAYS_TO_PAY = 7
OVERDUE_REMINDERS = 4


class BillingError(Exception):
    pass


def dec(v) -> Decimal:
    try:
        d = Decimal(str(v if v not in (None, "") else 0))
    except InvalidOperation as e:
        raise BillingError(f"'{v}' is not an amount") from e
    if not d.is_finite():
        raise BillingError(f"'{v}' is not an amount")
    return d.quantize(Decimal("0.01"))


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, monthrange(y, m)[1]))


def period_end(start: date, months: int) -> date:
    return add_months(start, months) - timedelta(days=1)


def _iso(d) -> str | None:
    return d.isoformat() if isinstance(d, date) else (str(d)[:10] if d else None)


def _date(v) -> date | None:
    return date.fromisoformat(str(v)[:10]) if v else None


# ------------------------------------------------------------------ your company (on every invoice)
def company(db: DB) -> dict:
    return {**COMPANY_DEFAULTS, **(db.get("company", {}) or {})}


def save_company(db: DB, new: dict) -> dict:
    cur = company(db)
    for k in COMPANY_DEFAULTS:
        if k in new and new[k] is not None:
            cur[k] = str(new[k]).strip()[:1500]
    cur["prefix"] = "".join(ch for ch in cur["prefix"].upper() if ch.isalnum())[:8] or "INV"
    cur["currency"] = cur["currency"][:8] or "Rs"
    db.put("company", cur)
    return cur


# ------------------------------------------------------------------ an institute's billing profile
PROFILE_DEFAULTS = {"amount": "0", "cycle_months": 1, "next_period_start": None, "invoice_days_before": 15, "auto_invoice": 1,
                    "description": None, "contact_name": None, "contact_email": None, "contact_phone": None,
                    "remind_email": 1, "remind_whatsapp": 1, "note": None}


def profile(db: DB, inst_id: int) -> dict:
    p = db.one("SELECT * FROM billing_profiles WHERE institute_id = ?", inst_id)
    out = {**PROFILE_DEFAULTS, **(p or {})}
    out["set"] = p is not None
    out["cycle_text"] = CYCLES.get(int(out["cycle_months"] or 1), f"Every {out['cycle_months']} months")
    return out


def save_profile(db: DB, inst_id: int, body: dict, today: date | None = None) -> dict:
    today = today or date.today()
    amount = dec(body.get("amount"))
    if amount < 0:
        raise BillingError("The amount cannot be negative.")
    cycle = int(body.get("cycle_months") or 1)
    if cycle not in CYCLES:
        raise BillingError("Choose monthly, every 3 or 6 months, or yearly.")
    start = _date(body.get("next_period_start"))
    auto = 1 if body.get("auto_invoice") else 0
    if auto and amount > 0 and start is None:
        raise BillingError("Give the day the next paid period starts, or switch off making invoices by themselves.")
    if start is not None and auto and start < add_months(today, -cycle):
        raise BillingError("The next period starts more than one period ago. Give the next start that is still to be invoiced; "
                           "make invoices for earlier periods by hand.")
    days_before = max(0, min(60, int(body.get("invoice_days_before") if body.get("invoice_days_before") is not None else 15)))
    vals = (str(amount), cycle, _iso(start), days_before, auto, (body.get("description") or "").strip()[:200] or None,
            (body.get("contact_name") or "").strip()[:120] or None, (body.get("contact_email") or "").strip()[:160] or None,
            (body.get("contact_phone") or "").strip()[:40] or None, 1 if body.get("remind_email", True) else 0,
            1 if body.get("remind_whatsapp", True) else 0, (body.get("note") or "").strip()[:500] or None, now())
    db.run("""INSERT INTO billing_profiles (institute_id, amount, cycle_months, next_period_start, invoice_days_before, auto_invoice,
              description, contact_name, contact_email, contact_phone, remind_email, remind_whatsapp, note, updated_at)
              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(institute_id) DO UPDATE SET amount = excluded.amount,
              cycle_months = excluded.cycle_months, next_period_start = excluded.next_period_start,
              invoice_days_before = excluded.invoice_days_before, auto_invoice = excluded.auto_invoice, description = excluded.description,
              contact_name = excluded.contact_name, contact_email = excluded.contact_email, contact_phone = excluded.contact_phone,
              remind_email = excluded.remind_email, remind_whatsapp = excluded.remind_whatsapp, note = excluded.note,
              updated_at = excluded.updated_at""", inst_id, *vals)
    db.log("billing.profile", f"{money(amount, company(db)['currency'])} {CYCLES[cycle].lower()}, next period {_iso(start) or '-'}, "
                              f"auto invoices {'on' if auto else 'off'}", inst_id)
    return profile(db, inst_id)


# ------------------------------------------------------------------ invoices
def _next_number(db: DB, issued: date) -> str:
    c = company(db)
    head = f"{c['prefix']}-{issued.year}-"
    # one sequence with the invoices made under Documents (console/documents.py), so the two never clash
    nums = [r["number"] for r in db.all("SELECT number FROM invoices WHERE number LIKE ?", head + "%")]
    nums += [r["number"] for r in db.all("SELECT number FROM documents WHERE kind = 'INVOICE' AND number LIKE ?", head + "%")]
    n = max((int(x.rsplit("-", 1)[1]) for x in nums if x.rsplit("-", 1)[1].isdigit()), default=0) + 1
    return f"{head}{n:04d}"


def create_invoice(db: DB, inst: dict, *, lines: list[dict], due_on: date, issued_on: date | None = None,
                   period_start: date | None = None, period_end_: date | None = None, note: str | None = None, auto: bool = False) -> int:
    issued_on = issued_on or date.today()
    clean = []
    for l in lines:
        desc = (str(l.get("description") or "")).strip()[:200]
        amt = dec(l.get("amount"))
        if not desc and amt == 0:
            continue
        if not desc:
            raise BillingError("Every line needs a description.")
        clean.append({"description": desc, "amount": str(amt)})
    if not clean:
        raise BillingError("Add at least one line.")
    total = sum((Decimal(l["amount"]) for l in clean), Decimal(0))
    if total <= 0:
        raise BillingError("The total must be more than zero.")
    if due_on < issued_on:
        raise BillingError("The due date cannot be before the invoice date.")
    if (period_start is None) != (period_end_ is None) or (period_start and period_end_ < period_start):
        raise BillingError("Give both the start and the end of the period it pays for, or neither.")
    t = now()
    number = _next_number(db, issued_on)
    inv_id = db.run("""INSERT INTO invoices (institute_id, number, issued_on, due_on, period_start, period_end, lines, total, paid, status, note,
                       auto, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '0', 'ISSUED', ?, ?, ?, ?)""",
                    inst["id"], number, _iso(issued_on), _iso(due_on), _iso(period_start), _iso(period_end_), json.dumps(clean), str(total),
                    (note or "").strip()[:500] or None, 1 if auto else 0, t, t)
    db.log("invoice.made", f"{number}: {money(total, company(db)['currency'])}, due {_iso(due_on)}" + (" (by itself)" if auto else ""), inst["id"])
    return inv_id


def invoice(db: DB, inv_id: int, today: date | None = None) -> dict | None:
    inv = db.one("SELECT * FROM invoices WHERE id = ?", inv_id)
    if not inv:
        return None
    return _full(db, inv, today)


def _full(db: DB, inv: dict, today: date | None = None) -> dict:
    inv = dict(inv)
    inv["lines"] = json.loads(inv["lines"])
    inv["reminders"] = json.loads(inv.get("reminders") or "[]")
    inv["payments"] = db.all("SELECT * FROM payments WHERE invoice_id = ? ORDER BY received_on, id", inv["id"])
    for p in inv["payments"]:
        p["method_text"] = METHOD_TEXT.get(p["method"], p["method"])
    inv["state"] = status_of(inv, today)
    inv["left"] = str(max(Decimal(0), Decimal(inv["total"]) - Decimal(inv["paid"]))) if inv["status"] != "CANCELLED" else "0"
    return inv


def invoices_for(db: DB, inst_id: int, today: date | None = None) -> list[dict]:
    return [_full(db, i, today) for i in db.all("SELECT * FROM invoices WHERE institute_id = ? ORDER BY issued_on DESC, id DESC", inst_id)]


def record_payment(db: DB, inv_id: int, *, received_on: date, amount, method: str, reference: str | None = None,
                   note: str | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    inv = invoice(db, inv_id, today)
    if inv is None:
        raise BillingError("No such invoice.")
    if inv["status"] in ("PAID", "CANCELLED"):
        raise BillingError(f"{inv['number']} is already {inv['status'].lower()}.")
    amt = dec(amount)
    if amt <= 0:
        raise BillingError("The amount must be more than zero.")
    left = Decimal(inv["left"])
    if amt > left:
        raise BillingError(f"That is more than is still to pay ({money(left, company(db)['currency'])}).")
    if method not in METHODS:
        raise BillingError("Choose how it was paid.")
    if received_on > today:
        raise BillingError("The day it was received cannot be in the future.")
    db.run("INSERT INTO payments (invoice_id, institute_id, received_on, amount, method, reference, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
           inv_id, inv["institute_id"], _iso(received_on), str(amt), method, (reference or "").strip()[:120] or None,
           (note or "").strip()[:300] or None, now())
    paid = Decimal(inv["paid"]) + amt
    status = "PAID" if paid >= Decimal(inv["total"]) else "PART_PAID"
    db.run("UPDATE invoices SET paid = ?, status = ?, updated_at = ? WHERE id = ?", str(paid), status, now(), inv_id)
    db.log("payment.recorded", f"{inv['number']}: {money(amt, company(db)['currency'])} by {METHOD_TEXT[method]}"
                               f"{' (' + reference + ')' if reference else ''}" + (" - paid in full" if status == "PAID" else ""), inv["institute_id"])
    return invoice(db, inv_id, today)


def undo_payment(db: DB, payment_id: int) -> dict:
    p = db.one("SELECT * FROM payments WHERE id = ?", payment_id)
    if not p:
        raise BillingError("No such payment.")
    inv = db.one("SELECT * FROM invoices WHERE id = ?", p["invoice_id"])
    db.run("DELETE FROM payments WHERE id = ?", payment_id)
    paid = max(Decimal(0), Decimal(inv["paid"]) - Decimal(p["amount"]))
    status = "PAID" if paid >= Decimal(inv["total"]) else ("PART_PAID" if paid > 0 else "ISSUED")
    db.run("UPDATE invoices SET paid = ?, status = ?, updated_at = ? WHERE id = ?", str(paid), status, now(), inv["id"])
    db.log("payment.undone", f"{inv['number']}: {money(p['amount'], company(db)['currency'])} of {p['received_on']} removed"
                             + (" (the licence end date was not moved back: change it under Licence if needed)" if inv["extended"] else ""),
           inv["institute_id"])
    return invoice(db, inv["id"])


def cancel_invoice(db: DB, inv_id: int, reason: str) -> dict:
    inv = db.one("SELECT * FROM invoices WHERE id = ?", inv_id)
    if not inv:
        raise BillingError("No such invoice.")
    if inv["status"] == "CANCELLED":
        raise BillingError("It is already cancelled.")
    if Decimal(inv["paid"]) > 0:
        raise BillingError("Payments are recorded on it. Undo them first.")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise BillingError("Say why it is cancelled.")
    db.run("UPDATE invoices SET status = 'CANCELLED', cancelled_reason = ?, updated_at = ? WHERE id = ?", reason[:300], now(), inv_id)
    db.log("invoice.cancelled", f"{inv['number']}: {reason}", inv["institute_id"])
    return invoice(db, inv_id)


# ------------------------------------------------------------------ the licence moves with what is paid
def extension_for(db: DB, inst: dict, inv: dict) -> date | None:
    """The licence end date this paid invoice gives (None = it does not move it)."""
    if inv["status"] != "PAID" or inv.get("extended") or not inv.get("period_end"):
        return None
    end = _date(inv["period_end"])
    cur = _date(inst.get("expires_on"))
    return end if cur is None or end > cur else None


def apply_extension(db: DB, inst: dict, inv: dict) -> dict:
    """Set the console's licence end date for a paid invoice (sending it to the institute is the caller's: main / round)."""
    new_end = extension_for(db, inst, inv)
    db.run("UPDATE invoices SET extended = 1, updated_at = ? WHERE id = ?", now(), inv["id"])
    if new_end is None:
        return inst
    db.run("UPDATE institutes SET expires_on = ?, updated_at = ? WHERE id = ?", _iso(new_end), now(), inst["id"])
    db.put(f"licence_pending:{inst['id']}", True)
    db.log("licence.extended", f"{inv['number']} paid: licence now ends {new_end:%d %b %Y}", inst["id"])
    return db.one("SELECT * FROM institutes WHERE id = ?", inst["id"])


# ------------------------------------------------------------------ what the institute is sent
def body_for_institute(db: DB, inst: dict, today: date | None = None) -> dict:
    """Open invoices plus the last 12 others, with everything the portal needs to show and print them."""
    today = today or date.today()
    p = profile(db, inst["id"])
    c = company(db)
    invs = invoices_for(db, inst["id"], today)
    open_ = [i for i in invs if i["status"] in ("ISSUED", "PART_PAID")]
    rest = [i for i in invs if i["status"] not in ("ISSUED", "PART_PAID")][:12]
    keep = ("id", "number", "issued_on", "due_on", "period_start", "period_end", "lines", "total", "paid", "status", "note", "cancelled_reason")
    out = []
    for i in open_ + rest:
        d = {k: i.get(k) for k in keep}
        d["payments"] = [{"received_on": x["received_on"], "amount": x["amount"], "method": x["method_text"], "reference": x.get("reference")}
                         for x in i["payments"]]
        out.append(d)
    return {"company": {**{k: c[k] for k in ("name", "address", "phone", "email", "bank_details", "footer", "currency")},
                        "logo": db.get("company_logo") or None},
            "customer": {"name": inst["name"], "contact_person": p.get("contact_name") or inst.get("contact_person"),
                         "phone": p.get("contact_phone") or inst.get("contact_phone"), "email": p.get("contact_email") or inst.get("contact_email")},
            "contact": inst.get("licence_contact") or c.get("phone") or None,
            "invoices": out, "notify": None}


def body_hash(body: dict) -> str:
    return hashlib.sha256(json.dumps({k: v for k, v in body.items() if k != "notify"}, sort_keys=True, default=str).encode()).hexdigest()


# ------------------------------------------------------------------ who owes you
def owes(db: DB, today: date | None = None) -> dict:
    today = today or date.today()
    rows = []
    for inst in db.all("SELECT * FROM institutes ORDER BY name"):
        invs = [i for i in invoices_for(db, inst["id"], today) if i["status"] in ("ISSUED", "PART_PAID")]
        p = profile(db, inst["id"])
        left = sum((Decimal(i["left"]) for i in invs), Decimal(0))
        overdue = [i for i in invs if i["state"] == "OVERDUE"]
        oldest = min((i["due_on"] for i in overdue), default=None)
        rows.append({"id": inst["id"], "name": inst["name"], "slug": inst["slug"], "amount": p["amount"], "cycle": p["cycle_text"] if p["set"] else None,
                     "next_period_start": p["next_period_start"] if p["set"] and p["auto_invoice"] else None,
                     "expires_on": inst.get("expires_on"), "open": len(invs), "left": str(left),
                     "overdue": len(overdue), "overdue_left": str(sum((Decimal(i["left"]) for i in overdue), Decimal(0))),
                     "days_overdue": (today - _date(oldest)).days if oldest else 0,
                     "invoices": [{"id": i["id"], "number": i["number"], "due_on": i["due_on"], "left": i["left"], "state": i["state"]} for i in invs]})
    rows.sort(key=lambda r: (-r["days_overdue"], -Decimal(r["left"]), r["name"]))
    month0 = today.replace(day=1)
    got = db.all("SELECT amount FROM payments WHERE received_on >= ?", _iso(month0))
    pays = db.all("""SELECT p.*, i.number, s.name AS institute FROM payments p JOIN invoices i ON i.id = p.invoice_id
                     JOIN institutes s ON s.id = p.institute_id ORDER BY p.received_on DESC, p.id DESC LIMIT 20""")
    for x in pays:
        x["method"] = METHOD_TEXT.get(x["method"], x["method"])
    return {"institutes": rows, "currency": company(db)["currency"],
            "totals": {"left": str(sum((Decimal(r["left"]) for r in rows), Decimal(0))),
                       "overdue": str(sum((Decimal(r["overdue_left"]) for r in rows), Decimal(0))),
                       "received_this_month": str(sum((Decimal(g["amount"]) for g in got), Decimal(0))),
                       "owing": sum(1 for r in rows if Decimal(r["left"]) > 0)},
            "recent_payments": pays}


# ------------------------------------------------------------------ made by themselves, every round
def due_invoices(db: DB, inst: dict, today: date | None = None) -> list[int]:
    """Make the invoice for the next period once it is `invoice_days_before` days away (one period per round at most)."""
    today = today or date.today()
    p = profile(db, inst["id"])
    if not p["set"] or not p["auto_invoice"] or not p["next_period_start"] or dec(p["amount"]) <= 0:
        return []
    start = _date(p["next_period_start"])
    if start - timedelta(days=int(p["invoice_days_before"])) > today:
        return []
    months = int(p["cycle_months"])
    end = period_end(start, months)
    made = []
    exists = db.one("SELECT id FROM invoices WHERE institute_id = ? AND period_start = ? AND status != 'CANCELLED'", inst["id"], _iso(start))
    if not exists:
        plan = db.one("SELECT name FROM plans WHERE code = ?", inst["plan_code"]) if inst.get("plan_code") else None
        what = p["description"] or (f"{plan['name']} plan" if plan else "Portal subscription")
        desc = f"{what}: {start:%d %b %Y} to {end:%d %b %Y}"
        due = max(start, today + timedelta(days=MIN_DAYS_TO_PAY))
        made.append(create_invoice(db, inst, lines=[{"description": desc, "amount": p["amount"]}], due_on=due, issued_on=today,
                                   period_start=start, period_end_=end, note=p["note"], auto=True))
    db.run("UPDATE billing_profiles SET next_period_start = ?, updated_at = ? WHERE institute_id = ?", _iso(end + timedelta(days=1)), now(), inst["id"])
    return made


def reminder_due(inv: dict, today: date) -> str | None:
    """Which reminder (if any) the billing contact should get today for this open invoice. Each is sent once."""
    sent = set(inv["reminders"])
    due = _date(inv["due_on"])
    if "issued" not in sent:
        return "issued"
    if today >= due - timedelta(days=3) and today <= due and "due_soon" not in sent and _date(inv["issued_on"]) < due - timedelta(days=3):
        return "due_soon"
    if today > due:
        late = (today - due).days
        for n in range(OVERDUE_REMINDERS):
            key = f"overdue_{n}"
            if key not in sent and late >= 1 + 7 * n:
                return key
    return None


def mark_reminded(db: DB, inv: dict, key: str) -> None:
    rem = list(inv["reminders"]) + [key]
    db.run("UPDATE invoices SET reminders = ?, updated_at = ? WHERE id = ?", json.dumps(rem), now(), inv["id"])


def reminder_text(db: DB, inst: dict, inv: dict, key: str) -> tuple[str, str]:
    c = company(db)
    cur = c["currency"]
    who = c["name"] or "Your portal provider"
    due = _date(inv["due_on"])
    left = money(inv["left"], cur)
    if key == "issued":
        subject = f"Invoice {inv['number']} from {who}: {left}, due {due:%d %b %Y}"
        first = f"Your invoice {inv['number']} for {left} is ready. Please pay by {due:%d %b %Y}."
    elif key == "due_soon":
        subject = f"Reminder: invoice {inv['number']} ({left}) is due on {due:%d %b %Y}"
        first = f"A reminder that invoice {inv['number']} for {left} is due on {due:%d %b %Y}."
    else:
        subject = f"Overdue: invoice {inv['number']} ({left}) was due on {due:%d %b %Y}"
        first = f"Invoice {inv['number']} for {left} was due on {due:%d %b %Y} and is not paid yet."
        if inst.get("expires_on"):
            first += " Please pay soon so the portal keeps working."
    lines = [f"Dear {inst['name']},", "", first]
    if inv.get("period_start"):
        lines.append(f"For: {_date(inv['period_start']):%d %b %Y} to {_date(inv['period_end']):%d %b %Y}.")
    if c.get("bank_details"):
        lines += ["", "How to pay:", c["bank_details"], f"Please write {inv['number']} as the payment reference."]
    lines += ["", "Your administrators can open and print the invoice in the portal (the bar at the top of the page)."]
    if c.get("phone") or c.get("email"):
        lines.append("Questions: " + " / ".join(x for x in (c.get("phone"), c.get("email")) if x))
    lines += ["", who]
    return subject, "\n".join(lines)
