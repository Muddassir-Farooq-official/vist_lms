"""Students' login details in bulk: a PDF of cut-out slips or a class list, or a private SMS to each student.

Passwords are never stored readable (only their hash). A new account's one-time password is kept only until it is handed
over once (printed or sent; audit SEC-04), as the single admission slip already does. So for each student:

  - first password not handed over yet  -> it is shown / sent, then forgotten
  - already handed over or changed      -> only with reset_others: a NEW one-time password (the old one stops working,
                                           they are signed out); otherwise the username only
  - no login account                    -> listed, nothing to show

Every hand-over is recorded in the activity log. Login SMS hide the password in the SMS log once sent (app/sms/service).
"""
from __future__ import annotations

import io
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import User
from app.students.models import Student, StudentStatus

from app.sms.service import LOGIN_EVENT  # noqa: F401  (one name for the SMS log and this module)
MAX_STUDENTS = 500                   # one go; more: pick a program or semester (keeps each request well under a minute)


@dataclass
class LoginRow:
    student: Student
    program: str
    username: str | None
    password: str | None
    note: str


async def students_for(db: AsyncSession, *, programs_in_scope: set | None, program_id: uuid.UUID | None, status: StudentStatus | None,
                       semester: int | None, section: str | None, student_ids: list[uuid.UUID] | None) -> list[Student]:
    """The students the filters (as on the Students page) or the given ids pick, within the person's programs."""
    stmt = select(Student)
    if student_ids:
        stmt = stmt.where(Student.id.in_(student_ids))
    if program_id:
        stmt = stmt.where(Student.program_id == program_id)
    if programs_in_scope is not None:
        stmt = stmt.where(Student.program_id.in_(programs_in_scope))
    if status:
        stmt = stmt.where(Student.status == status)
    if semester:
        stmt = stmt.where(Student.current_semester == semester)
    if section and section.strip():
        stmt = stmt.where(Student.section_label.ilike(section.strip()))
    stmt = stmt.order_by(Student.program_id, Student.current_semester, Student.section_label, Student.roll_number).limit(MAX_STUDENTS + 1)
    rows = list((await db.execute(stmt)).scalars())
    if len(rows) > MAX_STUDENTS:
        from app.core.exceptions import BusinessRuleViolationError

        raise BusinessRuleViolationError(f"More than {MAX_STUDENTS} students: pick a program or semester first.")
    return rows


async def _users(db: AsyncSession, students: list[Student]) -> dict:
    ids = [s.user_id for s in students if s.user_id]
    return {u.id: u for u in (await db.execute(select(User).where(User.id.in_(ids)))).scalars()} if ids else {}


async def _programs(db: AsyncSession, students: list[Student]) -> dict:
    from app.programs.models import Program

    ids = {s.program_id for s in students if s.program_id}
    return {p.id: p.code for p in (await db.execute(select(Program).where(Program.id.in_(ids)))).scalars()} if ids else {}


async def summary(db: AsyncSession, students: list[Student]) -> dict:
    """What a download or send would do, before anything changes."""
    from app.sms.service import normalize_pk_mobile

    users = await _users(db, students)
    ready = to_reset = no_account = 0
    for s in students:
        u = users.get(s.user_id)
        if u is None:
            no_account += 1
        elif u.must_change_password and u.temp_password:
            ready += 1
        else:
            to_reset += 1
    return {"students": len(students), "ready": ready, "given_out": to_reset, "no_account": no_account,
            "no_mobile": sum(1 for s in students if not normalize_pk_mobile(s.contact_no))}


async def hand_over(db: AsyncSession, students: list[Student], *, reset_others: bool, actor_id: uuid.UUID, how: str,
                    only: set | None = None) -> list[LoginRow]:
    """Each student's username and, where it can be given, a one-time password, which is then forgotten.
    only: hand passwords over to these student ids only (the others are listed with their username)."""
    from app.audit.service import AuditService
    from app.students.service import StudentService

    users = await _users(db, students)
    programs = await _programs(db, students)
    audit = AuditService(db)
    rows: list[LoginRow] = []
    for s in students:
        u = users.get(s.user_id)
        prog = " · ".join(x for x in (programs.get(s.program_id, ""), f"Sem {s.current_semester}" if s.current_semester else "",
                                      f"Sec {s.section_label}" if s.section_label else "") if x)
        if u is None:
            rows.append(LoginRow(s, prog, None, None, "No login account"))
            continue
        if only is not None and s.id not in only:
            rows.append(LoginRow(s, prog, u.username, None, "Not sent"))
            continue
        password, note = None, ""
        if u.must_change_password and u.temp_password:
            password = u.temp_password
        elif reset_others:
            await StudentService(db).reset_password(s.id, actor_id=actor_id)
            password = u.temp_password
            note = "New password"
        else:
            note = "Password already given out" if u.must_change_password else "Password changed by the student"
        if password:
            u.temp_password = None                                  # handed over once: no longer kept anywhere
            await audit.log(actor_user_id=actor_id, action="student.temp_password_printed", entity_type="student", entity_id=s.id,
                            metadata={"roll_number": s.roll_number, "bulk": how, "reset": bool(note)})
        rows.append(LoginRow(s, prog, u.username, password, note))
    await db.flush()
    return rows


def _portal() -> str:
    from app.core.config import settings

    return (settings.public_url or "").rstrip("/")


def sms_text(row: LoginRow) -> str:
    from app.core import brand

    url = _portal()
    return (f"{brand.name()}: {row.student.first_name}, your portal login. Username: {row.username} Password: {row.password} "
            f"Change it at first sign-in.{' ' + url if url else ''}")


def render_pdf(rows: list[LoginRow], *, layout: str, title: str) -> bytes:
    """layout "slips": 8 cut-out slips per A4 page (2 x 4), one student each. layout "list": a table, 28 rows a page."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    from app.core import brand

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    c.setTitle(title)
    url = _portal()
    inst = brand.name()

    def fit(text: str, font: str, size: float, width: float) -> str:
        text = text or ""
        while text and c.stringWidth(text, font, size) > width:
            text = text[:-2] + "…" if len(text) > 2 else ""
        return text

    if layout == "list":
        margin, top = 14 * mm, h - 14 * mm
        cols = [("#", 9), ("Roll no", 24), ("Name", 52), ("Class", 34), ("Username", 30), ("Password", 33)]
        per_page = 28

        def page_head(n: int) -> float:
            y = brand.draw_header(c, x=margin, y_top=top, width=w - 2 * margin, title="Student portal logins", subtitle=title,
                                  center=False, compact=True) - 2 * mm
            c.setFont("Helvetica-Oblique", 7.5)
            c.setFillColor(colors.HexColor("#9a3412"))
            c.drawString(margin, y, "Private: anyone with this list can sign in as these students until they change their password. "
                                    "Each password works once; it must be changed at first sign-in.")
            c.setFillColor(colors.black)
            y -= 6 * mm
            c.setFont("Helvetica-Bold", 8.5)
            x = margin
            for name, width in cols:
                c.drawString(x + 1.5 * mm, y, name)
                x += width * mm
            c.line(margin, y - 2 * mm, w - margin, y - 2 * mm)
            c.setFont("Helvetica", 7)
            c.drawRightString(w - margin, 8 * mm, f"Page {n}" + (f" · Sign in at {url}" if url else ""))
            return y - 7 * mm

        page = 1
        y = page_head(page)
        for i, r in enumerate(rows, start=1):
            if i > 1 and (i - 1) % per_page == 0:
                c.showPage()
                page += 1
                y = page_head(page)
            vals = [str(i), r.student.roll_number, f"{r.student.first_name} {r.student.last_name}", r.program, r.username or "—",
                    r.password or (r.note or "—")]
            x = margin
            for (name, width), v in zip(cols, vals, strict=True):
                bold = name == "Password" and r.password
                font = "Courier-Bold" if bold else ("Helvetica-Oblique" if name == "Password" else "Helvetica")
                size = 9.5 if bold else 8.5
                c.setFont(font, size)
                c.drawString(x + 1.5 * mm, y, fit(v, font, size, (width - 3) * mm))
                x += width * mm
            c.setStrokeColor(colors.HexColor("#dddddd"))
            c.line(margin, y - 2.5 * mm, w - margin, y - 2.5 * mm)
            c.setStrokeColor(colors.black)
            y -= 8.4 * mm
    else:
        margin = 8 * mm
        cw, ch = (w - 2 * margin) / 2, (h - 2 * margin) / 4
        for i, r in enumerate(rows):
            if i and i % 8 == 0:
                c.showPage()
            k = i % 8
            x0, y0 = margin + (k % 2) * cw, h - margin - (k // 2 + 1) * ch
            c.setDash(3, 3)
            c.setStrokeColor(colors.HexColor("#999999"))
            c.rect(x0, y0, cw, ch)
            c.setDash()
            c.setStrokeColor(colors.black)
            px, ty = x0 + 6 * mm, y0 + ch - 9 * mm
            c.setFont("Helvetica-Bold", 10)
            c.drawString(px, ty, fit(inst, "Helvetica-Bold", 10, cw - 12 * mm))
            c.setFont("Helvetica", 7.5)
            c.drawString(px, ty - 4.5 * mm, "Student portal login")
            c.setFont("Helvetica-Bold", 11)
            c.drawString(px, ty - 12 * mm, fit(f"{r.student.first_name} {r.student.last_name}", "Helvetica-Bold", 11, cw - 12 * mm))
            c.setFont("Helvetica", 8.5)
            c.drawString(px, ty - 17 * mm, fit(f"Roll no {r.student.roll_number}" + (f" · {r.program}" if r.program else ""), "Helvetica", 8.5, cw - 12 * mm))
            c.setFont("Helvetica", 8)
            c.drawString(px, ty - 26 * mm, "Username")
            c.drawString(px, ty - 33 * mm, "Password")
            c.setFont("Courier-Bold", 12)
            c.drawString(px + 22 * mm, ty - 26 * mm, r.username or "—")
            if r.password:
                c.drawString(px + 22 * mm, ty - 33 * mm, r.password)
            else:
                c.setFont("Helvetica-Oblique", 8)
                c.drawString(px + 22 * mm, ty - 33 * mm, fit(r.note or "—", "Helvetica-Oblique", 8, cw - 34 * mm))
            c.setFont("Helvetica", 7)
            c.setFillColor(colors.HexColor("#555555"))
            line = "Change the password at your first sign-in. Keep it private."
            c.drawString(px, y0 + 10 * mm, fit(line, "Helvetica", 7, cw - 12 * mm))
            if url:
                c.drawString(px, y0 + 6 * mm, fit(f"Sign in at {url}", "Helvetica", 7, cw - 12 * mm))
            c.setFillColor(colors.black)
    if not rows:
        c.setFont("Helvetica", 11)
        c.drawString(20 * mm, h - 30 * mm, "No students match.")
    c.save()
    return buf.getvalue()
