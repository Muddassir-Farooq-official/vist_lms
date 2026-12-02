"""Payroll and staff attendance rules (1.92.0): no casual leave during probation (payroll and leave applications), and a
payroll worked out before late marks / absences were entered says so (draft: Recalculate; the month tab and the
employee's own page flag it) instead of quietly showing no deduction."""
from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import update

from app.core.clock import institute_today
from app.core.config import settings
from app.employees.models import Employee
from app.payroll import rules as pay_rules
from tests.integration.test_timekeeping_payroll import LAST, LAST_DAYS, PR, SA, _import, _month_rows, _setup

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _rules(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)
    monkeypatch.setattr(settings, "payroll_casual_leaves_staff", 2)
    monkeypatch.setattr(settings, "payroll_late_marks_per_day", 4)
    monkeypatch.setattr(settings, "payroll_probation_months", 3)


def test_probation_arithmetic():
    assert pay_rules.probation_end(date(2026, 9, 15), 3) == date(2026, 12, 15)
    assert pay_rules.probation_end(date(2026, 11, 30), 3) == date(2027, 2, 28)
    assert pay_rules.probation_end(date(2026, 9, 15), 0) is None and pay_rules.probation_end(None, 3) is None
    dec = date(2026, 12, 1)
    two = Decimal(2)
    assert pay_rules.casual_allowance(two, [date(2026, 12, 3), date(2026, 12, 4)], 2, dec, date(2027, 1, 1)) == 0      # whole month on probation
    assert pay_rules.casual_allowance(two, [date(2026, 12, 3), date(2026, 12, 4)], 2, dec, date(2026, 12, 1)) == 2     # probation over
    assert pay_rules.casual_allowance(two, [date(2026, 12, 3), date(2026, 12, 20)], 2, dec, date(2026, 12, 15)) == 1   # only the one after
    assert pay_rules.casual_allowance(two, None, 2, dec, date(2026, 12, 15)) == 0                                       # set by hand, partly on probation
    assert pay_rules.casual_allowance(two, [date(2026, 12, 3)], 1, dec, None) == 1


async def _hired(db, emp_id, on: date):
    await db.execute(update(Employee).where(Employee.id == uuid.UUID(emp_id)).values(hire_date=on))
    await db.commit()


async def test_no_casual_leave_during_probation(app_client, admin_user, db_session):
    t, s, n, codes = await _setup(app_client, db_session)
    # STF joined 2 months before last month started: on probation all of last month -> both absences deducted
    await _hired(db_session, s["id"], LAST - timedelta(days=40))
    # NON's probation ends on the 10th of last month: the absence on the 5th is deducted, the one on the 20th is casual leave
    await _hired(db_session, n["id"], pay_rules.month_start(LAST - timedelta(days=80)).replace(day=10))
    assert pay_rules.probation_end(pay_rules.month_start(LAST - timedelta(days=80)).replace(day=10), 3) == LAST.replace(day=10)
    await _import(app_client, await _month_rows(codes["TCH"]))
    await _import(app_client, await _month_rows(codes["STF"], absent={3, 4}))
    await _import(app_client, await _month_rows(codes["NON"], absent={5, 20}))
    run = (await app_client.post(f"{PR}/runs", json={"month": LAST.isoformat(), "working_days": 26})).json()
    slips = {x["employee_name"].split()[0]: x for x in run["payslips"]}
    stf, non = slips["STF"], slips["NON"]
    assert (stf["absent_days"], stf["casual_leaves"]) == (2.0, 0.0) and "On probation until" in stf["attendance_note"]
    assert stf["net"] == pytest.approx(30000 - float(pay_rules.unpaid_deduction(30000, 26, 2)), abs=0.01)
    assert (non["absent_days"], non["casual_leaves"]) == (2.0, 1.0)
    assert run["no_marks"] == []

    # probation over: the rule changed to 0 months -> both forgiven on recalculation
    settings.payroll_probation_months = 0
    try:
        again = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    finally:
        settings.payroll_probation_months = 3
    assert next(x for x in again["payslips"] if x["employee_name"].startswith("STF"))["casual_leaves"] == 2.0


async def test_casual_leave_cannot_be_applied_for_during_probation(app_client, admin_user, db_session):
    from tests.integration.test_announcements import _first_login

    t, s, n, codes = await _setup(app_client, db_session)
    today = institute_today()
    await _hired(db_session, s["id"], today - timedelta(days=20))
    await _first_login(app_client, s["username"], s["pw"])
    mine = (await app_client.get(f"{SA}/leave/me")).json()
    until = pay_rules.probation_end(today - timedelta(days=20), 3)
    assert mine["balances"]["casual_allowed_month"] == 0 and mine["balances"]["probation_until"] == until.isoformat()
    day = today + timedelta(days=7)
    r = await app_client.post(f"{SA}/leave", data={"kind": "CASUAL", "first_day": str(day), "last_day": str(day), "reason": "Family wedding"})
    assert r.status_code == 422 and "probation" in r.text
    ok = await app_client.post(f"{SA}/leave", data={"kind": "UNPAID", "first_day": str(day), "last_day": str(day), "reason": "Family wedding"})
    assert ok.status_code == 201, ok.text


async def test_late_marks_entered_after_payroll_was_prepared_are_flagged_then_deducted(app_client, admin_user, db_session):
    t, s, n, codes = await _setup(app_client, db_session)
    for code in (codes["TCH"], codes["NON"]):
        await _import(app_client, await _month_rows(code))
    await _import(app_client, await _month_rows(codes["STF"]))                       # on time every day
    run = (await app_client.post(f"{PR}/runs", json={"month": LAST.isoformat(), "working_days": 26})).json()
    stf = next(x for x in run["payslips"] if x["employee_name"].startswith("STF"))
    assert stf["late_marks"] == 0 and run["attendance_changed"] == []

    # four late arrivals are entered afterwards (e.g. the biometric file came in late)
    await _import(app_client, await _month_rows(codes["STF"], late={6, 7, 8, 9}))
    detail = (await app_client.get(f"{PR}/runs/{run['id']}")).json()
    assert detail["attendance_changed"] == [{"employee_name": stf["employee_name"], "absent_was": 0.0, "absent_now": 0.0, "late_was": 0, "late_now": 4}]
    assert next(x for x in detail["payslips"] if x["id"] == stf["id"])["attendance_changed"]["late_now"] == 4
    # the staff attendance month view says the payroll figures are out of date
    month = (await app_client.get(f"{SA}/month-pay", params={"month": LAST.isoformat()})).json()
    row = next(x for x in month["rows"] if x["name"].startswith("STF"))
    assert row["late"] == 4 and row["pay"]["source"] == "PAYROLL"
    assert row["pay"]["attendance_changed"]["late_now"] == 4 and "recalculated" in row["pay"]["status_label"]

    # Recalculate: 4 marks = 1 day's pay, and the warning goes away
    again = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    stf = next(x for x in again["payslips"] if x["id"] == stf["id"])
    assert (stf["late_marks"], stf["late_days"]) == (4, 1) and again["attendance_changed"] == []
    assert stf["net"] == pytest.approx(30000 - float(pay_rules.unpaid_deduction(30000, 26, 1)), abs=0.01)
    lines = (await app_client.get(f"{PR}/payslips/{stf['id']}")).json()["deduction_lines"]
    assert [ln["source"] for ln in lines] == ["LATE"] and "every 4 = 1 day" in lines[0]["label"]
    assert LAST_DAYS >= 28


async def test_a_new_relaxation_also_applies_to_days_already_marked(app_client, admin_user, db_session):
    """Arriving / leaving within the relaxation is on time; giving someone relaxation later also clears earlier days
    (start and end times stay as marked), but never in a month whose payroll is approved or paid."""
    from tests.integration.test_timekeeping_payroll import ALL_WEEK, _approve

    t, s, n, codes = await _setup(app_client, db_session)
    for code in (codes["TCH"], codes["NON"]):
        await _import(app_client, await _month_rows(code))
    # STF arrives 09:30 on 4 days (late = 30 minutes, beyond the 10 minutes' relaxation) and leaves 16:00 on 2 days
    await _import(app_client, await _month_rows(codes["STF"], late={6, 7, 8, 9}, early={12, 13}))
    month = (await app_client.get(f"{SA}/month-pay", params={"month": LAST.isoformat()})).json()
    row = next(x for x in month["rows"] if x["name"].startswith("STF"))
    assert (row["late"], row["early"]) == (4, 2)

    # STF personally gets 30 minutes' relaxation on arrival and 60 on leaving: those days are no longer late / early
    r = await app_client.put(f"{SA}/timings/employees/{s['id']}", json={**ALL_WEEK, "grace_in_minutes": 30, "grace_out_minutes": 60})
    assert r.status_code == 204, r.text
    month = (await app_client.get(f"{SA}/month-pay", params={"month": LAST.isoformat()})).json()
    row = next(x for x in month["rows"] if x["name"].startswith("STF"))
    assert (row["late"], row["early"]) == (0, 0)
    run = (await app_client.post(f"{PR}/runs", json={"month": LAST.isoformat(), "working_days": 26})).json()
    assert next(x for x in run["payslips"] if x["employee_name"].startswith("STF"))["late_marks"] == 0

    # once that month's payroll is approved, taking the relaxation away does not reach back into it
    assert (await _approve(app_client, run["id"])).status_code == 200
    assert (await app_client.delete(f"{SA}/timings/employees/{s['id']}")).status_code == 204
    month = (await app_client.get(f"{SA}/month-pay", params={"month": LAST.isoformat()})).json()
    row = next(x for x in month["rows"] if x["name"].startswith("STF"))
    assert (row["late"], row["early"]) == (0, 0)
