"""This month's pay, before (or after) payroll is prepared.

Once the month's payroll exists, its payslip is the answer. Before that, the payslip is worked out with the SAME code
payroll uses (PayrollService._fill) inside a savepoint that is always rolled back, so the estimate can never differ from
the rules and nothing is ever saved. The temporary run is created as CANCELLED, so it never clashes with the one-active-
run-per-month rule and is ignored by everything that looks at real runs. (Its serial number is used up; payroll
references are by month, PAY-2026-11, so the gap is never seen.)

Used by the staff attendance month view and printed reports (administration) and by each person's own "My pay &
attendance" page (their own figures only).
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.employees.models import Employee
from app.payroll import rules
from app.payroll.models import LineKind, Payslip, PayslipLine, PayrollRun, PayrollStatus

STATUS_TEXT = {"DRAFT": "Payroll prepared (draft)", "SUBMITTED": "Payroll sent for approval", "APPROVED": "Payroll approved, ready to pay",
               "PAID": "Paid"}


def _f(v) -> float:
    return float(Decimal(str(v or 0)))


def _lines(lines: list[PayslipLine]) -> tuple[list[dict], list[dict]]:
    earn = [{"label": ln.label, "source": ln.source, "amount": _f(ln.amount)} for ln in lines if ln.kind == LineKind.EARNING]
    ded = [{"label": ln.label, "source": ln.source, "amount": _f(ln.amount)} for ln in lines if ln.kind == LineKind.DEDUCTION]
    return earn, ded


def _out(slip: Payslip, earn: list[dict], ded: list[dict], *, source: str, status: str | None, run_ref: str | None) -> dict:
    by_kind: dict[str, float] = {}
    for d in ded:
        by_kind[d["source"]] = by_kind.get(d["source"], 0.0) + d["amount"]
    attendance_cut = sum(v for k, v in by_kind.items() if k in ("ABSENT", "LATE", "LATE_ABSENT", "UNPAID", "UNPAID_LEAVE"))
    label = STATUS_TEXT.get(status or "", "Estimate")
    if slip.held:
        label = "Held \u2013 not paid yet"                    # left out when the month was paid; paid on its own later
    elif status == "PAID" and getattr(slip, "released_on", None):
        label = f"Paid separately on {slip.released_on:%d %b %Y}"
    return {"source": source, "status": status, "status_label": label, "run_reference": run_ref,
            "base_salary": _f(slip.base_salary), "working_days": slip.working_days, "day_rate": round(_f(slip.base_salary) / (slip.working_days or 26), 2),
            "absent_days": _f(slip.absent_days), "casual_leaves": _f(slip.casual_leaves), "late_marks": int(slip.late_marks or 0),
            "attendance_note": slip.attendance_note, "held": bool(slip.held), "held_reason": slip.held_reason,
            "gross": _f(slip.gross), "deductions": _f(slip.deductions), "net": _f(slip.net), "attendance_deduction": round(attendance_cut, 2),
            "earnings": earn, "deduction_lines": ded}


async def month_pay(session: AsyncSession, month: date, employees: list[Employee]) -> dict[uuid.UUID, dict]:
    """{employee_id: pay} for the month. From the month's payroll when there is one (and the person is on it), otherwise
    worked out now. People with no salary on record (and no lecture rate) are left out: there is nothing to work out."""
    from app.payroll.service import PayrollService, run_ref

    month = rules.month_start(month)
    if not employees:
        return {}
    ids = [e.id for e in employees]
    out: dict[uuid.UUID, dict] = {}
    run = (await session.execute(select(PayrollRun).where(PayrollRun.month == month, PayrollRun.status != PayrollStatus.CANCELLED))).scalars().first()
    if run is not None:
        slips = (await session.execute(select(Payslip).where(Payslip.run_id == run.id, Payslip.employee_id.in_(ids)))).scalars().all()
        lines: dict[uuid.UUID, list[PayslipLine]] = {}
        if slips:
            for ln in (await session.execute(select(PayslipLine).where(PayslipLine.payslip_id.in_([s.id for s in slips])).order_by(PayslipLine.position))).scalars():
                lines.setdefault(ln.payslip_id, []).append(ln)
        status = run.status.value if hasattr(run.status, "value") else str(run.status)
        changed = await PayrollService(session).attendance_changes(run, slips)
        for s in slips:
            earn, ded = _lines(lines.get(s.id, []))
            out[s.employee_id] = _out(s, earn, ded, source="PAYROLL", status=status, run_ref=run_ref(run))
            if s.employee_id in changed:
                # marks added or corrected after payroll was worked out: say so rather than show old figures as current
                out[s.employee_id]["attendance_changed"] = changed[s.employee_id]
                out[s.employee_id]["status_label"] += (" \u2013 attendance changed since; figures update when payroll is recalculated" if status == "DRAFT"
                                                       else " \u2013 attendance changed since; the difference is taken next month")
    todo = [e for e in employees if e.id not in out]
    if not todo:
        return out

    svc = PayrollService(session)
    salaries = await svc._salaries([e.id for e in todo], month)
    from app.payroll.lectures import lecture_rates

    per_lecture = await lecture_rates(session, [e.id for e in todo])
    todo = [e for e in todo if e.id in per_lecture or (salaries.get(e.id) or 0) > 0]
    if not todo:
        return out
    att = await svc._attendance(month, todo)
    teachers = await svc._teachers(todo)
    from app.core.config import settings

    fixed_wd = int(settings.payroll_default_working_days or 0)
    own = {} if fixed_wd else await svc._schedule_days(month, todo)
    # Everything below happens inside a savepoint that is ALWAYS rolled back: an estimate never saves anything.
    sp = await session.begin_nested()
    try:
        tmp = PayrollRun(month=month, status=PayrollStatus.CANCELLED, working_days=fixed_wd, cancel_reason="estimate (never saved)")
        session.add(tmp)
        await session.flush()
        for emp in todo:
            base = Decimal(0) if emp.id in per_lecture else Decimal(str(salaries[emp.id]))
            slip = Payslip(run_id=tmp.id, employee_id=emp.id, employee_name=f"{emp.first_name} {emp.last_name}", employee_code=emp.employee_code,
                           base_salary=base, days_in_month=rules.days_in(month), days_payable=rules.payable_days(emp.hire_date, month, emp.left_on),
                           working_days=fixed_wd or own.get(emp.id) or rules.days_in(month), gross=0, deductions=0, net=0)
            session.add(slip)
            await session.flush()
            await svc._fill(slip, emp, tmp, base, att.get(emp.id), emp.id in teachers)
            await session.flush()
            got = list((await session.execute(select(PayslipLine).where(PayslipLine.payslip_id == slip.id).order_by(PayslipLine.position))).scalars())
            earn, ded = _lines(got)
            out[emp.id] = _out(slip, earn, ded, source="ESTIMATE", status=None, run_ref=None)
    finally:
        await sp.rollback()
    return out
