"""Documents: invoices, quotations and receipts for anyone (not only the institutes), with your logo.

  * Lines: description, quantity x unit price. A discount (an amount or a %) on the whole document, then tax (GST %).
  * Invoices record what was paid: Unpaid / Part paid / Paid / Overdue (past the due date). A payment can make a receipt.
  * Quotations have a "valid until" and become an invoice in one click (the quotation is then marked Accepted).
  * Receipts: money received (from whom, how, the reference), for the lines on it.
  * Numbers: INV-2026-0001 (shared with the subscription invoices in Billing, so they never clash), QUO-2026-0001,
    RCT-2026-0001. Customers are remembered for next time.

Money is kept as text (Decimal), never as floats. The printable page has no scripts (strict CSP, like Billing).
"""
from __future__ import annotations

import base64
import json
import re
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from html import escape

from app.licence.invoice import LOGO_RE, STYLE, logo_html, money
from console.billing import BillingError, company, dec
from console.db import DB, now

KINDS = {"INVOICE": "Invoice", "QUOTATION": "Quotation", "RECEIPT": "Receipt"}
PREFIX = {"QUOTATION": "QUO", "RECEIPT": "RCT"}
METHODS = {"BANK": "Bank transfer", "JAZZCASH": "JazzCash", "EASYPAISA": "Easypaisa", "CASH": "Cash", "CHEQUE": "Cheque", "CARD": "Card", "OTHER": "Other"}
LOGO_MAX = 300_000
CENT = Decimal("0.01")

def q2(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


def _date(v) -> date | None:
    if not v:
        return None
    try:
        return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])
    except ValueError as e:
        raise BillingError(f"'{v}' is not a date") from e


# ------------------------------------------------------------------ the logo (one, used everywhere)
def set_logo(db: DB, data_url: str | None) -> str | None:
    if not data_url:
        db.put("company_logo", None)
        return None
    if not re.match(LOGO_RE, data_url):
        raise BillingError("Use a PNG, JPG or WEBP picture.")
    raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    if len(raw) > LOGO_MAX:
        raise BillingError("The logo is too big: use a picture under 300 KB (e.g. 600 x 200 pixels).")
    magic = {"png": raw[:8] == b"\x89PNG\r\n\x1a\n", "jpeg": raw[:3] == b"\xff\xd8\xff", "webp": raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"}
    kind = data_url[len("data:image/"):].split(";", 1)[0]
    if not magic.get(kind):
        raise BillingError("That file is not the picture it says it is.")
    db.put("company_logo", data_url)
    return data_url


def company_with_logo(db: DB) -> dict:
    c = company(db)
    c["logo"] = db.get("company_logo") or None
    return c


# ------------------------------------------------------------------ customers
def customers(db: DB, q: str | None = None) -> list[dict]:
    if q:
        like = f"%{q.strip()}%"
        return db.all("SELECT * FROM customers WHERE name LIKE ? OR phone LIKE ? OR email LIKE ? ORDER BY name LIMIT 50", like, like, like)
    return db.all("SELECT * FROM customers ORDER BY name LIMIT 500")


def _clean_customer(c: dict) -> dict:
    out = {k: (str(c.get(k) or "").strip()[:300] or None) for k in ("name", "contact_person", "phone", "email", "address")}
    if not out["name"]:
        raise BillingError("Who is it for? Give the customer's name.")
    return out


def save_customer(db: DB, c: dict, customer_id: int | None = None) -> int:
    c = _clean_customer(c)
    t = now()
    if customer_id and db.one("SELECT id FROM customers WHERE id = ?", customer_id):
        db.run("UPDATE customers SET name = ?, contact_person = ?, phone = ?, email = ?, address = ?, updated_at = ? WHERE id = ?",
               c["name"], c["contact_person"], c["phone"], c["email"], c["address"], t, customer_id)
        return customer_id
    same = db.one("SELECT id FROM customers WHERE lower(name) = lower(?) AND coalesce(phone, '') = coalesce(?, '')", c["name"], c["phone"])
    if same:
        return save_customer(db, c, same["id"])
    return db.run("INSERT INTO customers (name, contact_person, phone, email, address, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                  c["name"], c["contact_person"], c["phone"], c["email"], c["address"], t, t)


def delete_customer(db: DB, customer_id: int) -> None:
    db.run("DELETE FROM customers WHERE id = ?", customer_id)          # documents keep their own copy of the details


# ------------------------------------------------------------------ the numbers
def totals(d: dict) -> dict:
    lines = d.get("lines") or []
    sub = q2(sum((dec(l.get("qty") or 0) * dec(l.get("unit_price") or 0) for l in lines), Decimal(0)))
    dv = dec(d.get("discount_value") or 0)
    disc = q2(sub * dv / 100) if d.get("discount_type") == "PERCENT" else (dv if d.get("discount_type") == "AMOUNT" else Decimal(0))
    disc = min(max(disc, Decimal(0)), sub)
    taxable = sub - disc
    tax = q2(taxable * dec(d.get("tax_percent") or 0) / 100)
    total = taxable + tax
    paid = total if d.get("kind") == "RECEIPT" else dec(d.get("paid") or 0)
    return {"subtotal": str(sub), "discount": str(disc), "tax": str(tax), "total": str(total), "paid": str(paid),
            "due": str(max(total - paid, Decimal(0)))}


def state_of(d: dict, today: date | None = None) -> str:
    today = today or date.today()
    if d.get("status") in ("CANCELLED", "ACCEPTED"):
        return d["status"]
    t = d.get("totals") or totals(d)
    if d["kind"] == "RECEIPT":
        return "RECEIVED"
    if d["kind"] == "QUOTATION":
        until = _date(d.get("until_on"))
        return "EXPIRED" if until and until < today else "OPEN"
    if Decimal(t["total"]) > 0 and Decimal(t["due"]) <= 0:
        return "PAID"
    until = _date(d.get("until_on"))
    if until and until < today:
        return "OVERDUE"
    return "PART_PAID" if Decimal(t["paid"]) > 0 else "UNPAID"


def next_number(db: DB, kind: str, issued: date) -> str:
    prefix = company(db)["prefix"] if kind == "INVOICE" else PREFIX[kind]
    head = f"{prefix}-{issued.year}-"
    nums = [r["number"] for r in db.all("SELECT number FROM documents WHERE number LIKE ?", head + "%")]
    if kind == "INVOICE":
        nums += [r["number"] for r in db.all("SELECT number FROM invoices WHERE number LIKE ?", head + "%")]
    n = max((int(x.rsplit("-", 1)[1]) for x in nums if x.rsplit("-", 1)[1].isdigit()), default=0) + 1
    return f"{head}{n:04d}"


# ------------------------------------------------------------------ documents
def _clean(db: DB, body: dict) -> dict:
    kind = body.get("kind")
    if kind not in KINDS:
        raise BillingError("Choose an invoice, a quotation or a receipt.")
    lines = []
    for l in body.get("lines") or []:
        desc = str(l.get("description") or "").strip()[:300]
        qty, price = dec(l.get("qty") if l.get("qty") not in (None, "") else 1), dec(l.get("unit_price") or 0)
        if not desc and price == 0:
            continue
        if not desc:
            raise BillingError("Every line needs a description.")
        if qty <= 0 or price < 0:
            raise BillingError(f"'{desc}': the quantity must be more than 0 and the price not negative.")
        lines.append({"description": desc, "qty": str(qty.normalize() if qty == qty.to_integral() else qty), "unit_price": str(price)})
    if not lines:
        raise BillingError("Add at least one line.")
    dtype = body.get("discount_type") or "NONE"
    if dtype not in ("NONE", "AMOUNT", "PERCENT"):
        raise BillingError("Bad discount.")
    dval = dec(body.get("discount_value") or 0)
    if dval < 0 or (dtype == "PERCENT" and dval > 100):
        raise BillingError("The discount must be between 0 and 100%.")
    tax = dec(body.get("tax_percent") or 0)
    if tax < 0 or tax > 100:
        raise BillingError("Tax must be between 0 and 100%.")
    issued = _date(body.get("issued_on")) or date.today()
    until = _date(body.get("until_on"))
    if until and until < issued:
        raise BillingError("The due / valid-until date cannot be before the document's date.")
    method = body.get("method") or None
    if method and method not in METHODS:
        raise BillingError("Choose how it was paid.")
    out = {"kind": kind, "customer": _clean_customer(body.get("customer") or {}), "issued_on": issued.isoformat(),
           "until_on": until.isoformat() if until and kind != "RECEIPT" else None, "lines": lines, "discount_type": dtype,
           "discount_value": str(dval), "tax_label": (str(body.get("tax_label") or "").strip()[:30] or ("GST" if tax else None)),
           "tax_percent": str(tax), "paid": str(dec(body.get("paid") or 0)) if kind == "INVOICE" else "0",
           "method": method if kind == "RECEIPT" else None, "reference": (str(body.get("reference") or "").strip()[:120] or None),
           "notes": (str(body.get("notes") or "").strip()[:1000] or None)}
    t = totals(out)
    if Decimal(t["total"]) <= 0:
        raise BillingError("The total must be more than zero.")
    if kind == "INVOICE" and Decimal(out["paid"]) > Decimal(t["total"]):
        raise BillingError("Paid cannot be more than the total.")
    if kind == "INVOICE" and Decimal(out["paid"]) < 0:
        raise BillingError("Paid cannot be negative.")
    return out


def _row(d: dict) -> dict:
    d = dict(d)
    d["customer"] = json.loads(d["customer"])
    d["lines"] = json.loads(d["lines"])
    d["payments"] = json.loads(d.get("payments") or "[]")
    d["totals"] = totals(d)
    d["state"] = state_of(d)
    d["kind_text"] = KINDS[d["kind"]]
    return d


def get(db: DB, doc_id: int) -> dict | None:
    r = db.one("SELECT * FROM documents WHERE id = ?", doc_id)
    return _row(r) if r else None


def listing(db: DB, kind: str | None = None, q: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM documents WHERE 1 = 1", []
    if kind in KINDS:
        sql += " AND kind = ?"
        args.append(kind)
    if q:
        sql += " AND (number LIKE ? OR customer LIKE ? OR lines LIKE ?)"
        args += [f"%{q.strip()}%"] * 3
    rows = db.all(sql + " ORDER BY issued_on DESC, id DESC LIMIT 300", *args)
    return [_row(r) for r in rows]


def create(db: DB, body: dict, *, save_cust: bool = True, from_id: int | None = None) -> dict:
    d = _clean(db, body)
    cid = save_customer(db, d["customer"], body.get("customer_id")) if save_cust else (body.get("customer_id") or None)
    number = next_number(db, d["kind"], date.fromisoformat(d["issued_on"]))
    t = now()
    doc_id = db.run("""INSERT INTO documents (kind, number, customer_id, customer, issued_on, until_on, lines, discount_type, discount_value,
                       tax_label, tax_percent, paid, method, reference, notes, status, from_id, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ISSUED', ?, ?, ?)""",
                    d["kind"], number, cid, json.dumps(d["customer"]), d["issued_on"], d["until_on"], json.dumps(d["lines"]),
                    d["discount_type"], d["discount_value"], d["tax_label"], d["tax_percent"], d["paid"], d["method"], d["reference"],
                    d["notes"], from_id, t, t)
    doc = get(db, doc_id)
    db.log("document.made", f"{doc['kind_text']} {number} for {d['customer']['name']}: {money(doc['totals']['total'], company(db)['currency'])}")
    return doc


def update(db: DB, doc_id: int, body: dict, *, save_cust: bool = True) -> dict:
    old = get(db, doc_id)
    if old is None:
        raise BillingError("No such document.")
    if old["status"] in ("CANCELLED", "ACCEPTED"):
        raise BillingError(f"{old['number']} is {old['status'].lower()}: make a copy instead.")
    d = _clean(db, {**body, "kind": old["kind"]})
    cid = save_customer(db, d["customer"], body.get("customer_id") or old["customer_id"]) if save_cust else old["customer_id"]
    db.run("""UPDATE documents SET customer_id = ?, customer = ?, issued_on = ?, until_on = ?, lines = ?, discount_type = ?, discount_value = ?,
              tax_label = ?, tax_percent = ?, paid = ?, method = ?, reference = ?, notes = ?, updated_at = ? WHERE id = ?""",
           cid, json.dumps(d["customer"]), d["issued_on"], d["until_on"], json.dumps(d["lines"]), d["discount_type"], d["discount_value"],
           d["tax_label"], d["tax_percent"], d["paid"], d["method"], d["reference"], d["notes"], now(), doc_id)
    db.log("document.changed", old["number"])
    return get(db, doc_id)


def cancel(db: DB, doc_id: int, reason: str) -> dict:
    d = get(db, doc_id)
    if d is None:
        raise BillingError("No such document.")
    if len((reason or "").strip()) < 3:
        raise BillingError("Say why it is cancelled.")
    db.run("UPDATE documents SET status = 'CANCELLED', cancelled_reason = ?, updated_at = ? WHERE id = ?", reason.strip()[:300], now(), doc_id)
    db.log("document.cancelled", f"{d['number']}: {reason.strip()[:200]}")
    return get(db, doc_id)


def _copy_body(d: dict, kind: str) -> dict:
    return {"kind": kind, "customer": d["customer"], "customer_id": d["customer_id"], "lines": d["lines"], "discount_type": d["discount_type"],
            "discount_value": d["discount_value"], "tax_label": d["tax_label"], "tax_percent": d["tax_percent"], "notes": d["notes"]}


def duplicate(db: DB, doc_id: int) -> dict:
    d = get(db, doc_id)
    if d is None:
        raise BillingError("No such document.")
    return create(db, {**_copy_body(d, d["kind"]), "issued_on": date.today().isoformat(),
                       "until_on": (date.today() + timedelta(days=15)).isoformat() if d["kind"] != "RECEIPT" else None}, save_cust=False)


def to_invoice(db: DB, doc_id: int, due_days: int = 15) -> dict:
    q = get(db, doc_id)
    if q is None or q["kind"] != "QUOTATION":
        raise BillingError("Only a quotation becomes an invoice.")
    if q["status"] in ("ACCEPTED", "CANCELLED"):
        raise BillingError(f"{q['number']} is already {q['status'].lower()}.")
    inv = create(db, {**_copy_body(q, "INVOICE"), "issued_on": date.today().isoformat(),
                      "until_on": (date.today() + timedelta(days=due_days)).isoformat(),
                      "notes": ((q["notes"] or "") + f"\nAs quoted in {q['number']}.").strip()}, save_cust=False, from_id=doc_id)
    db.run("UPDATE documents SET status = 'ACCEPTED', to_id = ?, updated_at = ? WHERE id = ?", inv["id"], now(), doc_id)
    db.log("document.accepted", f"{q['number']} became {inv['number']}")
    return inv


def record_payment(db: DB, doc_id: int, *, amount, received_on, method: str, reference: str | None, make_receipt: bool) -> dict:
    inv = get(db, doc_id)
    if inv is None or inv["kind"] != "INVOICE":
        raise BillingError("Payments are recorded on invoices.")
    if inv["status"] == "CANCELLED":
        raise BillingError("It is cancelled.")
    amt = dec(amount)
    if amt <= 0:
        raise BillingError("The amount must be more than zero.")
    if amt > Decimal(inv["totals"]["due"]):
        raise BillingError(f"That is more than is still to pay ({money(inv['totals']['due'], company(db)['currency'])}).")
    if method not in METHODS:
        raise BillingError("Choose how it was paid.")
    day = _date(received_on) or date.today()
    if day > date.today():
        raise BillingError("The day it was received cannot be in the future.")
    receipt = None
    if make_receipt:
        receipt = create(db, {"kind": "RECEIPT", "customer": inv["customer"], "customer_id": inv["customer_id"], "issued_on": day.isoformat(),
                              "lines": [{"description": f"Payment against invoice {inv['number']}", "qty": "1", "unit_price": str(amt)}],
                              "method": method, "reference": reference}, save_cust=False, from_id=doc_id)
    pays = inv["payments"] + [{"received_on": day.isoformat(), "amount": str(amt), "method": METHODS[method], "reference": reference,
                               "receipt": receipt["number"] if receipt else None}]
    db.run("UPDATE documents SET paid = ?, payments = ?, updated_at = ? WHERE id = ?", str(Decimal(inv["paid"]) + amt), json.dumps(pays), now(), doc_id)
    db.log("document.paid", f"{inv['number']}: {money(amt, company(db)['currency'])} by {METHODS[method]}" + (f", receipt {receipt['number']}" if receipt else ""))
    return {"invoice": get(db, doc_id), "receipt": receipt}


# ------------------------------------------------------------------ the printable page
STATE_TEXT = {"UNPAID": "Unpaid", "PART_PAID": "Part paid", "PAID": "Paid", "OVERDUE": "Overdue", "CANCELLED": "Cancelled",
              "OPEN": "Open", "EXPIRED": "Expired", "ACCEPTED": "Accepted", "RECEIVED": "Received"}
STATE_CHIP = {"UNPAID": "ISSUED", "PART_PAID": "PART_PAID", "PAID": "PAID", "OVERDUE": "OVERDUE", "CANCELLED": "CANCELLED",
              "OPEN": "ISSUED", "EXPIRED": "CANCELLED", "ACCEPTED": "PAID", "RECEIVED": "PAID"}


def _d(v) -> str:
    x = _date(v)
    return x.strftime("%d %b %Y") if x else ""


def _br(text) -> str:
    return "<br>".join(escape(x) for x in str(text or "").splitlines() if x.strip())


def _num(v) -> str:
    d = Decimal(str(v))
    return f"{d:,.2f}".rstrip("0").rstrip(".") if d != d.to_integral() else f"{d:,.0f}"


def render(d: dict, comp: dict) -> str:
    cur = (comp.get("currency") or "Rs").strip() or "Rs"
    t, st, kind = d["totals"], d["state"], d["kind"]
    cust = d["customer"]
    rows = "".join(f"<tr><td>{escape(l['description'])}</td><td class='n'>{escape(_num(l['qty']))}</td>"
                   f"<td class='n'>{escape(money(l['unit_price'], cur))}</td>"
                   f"<td class='n'>{escape(money(dec(l['qty']) * dec(l['unit_price']), cur))}</td></tr>" for l in d["lines"])
    sums = [("Subtotal", t["subtotal"])]
    if Decimal(t["discount"]) > 0:
        sums.append(("Discount" + (f" ({_num(d['discount_value'])}%)" if d["discount_type"] == "PERCENT" else ""), "-" + t["discount"]))
    if Decimal(t["tax"]) > 0:
        sums.append((f"{d['tax_label'] or 'Tax'} ({_num(d['tax_percent'])}%)", t["tax"]))
    sum_rows = "".join(f"<tr><td colspan='3' class='n'>{escape(k)}</td><td class='n'>{escape(money(v, cur) if not str(v).startswith('-') else '- ' + money(v[1:], cur))}</td></tr>"
                       for k, v in sums)
    total_label = "Amount received" if kind == "RECEIPT" else "Total"
    after = ""
    if kind == "INVOICE":
        for p in d["payments"]:
            after += (f"<tr><td colspan='3' class='n'>Paid {_d(p['received_on'])} · {escape(p['method'])}"
                      f"{' · ' + escape(p['reference']) if p.get('reference') else ''}</td><td class='n'>- {escape(money(p['amount'], cur))}</td></tr>")
        if Decimal(t["paid"]) > 0 and not d["payments"]:
            after += f"<tr><td colspan='3' class='n'>Paid</td><td class='n'>- {escape(money(t['paid'], cur))}</td></tr>"
        if Decimal(t["paid"]) > 0 and st != "CANCELLED":
            after += f"<tr class='total'><td colspan='3' class='n'>Balance due</td><td class='n'>{escape(money(t['due'], cur))}</td></tr>"
    dates = f"<b>Date:</b> {_d(d['issued_on'])}"
    if kind == "INVOICE" and d.get("until_on"):
        dates += f"<br><b>Due:</b> {_d(d['until_on'])}"
    if kind == "QUOTATION" and d.get("until_on"):
        dates += f"<br><b>Valid until:</b> {_d(d['until_on'])}"
    received = ""
    if kind == "RECEIPT":
        received = (f"<div class='box'><p>Received with thanks from <b>{escape(cust['name'])}</b> the sum of "
                    f"<b>{escape(money(t['total'], cur))}</b>{' by ' + escape(METHODS.get(d['method'] or '', '')) if d.get('method') else ''}"
                    f"{' (ref. ' + escape(d['reference']) + ')' if d.get('reference') else ''}.</p></div>")
    bank = (f"<div class='box'><h3>How to pay</h3><p>{_br(comp.get('bank_details'))}</p><p class='muted'>Please write <b>{escape(d['number'])}</b> as the payment reference.</p></div>"
            if kind == "INVOICE" and comp.get("bank_details") and st not in ("PAID", "CANCELLED") else "")
    cancelled = f"<p class='muted'><b>Cancelled:</b> {escape(d.get('cancelled_reason') or '')}</p>" if st == "CANCELLED" else ""
    cust_bits = [escape(str(cust.get(k))) for k in ("contact_person", "phone", "email") if cust.get(k)]
    addr = _br(cust.get("address"))
    title = d["kind_text"].upper()
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(d['kind_text'])} {escape(d['number'])}</title>
<style>
{STYLE}
td.n, th.n {{ text-align: right; }}
</style></head>
<body><div class="page">
<p class="hint">To save it as a PDF or print it, press Ctrl+P (⌘P on a Mac) and choose "Save as PDF" or your printer.</p>
<header>
  <div>{logo_html(comp)}<h2>{escape(str(comp.get('name') or ''))}</h2><p class="muted">{'<br>'.join(x for x in (_br(comp.get('address')), escape(str(comp.get('phone') or '')), escape(str(comp.get('email') or ''))) if x)}</p></div>
  <div class="right"><h1>{escape(title)}</h1><p><b>{escape(d['number'])}</b><br><span class="chip {STATE_CHIP.get(st, '')}">{escape(STATE_TEXT.get(st, st))}</span></p></div>
</header>
<div class="cols">
  <div><h3>{'Received from' if kind == 'RECEIPT' else 'Bill to' if kind == 'INVOICE' else 'Quotation for'}</h3><p><b>{escape(cust['name'])}</b>{('<br>' + '<br>'.join(cust_bits)) if cust_bits else ''}{('<br>' + addr) if addr else ''}</p></div>
  <div class="right"><p>{dates}</p></div>
</div>
{received}
<table><thead><tr><th>Description</th><th class="n">Qty</th><th class="n">Unit price</th><th class="n">Amount</th></tr></thead><tbody>{rows}
{sum_rows}
<tr class="total"><td colspan="3" class="n">{total_label}</td><td class="n">{escape(money(t['total'], cur))}</td></tr>{after}
</tbody></table>
{cancelled}{'<p class="muted">' + _br(d['notes']) + '</p>' if d.get('notes') else ''}{bank}
{'<p class="muted foot">' + _br(comp.get('footer')) + '</p>' if comp.get('footer') else ''}
</div></body></html>"""
