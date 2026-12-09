"""Academic summary: for the chosen academic term(s), from their start to today --
  * teachers   -- each teacher's classes held, marked on time, marked late (after the marking window) and still not
                  marked; and, for courses whose term has ended, the results still to do (marks not fully entered,
                  sheet not submitted, waiting for approval, approved but not published)
  * classes    -- each class (section) average attendance, lowest first
  * trend      -- the institute's attendance week by week
  * programs   -- average attendance per program and semester (from the students' own program and semester)
  * at risk    -- students below the minimum attendance in a class
Read-only and worked out fresh with grouped queries. Attendance follows the same rules as everywhere else: cancelled
classes never count, approved leave counts neither for nor against a student. A combined class (sections of several
batches taught together) counts once for its teacher. A class covered by a substitute counts for the substitute.
"""
from __future__ import annotations

import io
import uuid
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import institute_now
from app.core.exceptions import ValidationAppError

ATTENDANCE_MIN = 75.0
MAX_TERMS = 20


def _pct(part, whole) -> float | None:
    return round(100.0 * part / whole, 1) if whole else None


def parse_terms(raw: str | None) -> list[str]:
    terms = [t.strip() for t in (raw or "").split("||") if t.strip()]
    if not terms:
        raise ValidationAppError("Choose at least one academic term.")
    if len(terms) > MAX_TERMS:
        raise ValidationAppError(f"Choose at most {MAX_TERMS} terms at a time.")
    return list(dict.fromkeys(terms))


class AcademicSummary:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def terms(self) -> list[dict]:
        """Terms to choose from: registered terms (open ones first), then labels only used on courses."""
        from app.academics.models import CourseOffering
        from app.academics.terms import AcademicTerm, TermStatus

        reg = (await self.session.execute(select(AcademicTerm))).scalars().all()
        out = [{"label": t.label, "open": t.status == TermStatus.OPEN, "start": t.start_date, "end": t.end_date} for t in reg]
        known = {t.label for t in reg}
        for (label,) in (await self.session.execute(select(CourseOffering.term_label).distinct())).all():
            if label and label not in known:
                out.append({"label": label, "open": False, "start": None, "end": None})
        out.sort(key=lambda t: (not t["open"], -(t["start"] or date.min).toordinal(), t["label"]))
        return out

    async def build(self, terms: list[str]) -> dict:
        from app.academics.models import Course, CourseOffering
        from app.employees.models import Employee

        now = institute_now().replace(tzinfo=None)
        today = now.date()
        offerings = (await self.session.execute(select(CourseOffering, Course).join(Course, Course.id == CourseOffering.course_id)
                                                .where(CourseOffering.term_label.in_(terms)))).all()
        info = {o.id: (o, c) for o, c in offerings}
        teacher_ids = {o.assigned_teacher_id for o, _c in offerings if o.assigned_teacher_id}
        starts = [o.term_start_date for o, _c in offerings if o.term_start_date]
        report = {"terms": terms, "from_date": min(starts) if starts else None, "to_date": today, "generated_on": today,
                  "courses": len(offerings), "minimum": ATTENDANCE_MIN}
        if not offerings:
            return {**report, "kpis": self._kpis([], [], [], {}), "teachers": [], "classes": [], "trend": [], "programs": [], "at_risk": [], "results": []}

        held = await self._held(info, now)
        covers = held.pop("_covers")
        teacher_ids |= set(covers.values())
        names = {e.id: f"{e.first_name} {e.last_name}".strip() for e in (await self.session.execute(
            select(Employee).where(Employee.id.in_(teacher_ids or {uuid.uuid4()})))).scalars()}
        att = await self._attendance(list(info), today)
        results = await self._results(info, today, names)
        teachers = self._teachers(held["sessions"], results, names)
        classes = []
        for oid, (o, c) in info.items():
            a = att["by_offering"].get(oid, {})
            classes.append({"course": f"{c.code} — {c.title}", "code": c.code, "term": o.term_label, "section": o.section_label,
                            "teacher": names.get(o.assigned_teacher_id, "No teacher"), "held": held["per_offering"].get(oid, 0),
                            "average": _pct(a.get("present", 0), a.get("counted", 0)), "below": att["below"].get(oid, 0),
                            "students": a.get("students", 0)})
        classes.sort(key=lambda r: (r["average"] if r["average"] is not None else 101, r["code"], r["section"]))
        return {**report, "kpis": self._kpis(held["sessions"], classes, att["at_risk"], att), "teachers": teachers, "classes": classes,
                "trend": att["trend"], "programs": att["programs"], "at_risk": att["at_risk"], "results": results}

    # ------------------------------------------------------------------ classes held and marked
    async def _held(self, info: dict, now: datetime) -> dict:
        """Every class of these courses that has ended by now (not cancelled), with who should have marked it and when."""
        from app.academics.models import ClassSession, ClassSessionStatus
        from app.attendance.window import closes
        from app.teaching.models import ClassCover
        from app.teaching.service import to_local

        rows = (await self.session.execute(select(ClassSession).where(
            ClassSession.course_offering_id.in_(list(info)), ClassSession.status != ClassSessionStatus.CANCELLED,
            ClassSession.session_date <= now.date()))).scalars().all()
        rows = [cs for cs in rows if datetime.combine(cs.session_date, cs.end_time) <= now]
        covers = {cs_id: emp for cs_id, emp in (await self.session.execute(select(ClassCover.class_session_id, ClassCover.substitute_employee_id).where(
            ClassCover.class_session_id.in_([cs.id for cs in rows] or [uuid.uuid4()]), ClassCover.status == "ACTIVE"))).all()}
        sessions, per_offering, seen = [], {}, set()
        for cs in rows:
            o, c = info[cs.course_offering_id]
            per_offering[o.id] = per_offering.get(o.id, 0) + 1
            key = (o.combined_group_id or o.id, cs.session_date, cs.start_time)      # a combined class is one class
            if key in seen:
                continue
            seen.add(key)
            shut = closes(cs)
            taken = to_local(cs.attendance_taken_at).replace(tzinfo=None) if cs.attendance_taken_at else None
            state = "ON_TIME" if taken and taken <= shut else "LATE" if taken else ("UNMARKED" if shut < now else "OPEN")
            sessions.append({"teacher": covers.get(cs.id, o.assigned_teacher_id), "offering": o.id, "date": cs.session_date, "state": state,
                             "course": f"{c.code} {o.section_label}"})
        return {"sessions": sessions, "per_offering": per_offering, "_covers": covers}

    # ------------------------------------------------------------------ attendance
    async def _attendance(self, offering_ids: list, today: date) -> dict:
        from app.academics.models import ClassSession, ClassSessionStatus
        from app.attendance.models import AttendanceRecord, AttendanceStatus
        from app.programs.models import Program
        from app.students.models import Student

        present = func.count().filter(AttendanceRecord.status == AttendanceStatus.PRESENT)
        leave = func.count().filter(AttendanceRecord.status == AttendanceStatus.LEAVE)
        base = (select().select_from(AttendanceRecord).join(ClassSession, ClassSession.id == AttendanceRecord.class_session_id)
                .where(ClassSession.course_offering_id.in_(offering_ids), ClassSession.status != ClassSessionStatus.CANCELLED,
                       ClassSession.session_date <= today))
        per_student = (await self.session.execute(base.add_columns(
            ClassSession.course_offering_id, AttendanceRecord.student_id, present, leave, func.count())
            .group_by(ClassSession.course_offering_id, AttendanceRecord.student_id))).all()
        by_offering, below, risky = {}, {}, []
        for oid, sid, p, lv, n in per_student:
            counted = n - lv
            b = by_offering.setdefault(oid, {"present": 0, "counted": 0, "students": 0})
            b["present"] += p
            b["counted"] += counted
            b["students"] += 1
            pct = _pct(p, counted)
            if pct is not None and pct < ATTENDANCE_MIN:
                below[oid] = below.get(oid, 0) + 1
                risky.append((oid, sid, pct, counted - p, counted))
        all_p = sum(b["present"] for b in by_offering.values())
        all_c = sum(b["counted"] for b in by_offering.values())

        week = func.date_trunc("week", ClassSession.session_date)
        trend = [{"week": w.date() if hasattr(w, "date") else w, "average": _pct(p, n - lv), "classes": k}
                 for w, p, lv, n, k in (await self.session.execute(base.add_columns(week, present, leave, func.count(), func.count(func.distinct(ClassSession.id)))
                                                                   .group_by(week).order_by(week))).all()]

        progs = (await self.session.execute(base.join(Student, Student.id == AttendanceRecord.student_id)
                                            .outerjoin(Program, Program.id == Student.program_id)
                                            .add_columns(Program.code, Program.name, Student.current_semester, present, leave, func.count(),
                                                         func.count(func.distinct(Student.id)))
                                            .group_by(Program.code, Program.name, Student.current_semester))).all()
        programs = [{"program": code or "No program", "name": name or "No program", "semester": sem, "average": _pct(p, n - lv), "students": k}
                    for code, name, sem, p, lv, n, k in progs]
        programs.sort(key=lambda r: (r["program"], r["semester"] or 0))

        at_risk = []
        if risky:
            from app.academics.models import Course, CourseOffering

            studs = {s.id: s for s in (await self.session.execute(select(Student).where(Student.id.in_({r[1] for r in risky})))).scalars()}
            offs = {o.id: (o, c) for o, c in (await self.session.execute(select(CourseOffering, Course).join(Course, Course.id == CourseOffering.course_id)
                                                                             .where(CourseOffering.id.in_({r[0] for r in risky})))).all()}
            for oid, sid, pct, missed, counted in risky:
                st, (o, c) = studs[sid], offs[oid]
                at_risk.append({"name": f"{st.first_name} {st.last_name}".strip(), "roll_number": st.roll_number, "course": c.code,
                                "section": o.section_label, "term": o.term_label, "percentage": pct, "missed": missed, "classes": counted})
            at_risk.sort(key=lambda r: (r["percentage"], r["course"], r["name"]))
        return {"by_offering": by_offering, "below": below, "at_risk": at_risk, "trend": trend, "programs": programs,
                "average": _pct(all_p, all_c)}

    # ------------------------------------------------------------------ results
    async def _results(self, info: dict, today: date, names: dict) -> list[dict]:
        """For courses whose term has ended: how far each one's result has got."""
        from app.academics.models import Enrollment, EnrollmentStatus, OfferingAssessment, ResultSheet, StudentMark

        due = [oid for oid, (o, _c) in info.items() if o.term_end_date and o.term_end_date <= today]
        if not due:
            return []
        students = dict((await self.session.execute(select(Enrollment.course_offering_id, func.count()).where(
            Enrollment.course_offering_id.in_(due), Enrollment.status.in_([EnrollmentStatus.ENROLLED, EnrollmentStatus.COMPLETED]))
            .group_by(Enrollment.course_offering_id))).all())
        assessments = dict((await self.session.execute(select(OfferingAssessment.course_offering_id, func.count()).where(
            OfferingAssessment.course_offering_id.in_(due)).group_by(OfferingAssessment.course_offering_id))).all())
        entered = dict((await self.session.execute(select(Enrollment.course_offering_id, func.count(StudentMark.id))
                                                   .join(StudentMark, StudentMark.enrollment_id == Enrollment.id)
                                                   .where(Enrollment.course_offering_id.in_(due),
                                                          Enrollment.status.in_([EnrollmentStatus.ENROLLED, EnrollmentStatus.COMPLETED]))
                                                   .group_by(Enrollment.course_offering_id))).all())
        sheets = {s.course_offering_id: s.status.value for s in (await self.session.execute(
            select(ResultSheet).where(ResultSheet.course_offering_id.in_(due)))).scalars()}
        out = []
        for oid in due:
            o, c = info[oid]
            n = students.get(oid, 0)
            if not n:
                continue
            expected = n * assessments.get(oid, 0)
            got = entered.get(oid, 0)
            sheet = sheets.get(oid, "DRAFT")
            if sheet == "PUBLISHED":
                stage, who = "Published", None
            elif sheet == "APPROVED":
                stage, who = "Approved, not published", "office"
            elif sheet == "SUBMITTED":
                stage, who = "Waiting for approval", "office"
            elif not expected or got < expected:
                stage, who = "Marks not fully entered", "teacher"
            else:
                stage, who = "Marks entered, sheet not submitted" if sheet != "RETURNED" else "Returned to the teacher", "teacher"
            out.append({"course": f"{c.code} — {c.title}", "code": c.code, "section": o.section_label, "term": o.term_label,
                        "teacher_id": o.assigned_teacher_id, "teacher": names.get(o.assigned_teacher_id, "No teacher"), "students": n,
                        "marks_entered": _pct(min(got, expected), expected) if expected else 0.0, "stage": stage, "waiting_on": who})
        order = {"Marks not fully entered": 0, "Returned to the teacher": 1, "Marks entered, sheet not submitted": 2, "Waiting for approval": 3,
                 "Approved, not published": 4, "Published": 5}
        out.sort(key=lambda r: (order[r["stage"]], r["teacher"], r["code"]))
        return out

    # ------------------------------------------------------------------ teachers
    def _teachers(self, sessions: list, results: list, names: dict) -> list[dict]:
        per: dict = {}
        for s in sessions:
            if s["state"] == "OPEN":
                continue
            t = per.setdefault(s["teacher"], {"held": 0, "on_time": 0, "late": 0, "unmarked": 0, "unmarked_list": [], "results_due": 0, "results_pending": 0,
                                              "office_pending": 0})
            t["held"] += 1
            t[{"ON_TIME": "on_time", "LATE": "late", "UNMARKED": "unmarked"}[s["state"]]] += 1
            if s["state"] == "UNMARKED":
                t["unmarked_list"].append(f"{s['course']} {s['date']:%d %b}")
        for r in results:
            t = per.setdefault(r["teacher_id"], {"held": 0, "on_time": 0, "late": 0, "unmarked": 0, "unmarked_list": [], "results_due": 0,
                                                 "results_pending": 0, "office_pending": 0})
            t["results_due"] += 1
            if r["waiting_on"] == "teacher":
                t["results_pending"] += 1
            elif r["waiting_on"] == "office":
                t["office_pending"] += 1
        out = []
        for tid, t in per.items():
            out.append({"teacher": names.get(tid, "No teacher") if tid else "No teacher", "held": t["held"], "on_time": t["on_time"], "late": t["late"],
                        "unmarked": t["unmarked"], "marked_on_time": _pct(t["on_time"], t["held"]), "unmarked_classes": t["unmarked_list"][:12],
                        "results_due": t["results_due"], "results_pending": t["results_pending"], "office_pending": t["office_pending"]})
        out.sort(key=lambda r: (-(r["unmarked"] + r["results_pending"]), -r["late"], r["teacher"]))
        return out

    def _kpis(self, sessions, classes, at_risk, att) -> dict:
        done = [s for s in sessions if s["state"] != "OPEN"]
        return {"classes_held": len(done), "unmarked": sum(1 for s in done if s["state"] == "UNMARKED"),
                "late": sum(1 for s in done if s["state"] == "LATE"), "marked_on_time": _pct(sum(1 for s in done if s["state"] == "ON_TIME"), len(done)),
                "average": att.get("average") if att else None, "at_risk": len(at_risk),
                "classes_below": sum(1 for c in classes if c["average"] is not None and c["average"] < ATTENDANCE_MIN)}


# ====================================================================== PDF
def render_pdf(r: dict) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
    from reportlab.graphics.charts.lineplots import LinePlot
    from reportlab.graphics.shapes import Drawing, Line, String
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from app.core import brand

    ink, muted, line = colors.HexColor("#0f1b3d"), colors.HexColor("#5b6785"), colors.HexColor("#d5dbe8")
    accent, warn, good = colors.HexColor(brand.color()), colors.HexColor("#c2410c"), colors.HexColor("#15803d")
    buf = io.BytesIO()
    width = A4[0] - 30 * mm
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
                            title="Academic summary", author=brand.name())
    base = getSampleStyleSheet()
    sub = ParagraphStyle("sub", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=11, textColor=accent, alignment=1, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=base["Normal"], fontName="Helvetica-Bold", fontSize=11.5, textColor=ink, spaceBefore=10, spaceAfter=4)
    small = ParagraphStyle("small", parent=base["Normal"], fontName="Helvetica", fontSize=8, textColor=muted, leading=10.5)
    cell = ParagraphStyle("cell", parent=base["Normal"], fontName="Helvetica", fontSize=7.6, textColor=ink, leading=9.6)
    p = lambda v: "—" if v is None else f"{v:g}%"  # noqa: E731

    span = f"{r['from_date']:%d %b %Y} to {r['to_date']:%d %b %Y}" if r.get("from_date") else f"up to {r['to_date']:%d %b %Y}"
    story = brand.platypus_header(width) + [Paragraph("ACADEMIC SUMMARY", sub),
                                            Paragraph(escape(f"{', '.join(r['terms'])} · {span}"), ParagraphStyle("c", parent=small, alignment=1)), Spacer(1, 6)]

    def kpis(items):
        t = Table([[Paragraph(f"<font size=7 color='#5b6785'>{k.upper()}</font><br/><b>{escape(v)}</b>", cell) for k, v in items]],
                  colWidths=[width / len(items)] * len(items))
        t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, line), ("INNERGRID", (0, 0), (-1, -1), 0.6, line),
                               ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#f6f8fc")), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
        return t

    def grid(head, rows, widths, right_from=1, flag_col=None):
        data = [head] + [[Paragraph(escape(str(v)), cell) if i < right_from else str(v) for i, v in enumerate(row)] for row in rows]
        t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
        style = [("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.3), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("BACKGROUND", (0, 0), (-1, 0), accent),
                 ("FONT", (0, 1), (-1, -1), "Helvetica", 7.6), ("TEXTCOLOR", (0, 1), (-1, -1), ink), ("ALIGN", (right_from, 0), (-1, -1), "RIGHT"),
                 ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOX", (0, 0), (-1, -1), 0.6, line), ("LINEBELOW", (0, 1), (-1, -1), 0.3, line),
                 ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]
        if flag_col is not None:
            for i, row in enumerate(rows, start=1):
                if row[flag_col] not in (0, "0", "—"):
                    style.append(("TEXTCOLOR", (flag_col, i), (flag_col, i), warn))
                    style.append(("FONT", (flag_col, i), (flag_col, i), "Helvetica-Bold", 7.6))
        t.setStyle(TableStyle(style))
        return t

    def hbars(labels, values, title, *, limit_line=None, max_value=100, suffix="%", color=accent):
        n = len(labels)
        h = max(40, 13 * n + 26)
        d = Drawing(width, h)
        ch = HorizontalBarChart()
        ch.x, ch.y, ch.width, ch.height = 62 * mm, 14, width - 62 * mm - 12 * mm, h - 26
        ch.data = [[v or 0 for v in values]]
        ch.categoryAxis.categoryNames = [lb[:44] for lb in labels]
        ch.categoryAxis.labels.fontSize, ch.categoryAxis.labels.fontName = 6.8, "Helvetica"
        ch.categoryAxis.labels.boxAnchor = "e"
        ch.categoryAxis.reverseDirection = 1
        ch.valueAxis.valueMin, ch.valueAxis.valueMax = 0, max_value
        ch.valueAxis.labels.fontSize = 6.5
        fmt_suffix = suffix.replace("%", "%%")
        ch.valueAxis.labelTextFormat = "%d" + fmt_suffix
        ch.bars[0].fillColor, ch.bars[0].strokeColor = color, None
        ch.barLabelFormat = "%g" + fmt_suffix
        ch.barLabels.fontSize, ch.barLabels.boxAnchor, ch.barLabels.dx = 6.3, "w", 2
        d.add(ch)
        if limit_line is not None and max_value:
            x = ch.x + ch.width * limit_line / max_value
            d.add(Line(x, ch.y, x, ch.y + ch.height, strokeColor=warn, strokeWidth=0.8, strokeDashArray=[2, 2]))
            d.add(String(x + 2, ch.y + ch.height + 3, f"{limit_line:g}{suffix} minimum", fontSize=6.3, fillColor=warn))
        d.add(String(0, h - 9, title, fontSize=8, fontName="Helvetica-Bold", fillColor=ink))
        return d

    k = r["kpis"]
    story.append(kpis([("Classes held", str(k["classes_held"])), ("Marked on time", p(k["marked_on_time"])), ("Not marked", str(k["unmarked"])),
                       ("Marked late", str(k["late"])), ("Average attendance", p(k["average"])), (f"Students below {r['minimum']:g}%", str(k["at_risk"]))]))
    story.append(Paragraph("A class counts once it has ended. “On time” means within the marking window after the class; a combined class counts once "
                           "for its teacher, and a covered class for the substitute. Approved leave counts neither for nor against a student.", small))

    # 1. teachers
    story.append(Paragraph("1. Teacher checklist", h2))
    t = [x for x in r["teachers"] if x["held"] or x["results_due"]]
    if t:
        worst = [x for x in t if x["unmarked"]][:18]
        if worst:
            story.append(hbars([x["teacher"] for x in worst], [x["unmarked"] for x in worst], "Classes not marked, by teacher",
                               max_value=max(1, max(x["unmarked"] for x in worst)) * 1.15, suffix="", color=warn))
            story.append(Spacer(1, 4))
        story.append(grid(["Teacher", "Held", "On time", "Late", "Not marked", "On-time %", "Results due", "Results to do", "With office"],
                          [[x["teacher"], x["held"], x["on_time"], x["late"], x["unmarked"], p(x["marked_on_time"]), x["results_due"], x["results_pending"], x["office_pending"]]
                           for x in t], [50, 13, 15, 13, 18, 17, 18, 20, 17], flag_col=4))
        missing = [x for x in t if x["unmarked_classes"]]
        if missing:
            story.append(Spacer(1, 4))
            story.append(Paragraph("Classes still not marked: " + escape("; ".join(f"{x['teacher']}: {', '.join(x['unmarked_classes'])}"
                                                                                    + (" …" if x["unmarked"] > len(x["unmarked_classes"]) else "") for x in missing)), small))
    else:
        story.append(Paragraph("No classes have been held yet in these terms.", small))

    # 2. results
    res = r["results"]
    if res:
        pending = [x for x in res if x["stage"] != "Published"]
        block = [Paragraph("2. Results (terms that have ended)", h2),
                 kpis([("Courses due", str(len(res))), ("Published", str(len(res) - len(pending))),
                       ("Waiting on teachers", str(sum(1 for x in res if x["waiting_on"] == "teacher"))),
                       ("Waiting on the office", str(sum(1 for x in res if x["waiting_on"] == "office")))])]
        story.append(KeepTogether(block))
        if pending:
            story += [Spacer(1, 4), grid(["Course", "Section", "Term", "Teacher", "Stage", "Students", "Marks in"],
                                         [[x["course"], x["section"], x["term"], x["teacher"], x["stage"], x["students"], p(x["marks_entered"])] for x in pending],
                                         [44, 13, 28, 29, 36, 14, 16], right_from=5)]
    else:
        story += [Paragraph("2. Results", h2), Paragraph("No course in these terms has ended yet, so no results are due.", small)]

    # 3. classes
    heading = Paragraph("3. Class attendance (lowest first)", h2)
    cls = [c for c in r["classes"] if c["average"] is not None]
    if not cls:
        story.append(heading)
    if cls:
        shown = cls[:25]
        story.append(KeepTogether([heading, hbars([f"{c['code']} {c['section']} · {c['teacher']}" for c in shown], [c["average"] for c in shown],
                           "Average attendance by class" + (" (lowest 25)" if len(cls) > 25 else ""), limit_line=r["minimum"])]))
        story += [Spacer(1, 4), grid(["Class", "Section", "Term", "Teacher", "Held", "Students", "Average", f"Below {r['minimum']:g}%"],
                                     [[c["course"], c["section"], c["term"], c["teacher"], c["held"], c["students"], p(c["average"]), c["below"]] for c in r["classes"]],
                                     [48, 13, 27, 32, 12, 15, 15, 18], right_from=4, flag_col=7)]
    else:
        story.append(Paragraph("No attendance has been taken yet.", small))

    # 4. trend
    trend = [w for w in r["trend"] if w["average"] is not None]
    if len(trend) >= 2:
        d = Drawing(width, 150)
        lp = LinePlot()
        lp.x, lp.y, lp.width, lp.height = 30, 28, width - 50, 100
        lp.data = [[(i, w["average"]) for i, w in enumerate(trend)]]
        lp.lines[0].strokeColor, lp.lines[0].strokeWidth = accent, 1.6
        from reportlab.graphics.widgets.markers import makeMarker

        lp.lines[0].symbol = makeMarker("FilledCircle", size=3, fillColor=accent)
        lp.yValueAxis.valueMin, lp.yValueAxis.valueMax = 0, 100
        lp.yValueAxis.labelTextFormat, lp.yValueAxis.labels.fontSize = "%d%%", 6.5
        lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = -0.3, len(trend) - 0.7
        step = max(1, len(trend) // 10)
        lp.xValueAxis.valueSteps = list(range(0, len(trend), step))
        lp.xValueAxis.labelTextFormat = lambda v: f"{trend[int(v)]['week']:%d %b}" if 0 <= int(v) < len(trend) else ""
        lp.xValueAxis.labels.fontSize = 6.3
        d.add(lp)
        y = lp.y + lp.height * r["minimum"] / 100
        d.add(Line(lp.x, y, lp.x + lp.width, y, strokeColor=warn, strokeWidth=0.7, strokeDashArray=[2, 2]))
        d.add(String(0, 140, "Attendance week by week (week starting)", fontSize=8, fontName="Helvetica-Bold", fillColor=ink))
        story += [Paragraph("4. Weekly trend", h2), d]

    # 5. programs
    progs = [x for x in r["programs"] if x["average"] is not None]
    if progs:
        labels = [f"{x['program']} · sem {x['semester']}" if x["semester"] else x["program"] for x in progs]
        block = [Paragraph("5. Programs and semesters", h2)]
        if len(progs) <= 30:
            d = Drawing(width, 150)
            vb = VerticalBarChart()
            vb.x, vb.y, vb.width, vb.height = 30, 40, width - 40, 95
            vb.data = [[x["average"] for x in progs]]
            vb.categoryAxis.categoryNames = [lb[:16] for lb in labels]
            vb.categoryAxis.labels.fontSize, vb.categoryAxis.labels.angle, vb.categoryAxis.labels.boxAnchor = 6, 35, "ne"
            vb.valueAxis.valueMin, vb.valueAxis.valueMax, vb.valueAxis.labelTextFormat = 0, 100, "%d%%"
            vb.valueAxis.labels.fontSize = 6.5
            vb.bars[0].fillColor, vb.bars[0].strokeColor = good, None
            d.add(vb)
            y = vb.y + vb.height * r["minimum"] / 100
            d.add(Line(vb.x, y, vb.x + vb.width, y, strokeColor=warn, strokeWidth=0.7, strokeDashArray=[2, 2]))
            block.append(d)
        story += block + [grid(["Program", "Semester", "Students", "Average"],
                               [[f"{x['program']} — {x['name']}" if x["name"] != x["program"] else x["program"], x["semester"] or "—", x["students"], p(x["average"])]
                                for x in progs], [95, 25, 30, 30], right_from=1)]

    # 6. at risk
    risk = r["at_risk"]
    story.append(Paragraph(f"6. Students below {r['minimum']:g}% in a class", h2))
    if risk:
        cap = 300
        story.append(grid(["Student", "Roll no.", "Class", "Section", "Term", "Classes", "Missed", "Attendance"],
                          [[x["name"], x["roll_number"], x["course"], x["section"], x["term"], x["classes"], x["missed"], p(x["percentage"])] for x in risk[:cap]],
                          [40, 25, 17, 13, 38, 14, 14, 19], right_from=5))
        if len(risk) > cap:
            story.append(Paragraph(f"…and {len(risk) - cap} more. The full list is on the screen.", small))
    else:
        story.append(Paragraph("None.", small))

    def footer(canvas, document):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.3)
        canvas.setFillColor(muted)
        canvas.drawString(15 * mm, 9 * mm, f"Made on {r['generated_on']:%d %b %Y} from the records in the portal."
                          + (f"  ·  {brand.platypus_footer_text()}" if brand.platypus_footer_text() else ""))
        canvas.drawRightString(A4[0] - 15 * mm, 9 * mm, f"Page {document.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()

