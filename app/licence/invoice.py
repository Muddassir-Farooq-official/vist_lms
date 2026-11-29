"""The owner's invoice to an institute, as one printable page (Print / Save as PDF in the browser).

The same page is shown in the owner console and, for the institute's administrators, in the portal (the console sends the
invoice to the institute with its billing, app/licence/router.py). Everything is escaped; the page has no scripts and only
its own inline styles, so it can be served with a strict Content-Security-Policy (INVOICE_CSP).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from html import escape

INVOICE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"

STATUS_TEXT = {"ISSUED": "Unpaid", "PART_PAID": "Part paid", "PAID": "Paid", "CANCELLED": "Cancelled"}


STYLE = """body { font: 14px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: #1d2433; background: #f3f5f8; margin: 0; }
.page { max-width: 760px; margin: 24px auto; background: #fff; padding: 40px 44px; border-radius: 10px; box-shadow: 0 2px 12px rgba(0,0,0,.06); }
header { display: flex; justify-content: space-between; gap: 24px; border-bottom: 2px solid #1d2433; padding-bottom: 18px; }
h1 { font-size: 26px; margin: 0; letter-spacing: .5px; } h2 { font-size: 18px; margin: 0 0 4px; } h3 { font-size: 14px; margin: 0 0 6px; }
.muted { color: #5b6475; font-size: 13px; } .right { text-align: right; }
.chip { display: inline-block; padding: 2px 10px; border-radius: 999px; font-weight: 700; font-size: 12px; background: #eceef2; }
.chip.PAID { background: #e3f4ec; color: #1f6f54; } .chip.OVERDUE { background: #fde7e7; color: #b42318; }
.chip.ISSUED, .chip.PART_PAID { background: #fff4d6; color: #8a5a00; } .chip.CANCELLED { background: #eceef2; color: #475467; }
.cols { display: flex; justify-content: space-between; gap: 24px; margin: 22px 0; }
table { width: 100%; border-collapse: collapse; margin: 8px 0 18px; }
th, td { padding: 9px 6px; border-bottom: 1px solid #e4e7ec; text-align: left; vertical-align: top; }
th { font-size: 12px; text-transform: uppercase; color: #5b6475; letter-spacing: .4px; }
td.n, th.n { text-align: right; white-space: nowrap; }
tr.total td { font-weight: 700; font-size: 16px; border-bottom: 2px solid #1d2433; }
.box { border: 1px solid #e4e7ec; border-radius: 8px; padding: 14px 16px; margin-top: 10px; }
.hint { text-align: center; color: #5b6475; font-size: 13px; margin: 0 0 18px; }
.foot { margin-top: 28px; text-align: center; }
@media print { body { background: #fff; } .page { box-shadow: none; margin: 0; max-width: none; padding: 0; } .hint { display: none; } }
.logo { max-height: 64px; max-width: 220px; display: block; margin-bottom: 8px; }
"""

LOGO_RE = r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$"


def logo_html(company: dict) -> str:
    """The owner's logo (a data: URL checked when it was uploaded, console/documents.py), or nothing."""
    import re

    logo = str(company.get("logo") or "")
    return f'<img class="logo" src="{escape(logo)}" alt="">' if logo and re.match(LOGO_RE, logo) else ""


def money(v, currency: str = "Rs") -> str:
    try:
        d = Decimal(str(v or 0))
    except InvalidOperation:
        d = Decimal(0)
    whole = f"{d:,.2f}"
    if whole.endswith(".00"):
        whole = whole[:-3]
    return f"{currency} {whole}".strip()


def _d(v) -> str:
    if not v:
        return ""
    try:
        return date.fromisoformat(str(v)[:10]).strftime("%d %b %Y")
    except ValueError:
        return escape(str(v))


def _lines(text: str | None) -> str:
    return "<br>".join(escape(x) for x in (text or "").splitlines() if x.strip())


def status_of(inv: dict, today: date | None = None) -> str:
    """ISSUED | PART_PAID | PAID | CANCELLED, plus OVERDUE for an unpaid one past its due date."""
    st = inv.get("status") or "ISSUED"
    if st in ("PAID", "CANCELLED"):
        return st
    today = today or date.today()
    due = inv.get("due_on")
    if due and date.fromisoformat(str(due)[:10]) < today:
        return "OVERDUE"
    return st


def render(inv: dict, company: dict, customer: dict, *, today: date | None = None) -> str:
    """inv: {number, issued_on, due_on, period_start, period_end, lines: [{description, amount}], total, paid, status, note,
    payments: [{received_on, amount, method, reference}]}. company: the owner's details (name, address, phone, email,
    bank_details, footer, currency). customer: {name, contact_person, phone, email}."""
    cur = (company.get("currency") or "Rs").strip() or "Rs"
    st = status_of(inv, today)
    label = "Overdue" if st == "OVERDUE" else STATUS_TEXT.get(st, st)
    due_left = Decimal(str(inv.get("total") or 0)) - Decimal(str(inv.get("paid") or 0))
    rows = "".join(f"<tr><td>{escape(str(l.get('description') or ''))}</td><td class='n'>{escape(money(l.get('amount'), cur))}</td></tr>"
                   for l in (inv.get("lines") or []))
    pays = "".join(f"<tr><td>{_d(p.get('received_on'))} · {escape(str(p.get('method') or ''))}"
                   f"{(' · ' + escape(str(p['reference']))) if p.get('reference') else ''}</td><td class='n'>− {escape(money(p.get('amount'), cur))}</td></tr>"
                   for p in (inv.get("payments") or []))
    period = (f"<p><b>For:</b> {_d(inv.get('period_start'))} to {_d(inv.get('period_end'))}</p>" if inv.get("period_start") else "")
    bank = (f"<div class='box'><h3>How to pay</h3><p>{_lines(company.get('bank_details'))}</p>"
            f"<p class='muted'>Please write <b>{escape(str(inv.get('number') or ''))}</b> as the payment reference.</p></div>"
            if company.get("bank_details") and st not in ("PAID", "CANCELLED") else "")
    note = f"<p class='muted'>{_lines(inv.get('note'))}</p>" if inv.get("note") else ""
    footer = f"<p class='muted foot'>{_lines(company.get('footer'))}</p>" if company.get("footer") else ""
    cust_bits = [escape(str(customer.get(k))) for k in ("contact_person", "phone", "email") if customer.get(k)]
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Invoice {escape(str(inv.get('number') or ''))}</title>
<style>
{STYLE}
</style></head>
<body><div class="page">
<p class="hint">To save it as a PDF or print it, press Ctrl+P (⌘P on a Mac) and choose "Save as PDF" or your printer.</p>
<header>
  <div>{logo_html(company)}<h2>{escape(str(company.get('name') or ''))}</h2><p class="muted">{'<br>'.join(x for x in (_lines(company.get('address')), escape(str(company.get('phone') or '')), escape(str(company.get('email') or ''))) if x)}</p></div>
  <div class="right"><h1>INVOICE</h1><p><b>{escape(str(inv.get('number') or ''))}</b><br><span class="chip {st}">{escape(label)}</span></p></div>
</header>
<div class="cols">
  <div><h3>Bill to</h3><p><b>{escape(str(customer.get('name') or ''))}</b>{('<br>' + '<br>'.join(cust_bits)) if cust_bits else ''}</p></div>
  <div class="right"><p><b>Date:</b> {_d(inv.get('issued_on'))}<br><b>Due:</b> {_d(inv.get('due_on'))}</p>{period}</div>
</div>
<table><thead><tr><th>Description</th><th class="n">Amount</th></tr></thead><tbody>{rows}
<tr class="total"><td>Total</td><td class="n">{escape(money(inv.get('total'), cur))}</td></tr>{pays}
{('<tr class="total"><td>Still to pay</td><td class="n">' + escape(money(max(due_left, Decimal(0)), cur)) + '</td></tr>') if pays and st != 'CANCELLED' else ''}
</tbody></table>
{note}{bank}{footer}
</div></body></html>"""
