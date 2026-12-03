"""Certificate of salary paid and income tax deducted in one tax year (1 July - 30 June), for the employee."""
from __future__ import annotations

import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.payroll.payslip_pdf import BLUE, INK, LINE, MUTED, _m


def render_tax_certificate_pdf(c: dict) -> bytes:
    from app.core import brand

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"Salary and tax certificate {c['tax_year']}", author=brand.name())
    base = getSampleStyleSheet()
    sub = ParagraphStyle("sub", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=10, textColor=BLUE, alignment=1, spaceAfter=10)
    body = ParagraphStyle("body", parent=base["Normal"], fontName="Helvetica", fontSize=9.5, textColor=INK, leading=14)
    small = ParagraphStyle("small", parent=base["Normal"], fontName="Helvetica", fontSize=8, textColor=MUTED, leading=11)
    story = brand.platypus_header(A4[0] - 36 * mm) + [Paragraph(f"SALARY AND INCOME TAX CERTIFICATE — TAX YEAR {c['tax_year']}", sub)]
    who = f"<b>{c['name']}</b> (employee code {c['employee_code']}" + (f", CNIC {c['cnic']}" if c.get("cnic") else "") + ")"
    story += [Paragraph(f"This is to certify that {who} was paid the salary below by {brand.name()} from {c['from']:%d %B %Y} to "
                        f"{c['to']:%d %B %Y}, and that the income tax shown was deducted from it.", body), Spacer(1, 8)]
    rows = [["Month", "Gross salary (Rs.)", "Income tax deducted (Rs.)", "Net paid (Rs.)"]]
    rows += [[m["label"], _m(m["gross"]), _m(m["tax"]), _m(m["net"])] for m in c["months"]] or [["No salary paid in this tax year.", "", "", ""]]
    rows.append(["Total", _m(c["total_gross"]), _m(c["total_tax"]), _m(sum(m["net"] for m in c["months"]))])
    t = Table(rows, colWidths=[52 * mm, 40 * mm, 46 * mm, 36 * mm], repeatRows=1)
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("BACKGROUND", (0, 0), (-1, 0), BLUE),
                           ("FONT", (0, 1), (-1, -1), "Helvetica", 9), ("TEXTCOLOR", (0, 1), (-1, -1), INK), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                           ("BOX", (0, 0), (-1, -1), 0.6, LINE), ("LINEBELOW", (0, 1), (-1, -2), 0.3, LINE), ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#eef2fb")),
                           ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story += [t, Spacer(1, 22),
              Paragraph("Authorised signature: ______________________________ &nbsp;&nbsp;&nbsp; Stamp:", body), Spacer(1, 10),
              Paragraph(f"Issued on {datetime.now():%d %B %Y}. Figures are from paid payrolls; tax shown is what was deducted from salary. "
                        "This certificate does not replace the tax deposited with FBR (CPR) records.", small)]
    doc.build(story)
    return buf.getvalue()
