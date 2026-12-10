"""Activity records for an inspection: the year summary (with CSV), the inspection PDF and the attachments ZIP.

The data is gathered here (async); the PDF and ZIP are made in a worker thread from plain dicts.
"""
from __future__ import annotations

import csv
import io
import re
import uuid
import zipfile
from datetime import date

from sqlalchemy import func, select

from app.activities.models import (Activity, ActivityCoordinator, ActivityFile, ActivityGuest, ActivityParticipant, ActivityPhoto,
                                   ActivityType)
from app.activities.service import STATUS_LABEL, ActivityService, may_see_all
from app.core.clock import institute_today
from app.core.exceptions import AuthorizationError, ValidationAppError

MONTHS = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"]
COUNTED = ("PLANNED", "HELD", "VERIFIED")          # the summary counts what happened or is about to (not drafts or proposals)
IN_PACK = ("HELD", "VERIFIED")                     # the inspection pack holds what was held
MAX_PACK = 300
MAX_ZIP_BYTES = 1024 * 1024 * 1024        # 1 GB on disk (written to a temporary file and streamed, never held in memory)


def current_year() -> int:
    t = institute_today()
    return t.year if t.month >= 7 else t.year - 1


def _year(year: str | int | None) -> int:
    if year in (None, ""):
        return current_year()
    if not re.match(r"^\d{4}$", str(year)):
        raise ValidationAppError("Choose a year.")
    return int(year)


def _label(y: int) -> str:
    return f"{y}–{str(y + 1)[2:]}"


def _safe(name: str, limit: int = 60) -> str:
    s = re.sub(r"[^A-Za-z0-9 ._()-]+", "", name or "").strip().replace(" ", "-")
    return (s or "file")[:limit]


# ====================================================================== year summary
async def year_summary(session, user, year=None) -> dict:
    if not may_see_all(user):
        raise AuthorizationError("You cannot see activity records.")
    svc = ActivityService(session)
    await svc.settle_dates()
    y = _year(year)
    rows = list((await session.execute(select(Activity).where(Activity.status.in_(COUNTED), Activity.start_date >= date(y, 7, 1),
                                                              Activity.start_date < date(y + 1, 7, 1)).order_by(Activity.start_date))).scalars())
    ev = await svc.evidence_for(rows)
    types = {t.id: t for t in await svc.types()}
    parts = dict((await session.execute(select(ActivityParticipant.activity_id, func.count()).where(
        ActivityParticipant.activity_id.in_([a.id for a in rows] or [uuid.uuid4()])).group_by(ActivityParticipant.activity_id))).all())

    def students(a):
        return a.students_count if a.students_count is not None else parts.get(a.id, 0)

    by_type: dict = {}
    by_dept: dict = {}
    months = [0] * 12
    for a in rows:
        t = types.get(a.type_id)
        r = by_type.setdefault(a.type_id, {"type": t.name if t else "—", "sort": t.sort if t else 999, "activities": 0, "held": 0, "verified": 0,
                                           "complete": 0, "students": 0, "spent": 0.0})
        r["activities"] += 1
        r["held"] += a.status in IN_PACK
        r["verified"] += a.status == "VERIFIED"
        r["complete"] += a.status in IN_PACK and ev[a.id]["complete"]
        r["students"] += students(a) or 0
        r["spent"] += float(a.spent or 0)
        d = by_dept.setdefault(a.department or "Whole institute", {"department": a.department or "Whole institute", "activities": 0, "students": 0})
        d["activities"] += 1
        d["students"] += students(a) or 0
        months[(a.start_date.month - 7) % 12] += 1
    type_rows = sorted(by_type.values(), key=lambda r: (r["sort"], r["type"]))
    for r in type_rows:
        r.pop("sort")
        r["spent"] = round(r["spent"], 2)
    held = [a for a in rows if a.status in IN_PACK]
    return {"year": y, "year_label": _label(y), "generated_on": institute_today(),
            "totals": {"activities": len(rows), "held": len(held), "verified": sum(1 for a in rows if a.status == "VERIFIED"),
                       "planned": sum(1 for a in rows if a.status == "PLANNED"),
                       "missing": sum(1 for a in held if not ev[a.id]["complete"]),
                       "students": sum(students(a) or 0 for a in rows), "spent": round(sum(float(a.spent or 0) for a in rows), 2),
                       "off_campus": sum(1 for a in rows if a.off_campus)},
            "by_type": type_rows, "by_department": sorted(by_dept.values(), key=lambda d: -d["activities"]),
            "by_month": [{"month": m, "activities": n} for m, n in zip(MONTHS, months)]}


def summary_csv(s: dict) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([f"Activity records {s['year_label']}"])
    w.writerow(["Type", "Activities", "Held", "Verified", "Evidence complete", "Students", "Spent (Rs.)"])
    for r in s["by_type"]:
        w.writerow([r["type"], r["activities"], r["held"], r["verified"], r["complete"], r["students"], r["spent"]])
    t = s["totals"]
    w.writerow(["Total", t["activities"], t["held"], t["verified"], t["held"] - t["missing"], t["students"], t["spent"]])
    w.writerow([])
    w.writerow(["Department", "Activities", "Students"])
    for d in s["by_department"]:
        w.writerow([d["department"], d["activities"], d["students"]])
    w.writerow([])
    w.writerow(["Month", "Activities"])
    for m in s["by_month"]:
        w.writerow([m["month"], m["activities"]])
    return out.getvalue()


# ====================================================================== the inspection pack
async def gather(session, user, *, year=None, type_id: uuid.UUID | None = None, department: str | None = None, verified_only: bool = False,
                 ids: list[uuid.UUID] | None = None, photos_each: int = 4) -> dict:
    """Everything the PDF and ZIP need, as plain data (file paths, not file contents)."""
    from app.core.storage import get_file_path
    from app.employees.models import Employee

    if not may_see_all(user):
        raise AuthorizationError("You cannot see activity records.")
    svc = ActivityService(session)
    await svc.settle_dates()
    stmt = select(Activity).order_by(Activity.start_date, Activity.number)
    if ids:
        stmt = stmt.where(Activity.id.in_(ids[:MAX_PACK]), Activity.status != "ARCHIVED")
        y = None
    else:
        y = _year(year)
        stmt = stmt.where(Activity.status.in_(("VERIFIED",) if verified_only else IN_PACK),
                          Activity.start_date >= date(y, 7, 1), Activity.start_date < date(y + 1, 7, 1))
        if type_id:
            stmt = stmt.where(Activity.type_id == type_id)
        if department:
            stmt = stmt.where(Activity.department == department)
    rows = list((await session.execute(stmt.limit(MAX_PACK))).scalars())
    ids_ = [a.id for a in rows] or [uuid.uuid4()]
    ev = await svc.evidence_for(rows)
    labels = await svc.labels()
    types = {t.id: t.name for t in (await session.execute(select(ActivityType))).scalars()}
    coords: dict = {}
    for aid, f, l_ in (await session.execute(select(ActivityCoordinator.activity_id, Employee.first_name, Employee.last_name)
                                             .join(Employee, Employee.id == ActivityCoordinator.employee_id)
                                             .where(ActivityCoordinator.activity_id.in_(ids_)))).all():
        coords.setdefault(aid, []).append(f"{f} {l_ or ''}".strip())
    guests: dict = {}
    for g in (await session.execute(select(ActivityGuest).where(ActivityGuest.activity_id.in_(ids_)))).scalars():
        guests.setdefault(g.activity_id, []).append(", ".join(x for x in (g.name, g.designation, g.organisation) if x))
    photos: dict = {}
    for p in (await session.execute(select(ActivityPhoto).where(ActivityPhoto.activity_id.in_(ids_))
                                    .order_by(ActivityPhoto.is_cover.desc(), ActivityPhoto.created_at))).scalars():
        photos.setdefault(p.activity_id, []).append({"path": str(get_file_path(p.storage_key) or ""), "caption": p.caption,
                                                     "type": p.content_type})
    files: dict = {}
    for f in (await session.execute(select(ActivityFile).where(ActivityFile.activity_id.in_(ids_)).order_by(ActivityFile.created_at))).scalars():
        files.setdefault(f.activity_id, []).append({"path": str(get_file_path(f.storage_key) or ""), "name": f.file_name,
                                                    "kind": labels.get(f.kind, f.kind), "size": f.size})
    parts = dict((await session.execute(select(ActivityParticipant.activity_id, func.count()).where(ActivityParticipant.activity_id.in_(ids_))
                                        .group_by(ActivityParticipant.activity_id))).all())
    items = []
    for a in rows:
        ph = photos.get(a.id, [])
        items.append({"number": a.number, "title": a.title, "type": types.get(a.type_id, "—"), "status": STATUS_LABEL[a.status],
                      "start_date": a.start_date, "end_date": a.end_date, "venue": a.venue, "off_campus": a.off_campus,
                      "department": a.department, "about": a.about, "report": a.report,
                      "students": a.students_count if a.students_count is not None else parts.get(a.id, 0),
                      "staff": a.staff_count, "guests_count": a.guests_count, "coordinators": coords.get(a.id, []), "guests": guests.get(a.id, []),
                      "evidence": ev[a.id], "photos_total": len(ph), "photos": ph[:max(0, photos_each)], "all_photos": ph,
                      "files": files.get(a.id, []), "spent": float(a.spent) if a.spent is not None else None})
    scope = []
    if y is not None:
        scope.append(_label(y))
        if type_id:
            scope.append(types.get(type_id, ""))
        if department:
            scope.append(department)
        if verified_only:
            scope.append("verified only")
    else:
        scope.append(f"{len(items)} chosen activit{'y' if len(items) == 1 else 'ies'}")
    return {"items": items, "scope": " · ".join(s for s in scope if s), "generated_on": institute_today(),
            "year_label": _label(y) if y is not None else None}


def render_pdf(pack: dict) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.graphics.charts.barcharts import HorizontalBarChart
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.core import brand

    ink, muted, line = colors.HexColor("#0f1b3d"), colors.HexColor("#5b6785"), colors.HexColor("#d5dbe8")
    accent, warn, good = colors.HexColor(brand.color()), colors.HexColor("#c2410c"), colors.HexColor("#15803d")
    buf = io.BytesIO()
    width = A4[0] - 30 * mm
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
                            title="Activity records", author=brand.name())
    base = getSampleStyleSheet()
    sub = ParagraphStyle("sub", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=12, textColor=accent, alignment=1, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=12, textColor=ink, spaceBefore=4, spaceAfter=3)
    h3 = ParagraphStyle("h3", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=9, textColor=accent, spaceBefore=6, spaceAfter=2)
    body = ParagraphStyle("body", parent=base["Normal"], fontName="Helvetica", fontSize=8.8, textColor=ink, leading=12)
    small = ParagraphStyle("small", parent=base["Normal"], fontName="Helvetica", fontSize=7.8, textColor=muted, leading=10)
    cell = ParagraphStyle("cell", parent=base["Normal"], fontName="Helvetica", fontSize=7.6, textColor=ink, leading=9.6)
    items = pack["items"]

    def para(text, style=body):
        return Paragraph(escape(text or "").replace("\n", "<br/>"), style)

    def span(a):
        return f"{a['start_date']:%d %b %Y}" if a["start_date"] == a["end_date"] else f"{a['start_date']:%d %b} – {a['end_date']:%d %b %Y}"

    story = brand.platypus_header(width) + [Spacer(1, 4), Paragraph("ACTIVITY RECORDS", sub),
                                            Paragraph(escape(pack["scope"]), ParagraphStyle("c", parent=small, alignment=1)), Spacer(1, 8)]
    if not items:
        story.append(para("No held or verified activities match.", body))
    else:
        held = len(items)
        complete = sum(1 for a in items if a["evidence"]["complete"])
        students = sum(a["students"] or 0 for a in items)
        photos = sum(a["photos_total"] for a in items)
        k = Table([[Paragraph(f"<font size=7 color='#5b6785'>{t}</font><br/><b>{v}</b>", cell) for t, v in
                    (("ACTIVITIES", held), ("EVIDENCE COMPLETE", f"{complete} of {held}"), ("STUDENTS REACHED", f"{students:,}"), ("PHOTOS", photos))]],
                  colWidths=[width / 4] * 4)
        k.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, line), ("INNERGRID", (0, 0), (-1, -1), 0.6, line),
                               ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f6f8fc")), ("TOPPADDING", (0, 0), (-1, -1), 5),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        story += [k, Spacer(1, 8)]
        counts: dict = {}
        for a in items:
            counts[a["type"]] = counts.get(a["type"], 0) + 1
        names = sorted(counts, key=lambda n: -counts[n])[:12]
        h = max(40, 13 * len(names) + 26)
        d = Drawing(width, h)
        ch = HorizontalBarChart()
        ch.x, ch.y, ch.width, ch.height = 48 * mm, 14, width - 48 * mm - 10 * mm, h - 22
        ch.data = [[counts[n] for n in names]]
        ch.categoryAxis.categoryNames = [n[:36] for n in names]
        ch.categoryAxis.labels.fontSize, ch.categoryAxis.labels.fontName, ch.categoryAxis.labels.boxAnchor = 7, "Helvetica", "e"
        ch.categoryAxis.reverseDirection = 1
        ch.valueAxis.valueMin = 0
        ch.valueAxis.valueMax = max(counts.values()) + 1
        ch.valueAxis.valueStep = max(1, (max(counts.values()) + 1) // 5)
        ch.valueAxis.labels.fontSize = 7
        ch.bars[0].fillColor = accent
        ch.bars[0].strokeColor = None
        ch.barLabelFormat = "%d"
        ch.barLabels.fontSize, ch.barLabels.boxAnchor, ch.barLabels.dx = 7, "w", 3
        d.add(ch)
        story += [KeepTogether([Paragraph("Activities by type", h3), d]), Spacer(1, 6), Paragraph("Index", h3)]
        head = ["No.", "Activity", "Type", "Date", "Students", "Evidence"]
        data = [head] + [[a["number"], Paragraph(escape(a["title"]), cell), Paragraph(escape(a["type"]), cell), span(a), str(a["students"] or 0),
                          "Complete" if a["evidence"]["complete"] else f"{a['evidence']['done']} of {a['evidence']['total']}"] for a in items]
        t = Table(data, colWidths=[24 * mm, width - 24 * mm - 34 * mm - 34 * mm - 16 * mm - 20 * mm, 34 * mm, 34 * mm, 16 * mm, 20 * mm], repeatRows=1)
        style = [("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.3), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("BACKGROUND", (0, 0), (-1, 0), accent),
                 ("FONT", (0, 1), (-1, -1), "Helvetica", 7.6), ("TEXTCOLOR", (0, 1), (-1, -1), ink), ("ALIGN", (4, 0), (4, -1), "RIGHT"),
                 ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (0, 0), (-1, -1), 0.6, line), ("LINEBELOW", (0, 1), (-1, -1), 0.3, line),
                 ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]
        for i, a in enumerate(items, start=1):
            style.append(("TEXTCOLOR", (5, i), (5, i), good if a["evidence"]["complete"] else warn))
        t.setStyle(TableStyle(style))
        story.append(t)

    def photo(p, w, h):
        try:
            img = Image(_small(p["path"]))
            iw, ih = img.imageWidth, img.imageHeight
            scale = min(w / iw, h / ih)
            img.drawWidth, img.drawHeight = iw * scale, ih * scale
            return img
        except Exception:  # noqa: BLE001 - a missing or unreadable photo leaves a gap, not a broken pack
            return Paragraph("(photo not found)", small)

    for a in items:
        story.append(PageBreak())
        story += [Paragraph(f"<font color='#5b6785' size=8>{escape(a['number'])} · {escape(a['type'])} · {escape(a['status'])}</font>", body),
                  Paragraph(escape(a["title"]), h2)]
        facts = [("Date", span(a)), ("Venue", (a["venue"] or "—") + (" (off campus)" if a["off_campus"] else "")),
                 ("Department", a["department"] or "Whole institute"), ("Coordinators", ", ".join(a["coordinators"]) or "—"),
                 ("Participation", f"{a['students'] or 0} students" + (f", {a['staff']} staff" if a["staff"] else "")
                  + (f", {a['guests_count']} guests" if a["guests_count"] else ""))]
        if a["guests"]:
            facts.append(("Guests", "; ".join(a["guests"])))
        if a["spent"] is not None:
            facts.append(("Spent", f"Rs. {a['spent']:,.0f}"))
        ft = Table([[Paragraph(f"<b>{k}</b>", cell), Paragraph(escape(v), cell)] for k, v in facts], colWidths=[30 * mm, width - 30 * mm])
        ft.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, line),
                                ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        story.append(ft)
        if a["about"]:
            story += [Paragraph("About", h3), para(a["about"])]
        if a["report"]:
            story += [Paragraph("Report", h3), para(a["report"])]
        ev = a["evidence"]
        marks = " &nbsp; ".join(f"<font color='#15803d'>\u2022 {escape(i['label'])}</font>" if i["done"]
                                else f"<font color='#c2410c'>\u2022 {escape(i['label'])} <b>(missing)</b></font>" for i in ev["items"])
        story += [Paragraph("Evidence", h3), Paragraph(marks or "—", cell)]
        if a["files"]:
            story.append(Paragraph("Files: " + escape("; ".join(f"{f['kind']}: {f['name']}" for f in a["files"])) + " (in the attachments ZIP)", small))
        if a["photos"]:
            pw = (width - 4 * mm) / 2
            cells = []
            for p in a["photos"]:
                parts = [photo(p, pw, 62 * mm)]
                if p["caption"]:
                    parts.append(Paragraph(escape(p["caption"]), ParagraphStyle("cap", parent=small, alignment=1)))
                cells.append(parts)
            if len(cells) % 2:
                cells.append("")
            grid = Table([cells[i:i + 2] for i in range(0, len(cells), 2)], colWidths=[pw + 2 * mm] * 2)
            grid.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                                      ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
            story += [Paragraph("Photos" + (f" ({len(a['photos'])} of {a['photos_total']})" if a["photos_total"] > len(a["photos"]) else ""), h3), grid]

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.3)
        canvas.setFillColor(muted)
        canvas.drawString(15 * mm, 9 * mm, f"Made on {pack['generated_on']:%d %b %Y} from the activity records in the portal.")
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


def _small(path: str, longest: int = 1000):
    """A photo for the PDF, at most 1,000 px and JPEG: a pack of hundreds of photos stays a size one can email or print."""
    from PIL import Image as PILImage

    with PILImage.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((longest, longest))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=72, optimize=True)
    out.seek(0)
    return out


def render_zip(pack: dict, pdf: bytes, target) -> None:
    """Into the file `target`: the PDF, then one folder per activity with its files and every photo.
    Files missing on disk are listed in MISSING.txt."""
    from pathlib import Path

    missing, total = [], 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("activity-records.pdf", pdf)
        for a in pack["items"]:
            folder = f"{_safe(a['number'], 20)}_{_safe(a['title'], 50)}"
            used: set = set()

            def add(path: str, name: str, *, store: bool) -> None:
                nonlocal total
                p = Path(path) if path else None
                if not p or not p.is_file():
                    missing.append(f"{a['number']}: {name}")
                    return
                total += p.stat().st_size
                if total > MAX_ZIP_BYTES:
                    raise ValidationAppError("The attachments are too large for one ZIP. Choose fewer activities (a type or a department).")
                stem, dot, ext = name.rpartition(".")
                base, n = name, 1
                while base.lower() in used:
                    n += 1
                    base = f"{stem or name}-{n}{dot}{ext}" if dot else f"{name}-{n}"
                used.add(base.lower())
                z.write(p, f"{folder}/{base}", compress_type=zipfile.ZIP_STORED if store else zipfile.ZIP_DEFLATED)

            for f in a["files"]:
                add(f["path"], f"{_safe(f['kind'], 30)}_{_safe(f['name'], 80)}", store=False)
            for i, p in enumerate(a["all_photos"], start=1):
                ext = "png" if "png" in (p["type"] or "") else ("webp" if "webp" in (p["type"] or "") else "jpg")
                add(p["path"], f"photo-{i:02d}.{ext}", store=True)
        if missing:
            z.writestr("MISSING.txt", "These files are listed in the records but were not found on the server:\n" + "\n".join(missing) + "\n")
