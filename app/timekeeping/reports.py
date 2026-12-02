"""Staff attendance reports to print (or save as PDF from the browser's print dialog), and the figures behind them.

* the month for everyone: timing, working days, present / absent / late / early / no leaving mark, and, for people who
  may see pay, the salary, what attendance (and everything else) takes off it, and what is left -- with totals;
* one person's month: every day with the expected timing, arrival, leaving, late and early minutes and what the day
  counts as, then their pay worked out line by line;
* the day's register: everyone's timing, arrival and leaving for one day, with lines to sign.

Pay comes from app/payroll/estimate.py: the month's payroll when it has been prepared, otherwise worked out now with
the same rules (and clearly marked as an estimate).
"""
from __future__ import annotations

import uuid
from datetime import date

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import brand
from app.core.config import settings
from app.core.exceptions import ResourceNotFoundError
from app.employees.models import Employee, JobRole
from app.payroll.estimate import month_pay
from app.timekeeping.service import ACTIVE, TimekeepingService, month_bounds, now_local

PRINT_CSP = ("default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; "
             "form-action 'none'; frame-ancestors 'none'")

STATUS_TEXT = {"PRESENT": "Present", "LATE": "Late", "EARLY": "Left early", "NO_OUT": "No leaving mark", "EXCUSED": "Excused",
               "ABSENT": "Absent", "OFF": "Off day", "NOT_YET": "Not marked yet", "UPCOMING": "", "NOT_EMPLOYED": "Not on staff",
               "NOT_RECORDED": "Not recorded"}

_env = Environment(loader=FileSystemLoader("templates"), autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)


def _money(v) -> str:
    try:
        return f"Rs. {float(v or 0):,.0f}"
    except (TypeError, ValueError):
        return "Rs. 0"


_env.filters["money"] = _money


def render(template: str, **ctx) -> str:
    ctx.setdefault("brand_name", brand.name())
    ctx.setdefault("brand_lines", [x for x in (brand.address_line(), brand.contact_line()) if x])
    ctx.setdefault("logo_url", brand.BrandView().logo_url if brand.logo_path() else None)
    ctx.setdefault("footer", settings.document_footer or "")
    ctx.setdefault("printed_at", now_local().strftime("%d %b %Y, %I:%M %p"))
    ctx.setdefault("status_text", STATUS_TEXT)
    return _env.get_template(template).render(**ctx)


async def _people(session: AsyncSession, employee_ids: list[uuid.UUID] | None = None) -> list[tuple[Employee, JobRole]]:
    stmt = select(Employee, JobRole).join(JobRole, JobRole.id == Employee.job_role_id).order_by(Employee.first_name, Employee.last_name)
    stmt = stmt.where(Employee.id.in_(employee_ids)) if employee_ids else stmt.where(Employee.status.in_(ACTIVE))
    return list((await session.execute(stmt)).all())


def _pay_brief(p: dict | None) -> dict | None:
    if not p:
        return None
    return {k: p[k] for k in ("source", "status", "status_label", "base_salary", "gross", "deductions", "net", "attendance_deduction",
                              "absent_days", "casual_leaves", "late_marks", "day_rate", "working_days", "held", "run_reference")} | {"attendance_changed": p.get("attendance_changed")}


async def month_data(session: AsyncSession, month: date, *, with_pay: bool) -> dict:
    """Everyone's month (the Month tab and the printed month report)."""
    month = month.replace(day=1)
    people = await _people(session)
    emps = [e for e, _ in people]
    sums = await TimekeepingService(session).summary(month, emps)
    pay = await month_pay(session, month, emps) if with_pay else {}
    rows, tot = [], {"scheduled": 0, "present": 0, "absent": 0, "late": 0, "early": 0, "missing_out": 0, "excused": 0,
                     "gross": 0.0, "deductions": 0.0, "attendance_deduction": 0.0, "net": 0.0, "paid_people": 0}
    for e, role in people:
        s = sums[e.id]
        p = _pay_brief(pay.get(e.id))
        end = month_bounds(month)[1]
        why = None if p or not with_pay else ("joined after this month" if e.hire_date and e.hire_date > end else "no salary on record")
        rows.append({"pay_note": why, "employee_id": e.id, "name": f"{e.first_name} {e.last_name}", "employee_code": e.employee_code, "job_title": role.title,
                     "department": e.department, "timing": s["timing"], **{k: s[k] for k in ("scheduled", "present", "excused", "late", "early", "missing_out")},
                     "absent": s["absent"], "absent_dates": [d.isoformat() for d in s["absent_dates"]], "pay": p})
        for k in ("scheduled", "present", "absent", "late", "early", "missing_out", "excused"):
            tot[k] += s[k]
        if p:
            tot["paid_people"] += 1
            for k in ("gross", "deductions", "attendance_deduction", "net"):
                tot[k] += p[k]
    sources = {r["pay"]["source"] for r in rows if r["pay"]}
    return {"month": month, "month_label": month.strftime("%B %Y"), "through": min(month_bounds(month)[1], now_local().date()),
            "rows": rows, "totals": tot, "with_pay": with_pay, "pay_is_estimate": "ESTIMATE" in sources,
            "late_marks_per_day": int(settings.payroll_late_marks_per_day)}


async def employee_data(session: AsyncSession, employee_id: uuid.UUID, month: date, *, with_pay: bool) -> dict:
    """One person's month, day by day, with their pay."""
    month = month.replace(day=1)
    people = await _people(session, [employee_id])
    if not people:
        raise ResourceNotFoundError("Employee not found.")
    emp, role = people[0]
    tk = TimekeepingService(session)
    s = (await tk.summary(month, [emp]))[emp.id]
    cal = await tk.month_calendar(emp, month)
    pay = (await month_pay(session, month, [emp])).get(emp.id) if with_pay else None
    return {"month": month, "month_label": month.strftime("%B %Y"), "employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}",
            "employee_code": emp.employee_code, "job_title": role.title, "department": emp.department, "timing": s["timing"],
            "summary": {**{k: v for k, v in s.items() if k not in ("absent_dates", "timing")}, "absent_dates": [d.isoformat() for d in s["absent_dates"]]},
            "calendar": cal, "pay": pay, "with_pay": with_pay, "late_marks_per_day": int(settings.payroll_late_marks_per_day),
            "late_minutes_total": sum(int(d.get("late_minutes") or 0) for d in cal if d["status"] != "EXCUSED"),
            "early_minutes_total": sum(int(d.get("early_minutes") or 0) for d in cal if d["status"] != "EXCUSED")}


async def my_data(session: AsyncSession, user_id: uuid.UUID, month: date) -> dict:
    """The signed-in member of staff's own month and pay (their figures only)."""
    emp = (await session.execute(select(Employee).where(Employee.user_id == user_id))).scalars().first()
    if emp is None:
        from app.core.exceptions import BusinessRuleViolationError

        raise BusinessRuleViolationError("You are not a member of staff, so there is no attendance for you.")
    out = await employee_data(session, emp.id, month, with_pay=True)
    p = out.get("pay")
    if p and p.get("held"):
        out["pay"] = {**p, "held_reason": p.get("held_reason") or "Held by the administration"}
    return out


async def day_data(session: AsyncSession, day: date) -> dict:
    rows = await TimekeepingService(session).board(day=day, q=None)
    counts = {"IN": 0, "OUT": 0, "EXCUSED": 0, "NOT_IN": 0, "late": 0}
    for r in rows:
        counts[r["state"]] = counts.get(r["state"], 0) + 1
        if r["day"] and (r["day"].get("late_minutes") or 0) > 0:
            counts["late"] += 1
    return {"day": day, "day_label": day.strftime("%A, %d %B %Y"), "rows": rows, "counts": counts,
            "present": counts["IN"] + counts["OUT"], "working": sum(1 for r in rows if r["working_today"])}
