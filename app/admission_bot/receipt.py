"""The applicant's admission receipt (PDF): the institute's header, the applicant's photo and details, every answer,
the documents with their status, the processing fee, the application status, and a QR code that opens this receipt.
"""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta, timezone

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admission_bot import applicant
from app.admission_bot import portal as P
from app.admission_bot.models import BotApplication, BotDocument, BotFormField, BotPayment

INK, MUTED, LINE, BLUE = colors.HexColor("#0f1d3d"), colors.HexColor("#5b6b8f"), colors.HexColor("#d5ddeb"), colors.HexColor("#0f1f4d")
GOOD, WARN, BAD = colors.HexColor("#15803d"), colors.HexColor("#a16207"), colors.HexColor("#b91c1c")
SKIP = {"name", "phone", "program", "email", "cnic"}


async def build(db: AsyncSession, app: BotApplication) -> bytes:
    from app.core import brand
    from app.core.clock import _tz
    from app.core.storage import get_file_path

    docs = (await db.execute(select(BotDocument).where(BotDocument.application_id == app.id).order_by(BotDocument.created_at))).scalars().all()
    pays = (await db.execute(select(BotPayment).where(BotPayment.application_id == app.id).order_by(BotPayment.created_at))).scalars().all()
    labels = {f.key: f.label for f in (await db.execute(select(BotFormField))).scalars()}
    from app.admission_bot.service import get_settings

    su = applicant.setup_of(await get_settings(db))

    buf = io.BytesIO()
    w, h = A4
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Admission application {app.ref}")
    x, right = 18 * mm, w - 18 * mm
    y = brand.draw_header(c, x=x, y_top=h - 14 * mm, width=right - x, compact=False, logo_h=16 * mm) - 4 * mm
    c.setFillColor(BLUE)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(x, y, "ADMISSION APPLICATION RECEIPT")
    c.setFont("Helvetica", 9)
    c.setFillColor(MUTED)
    when = app.created_at.astimezone(_tz()).strftime("%d %b %Y, %I:%M %p") if app.created_at else ""
    c.drawString(x, y - 5 * mm, f"Reference {app.ref}  ·  Submitted {when}")
    top = y - 9 * mm
    c.setStrokeColor(LINE)
    c.line(x, top, right, top)

    # photo, top right (35 x 45 mm, like a passport photo)
    pw, ph = 35 * mm, 45 * mm
    px, py = right - pw, top - 4 * mm - ph
    photo = applicant.first_doc_photo(list(docs))
    path = get_file_path(photo.storage_key) if photo else None
    c.setStrokeColor(LINE)
    c.rect(px, py, pw, ph)
    if path:
        try:
            img = ImageReader(str(path))
            iw, ih = img.getSize()
            scale = min(pw / iw, ph / ih)
            c.drawImage(img, px + (pw - iw * scale) / 2, py + (ph - ih * scale) / 2, iw * scale, ih * scale, mask="auto")
        except Exception:  # noqa: BLE001 - a broken image leaves the empty box
            path = None
    if not path:
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 8)
        c.drawCentredString(px + pw / 2, py + ph / 2, "Photo")

    y = top - 9 * mm
    col = px - 6 * mm

    def row(label: str, value: str, *, bold: bool = False, colour=INK, width: float | None = None) -> None:
        nonlocal y
        lim = (width or col) - x - 48 * mm
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 8.5)
        c.drawString(x, y, label)
        c.setFillColor(colour)
        font = "Helvetica-Bold" if bold else "Helvetica"
        c.setFont(font, 10)
        text = str(value or "—")
        while c.stringWidth(text, font, 10) > lim and len(text) > 4:
            text = text[:-2]
        c.drawString(x + 48 * mm, y, text)
        y -= 6.4 * mm

    row("Applicant's name", app.name, bold=True)
    row("Program applied for", app.program, bold=True)
    for key, label in (("guardian", None),):
        if app.answers.get(key):
            row(labels.get(key, "Father / guardian"), app.answers[key])
    row("CNIC / B-form", app.cnic or app.answers.get("cnic", ""))
    row("Phone", app.phone)
    row("Email", app.email + ("  (confirmed)" if app.email_verified else ""))
    status = applicant.STATUS_WORDS.get(app.status, app.status).replace(" 🎉", "")
    row("Application status", status, bold=True, colour=GOOD if app.status == "ADMITTED" else BAD if app.status in ("NOT_ADMITTED", "WITHDRAWN") else INK)
    y = min(y, py - 6 * mm)

    def heading(t: str) -> None:
        nonlocal y
        y -= 2 * mm
        c.setFillColor(BLUE)
        c.setFont("Helvetica-Bold", 10.5)
        c.drawString(x, y, t)
        c.setStrokeColor(LINE)
        c.line(x, y - 2 * mm, right, y - 2 * mm)
        y -= 7.5 * mm

    other = [(labels.get(kk, kk.replace("_", " ").capitalize()), v) for kk, v in (app.answers or {}).items() if kk not in SKIP | {"guardian"} and v]
    if other or app.merit:
        heading("Details")
        for label, v in other:
            row(label, str(v), width=right)
        m = app.merit or {}
        if m.get("aggregate") is not None and m.get("program"):
            row("Merit (as checked in the chat)", f"{P.pct(float(m['aggregate']))} for {m['program']}" + ("" if m.get("test") is not None else ", entry test not yet"),
                width=right)

    if su.get("documents") or docs:
        heading("Documents")
        latest: dict[str, BotDocument] = {d.kind: d for d in docs}
        for d in su.get("documents") or []:
            got = latest.get(d["key"])
            word, colour = ("Accepted", GOOD) if got and got.status == "ACCEPTED" else ("Not accepted, send again", BAD) if got and got.status == "REJECTED" \
                else ("Received, being checked", WARN) if got else (("Missing", BAD) if d.get("required") else ("Not sent (optional)", MUTED))
            row(d["label"], word, colour=colour, width=right)

    if app.fee_due:
        heading("Processing fee")
        row("Amount", P.rs(app.fee_due), bold=True, width=right)
        pw_ = applicant.PAY_WORDS.get(app.payment_status, app.payment_status)
        row("Payment", pw_.replace(" ✓", ""), colour=GOOD if app.payment_status == "PAID" else BAD if app.payment_status in ("DUE", "REJECTED") else WARN,
            width=right)
        last = pays[-1] if pays else None
        if last:
            row("Paid by", f"{applicant.ACCOUNT_LABELS.get(last.method, last.method)} · Transaction ID {last.txn_id}", width=right)

    # QR: opens this receipt, so the office can check it is genuine and current
    url = applicant.receipt_url(app, absolute=True)
    qs = 30 * mm
    qr = QrCodeWidget(url)
    b = qr.getBounds()
    d = Drawing(qs, qs, transform=[qs / (b[2] - b[0]), 0, 0, qs / (b[3] - b[1]), 0, 0])
    d.add(qr)
    qy = max(16 * mm, min(y - qs - 4 * mm, 40 * mm))
    renderPDF.draw(d, c, right - qs, qy)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 8)
    note = ["This receipt confirms the application was received.", "Admission is final only when the admissions office confirms it.",
            "Scan the QR code to see the latest version of this receipt."]
    ny = qy + qs - 4 * mm
    for line in note:
        c.drawString(x, ny, line)
        ny -= 4.5 * mm
    from app.core.clock import institute_now

    c.drawString(x, 12 * mm, f"Printed {institute_now().strftime('%d %b %Y, %I:%M %p')}")
    c.showPage()
    c.save()
    return buf.getvalue()


async def build_slip(db: AsyncSession, app: BotApplication) -> bytes:
    """The roll number slip: photo, roll number, the applicant, the program, the test and interview times and places."""
    from app.core import brand
    from app.core.storage import get_file_path

    from app.admission_bot.service import get_settings

    su = applicant.setup_of(await get_settings(db))
    slots = {x["id"]: x for x in (su.get("tests") or {}).get("slots") or []}
    docs = (await db.execute(select(BotDocument).where(BotDocument.application_id == app.id))).scalars().all()
    buf = io.BytesIO()
    w, h = A4
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Roll number slip {app.roll_no}")
    x, right = 18 * mm, w - 18 * mm
    y = brand.draw_header(c, x=x, y_top=h - 14 * mm, width=right - x, compact=False, logo_h=16 * mm) - 4 * mm
    c.setFillColor(BLUE)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(x, y, "ROLL NUMBER SLIP: ENTRY TEST / INTERVIEW")
    top = y - 5 * mm
    c.setStrokeColor(LINE)
    c.line(x, top, right, top)
    pw, ph = 35 * mm, 45 * mm
    px, py = right - pw, top - 4 * mm - ph
    c.rect(px, py, pw, ph)
    photo = applicant.first_doc_photo(list(docs))
    path = get_file_path(photo.storage_key) if photo else None
    if path:
        try:
            img = ImageReader(str(path))
            iw, ih = img.getSize()
            sc = min(pw / iw, ph / ih)
            c.drawImage(img, px + (pw - iw * sc) / 2, py + (ph - ih * sc) / 2, iw * sc, ih * sc, mask="auto")
        except Exception:  # noqa: BLE001
            path = None
    if not path:
        c.setFont("Helvetica", 8)
        c.setFillColor(MUTED)
        c.drawCentredString(px + pw / 2, py + ph / 2, "Paste photo")
    y = top - 12 * mm
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 9)
    c.drawString(x, y, "Roll number")
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 26)
    c.drawString(x, y - 10 * mm, app.roll_no or "—")
    y -= 20 * mm

    def row(label: str, value: str, bold: bool = False) -> None:
        nonlocal y
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 8.5)
        c.drawString(x, y, label)
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 10.5)
        c.drawString(x + 42 * mm, y, (value or "—")[:70])
        y -= 7 * mm

    row("Name", app.name, True)
    row("Father / guardian", str((app.answers or {}).get("guardian", "")))
    row("CNIC / B-form", app.cnic or str((app.answers or {}).get("cnic", "")))
    row("Program", app.program, True)
    row("Application", app.ref)
    y = min(y, py - 6 * mm)
    for kind, sid in (("Entry test", app.test_slot), ("Interview", app.interview_slot)):
        if sid in slots:
            y -= 2 * mm
            c.setFillColor(BLUE)
            c.setFont("Helvetica-Bold", 11)
            c.drawString(x, y, kind)
            c.setStrokeColor(LINE)
            c.line(x, y - 2 * mm, right, y - 2 * mm)
            y -= 8 * mm
            row("Date and time", P.slot_label({**slots[sid], "venue": ""}), True)
            row("Venue", slots[sid].get("venue") or "The admissions office will tell you")
    y -= 4 * mm
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(x, y, "Please note")
    c.setFont("Helvetica", 9.5)
    for line in ("• Bring this slip and your original CNIC / B-form. Without them you may not be allowed in.",
                 "• Arrive 30 minutes before the time. Mobile phones and calculators are not allowed in the test hall.",
                 "• Bring a blue or black pen, and your result cards for the interview."):
        y -= 6 * mm
        c.drawString(x, y, line)
    url = applicant.slip_url(app, absolute=True)
    qs = 28 * mm
    qr = QrCodeWidget(url)
    b = qr.getBounds()
    d = Drawing(qs, qs, transform=[qs / (b[2] - b[0]), 0, 0, qs / (b[3] - b[1]), 0, 0])
    d.add(qr)
    renderPDF.draw(d, c, right - qs, 16 * mm)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 8)
    c.drawString(x, 20 * mm, "Scan the QR code to check this slip is genuine and current.")
    c.showPage()
    c.save()
    return buf.getvalue()


# ------------------------------------------------------------------ the processing fee challan (paid at a bank counter)
CHALLAN_DAYS = 7                                         # due this many days after applying, unless the setup says otherwise


def challan_bank(su: dict) -> list[str]:
    """The account the challan is paid into: the admission bank account in the bot's setup, else the institute's
    (Settings -> Institute). Empty: no challan can be offered."""
    from app.core import brand

    b = (su.get("accounts") or {}).get("bank") or {}
    if (b.get("account") or b.get("iban") or "").strip():
        out = [x for x in ((b.get("bank") or "").strip(),
                           f"Account title: {b['title'].strip()}" if (b.get("title") or "").strip() else "",
                           f"Account no.: {b['account'].strip()}" if (b.get("account") or "").strip() else "",
                           f"IBAN: {b['iban'].strip()}" if (b.get("iban") or "").strip() else "") if x]
        return out
    return brand.bank_lines()


def challan_due(app: BotApplication, su: dict) -> date:
    days = su.get("challan_days")
    try:
        days = max(1, min(60, int(days))) if days not in (None, "") else CHALLAN_DAYS
    except (TypeError, ValueError):
        days = CHALLAN_DAYS
    from app.core.clock import _tz

    made = app.__dict__.get("created_at") or datetime.now(timezone.utc)
    return (made.astimezone(_tz()) if made.tzinfo else made).date() + timedelta(days=days)


async def build_challan(db: AsyncSession, app: BotApplication) -> bytes:
    """The application processing fee on the portal's usual fee challan (three copies: bank, institute, applicant), so
    any bank branch accepts it. The applicant's reference is the number on it; staff confirm the payment from the
    stamped copy the applicant sends in the chat, as for JazzCash and Easypaisa."""
    from app.admission_bot.service import get_settings
    from app.core.clock import institute_today
    from app.fees.challan_pdf import render_challan_pdf

    su = applicant.setup_of(await get_settings(db))
    answers = app.answers or {}
    guardian = next((str(v) for k, v in answers.items() if k in ("guardian", "father", "father_name") and v), "")
    paid = app.payment_status == "PAID"
    paid_on = None
    if paid:
        p = (await db.execute(select(BotPayment).where(BotPayment.application_id == app.id, BotPayment.status == "CONFIRMED")
                              .order_by(BotPayment.created_at.desc()))).scalars().first()
        paid_on = (p.decided_at or p.created_at).date() if p is not None and (p.decided_at or p.created_at) else None
    d = {"consumer_number": app.ref, "number_label": "Application reference",
         "payer": {"name": app.name, "guardian_name": guardian, "guardian_heading": "Father / guardian",
                   "identifier": "", "group": app.program or ""},
         "fee_name": "Admission processing fee", "installment_text": "Full payment",
         "footer_note": "Paid at the bank counter; the admissions office confirms it from your stamped copy.",
         "charged": float(app.fee_due or 0), "concession": 0, "payable": float(app.fee_due or 0),
         "due_date": challan_due(app, su), "status": "PAID" if paid else "UNPAID", "paid_on": paid_on,
         "generated_on": institute_today()}
    return render_challan_pdf(d, bank=challan_bank(su), how_to_pay=(
        "Pay at any branch of the bank below, into this account.", "Write the reference number on the slip. Keep your copy.",
        "Then send a photo of your stamped copy in the admissions chat."))
