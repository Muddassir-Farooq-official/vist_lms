"""Half-day leave (morning / afternoon, casual or unpaid, counts 0.5) and short leave (up to 2 hours at the start or end
of the day, free up to the month's minutes, beyond that a late mark): applied for by staff or recorded by the office."""
from __future__ import annotations

import uuid
from datetime import time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.clock import institute_today
from app.core.config import settings
from app.payroll import rules as pay_rules
from app.timekeeping import rules
from app.timekeeping.models import StaffAttendance
from tests.integration.test_fees import _login_admin
from tests.integration.test_payroll import PR, THIS, _as, _cache, _prepare, _slip, _team
from tests.integration.test_staff_leave import MON, TUE, WED
from tests.integration.test_timekeeping_payroll import SA

pytestmark = pytest.mark.asyncio
L = f"{SA}/leave"
NINE_TO_THREE = {"in_time": "09:00", "out_time": "15:00", "grace_in_minutes": 0, "grace_out_minutes": 0, "working_days": [0, 1, 2, 3, 4, 5, 6]}


@pytest.fixture(autouse=True)
def _rules(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)
    monkeypatch.setattr(settings, "payroll_casual_leaves_teacher", 2)
    monkeypatch.setattr(settings, "payroll_casual_leaves_staff", 2)
    monkeypatch.setattr(settings, "payroll_short_leave_minutes", 120)
    _cache.clear()


def test_the_times_of_a_part_day():
    nine, three = time(9, 0), time(15, 0)
    assert rules.leave_times(nine, three, "AM", None, None) == (time(12, 0), three)
    assert rules.leave_times(nine, three, "PM", None, None) == (nine, time(12, 0))
    assert rules.leave_times(nine, three, None, time(9, 0), time(10, 30)) == (time(10, 30), three)         # comes at 10:30
    assert rules.leave_times(nine, three, None, time(13, 30), time(15, 0)) == (nine, time(13, 30))         # leaves at 13:30
    assert rules.leave_times(nine, three, None, time(11, 0), time(12, 0)) == (nine, three)                  # the middle: no change
    assert rules.leave_times(nine, three, "AM", time(12, 0), time(13, 0)) == (time(13, 0), three)          # half day + short leave


async def _row(db, eid, day):
    return (await db.execute(select(StaffAttendance).where(StaffAttendance.employee_id == uuid.UUID(eid), StaffAttendance.work_date == day)
                             .execution_options(populate_existing=True))).scalars().first()


async def test_half_days_count_half_and_move_the_working_hours(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    await _login_admin(app_client)
    assert (await app_client.put(f"{SA}/timings/employees/{team['a']['id']}", json=NINE_TO_THREE)).status_code == 204
    await _as(app_client, team, "a")
    r = await app_client.post(L, data={"kind": "CASUAL", "first_day": str(MON), "part": "AM", "reason": "Doctor in the morning"})
    assert r.status_code == 201, r.text
    assert r.json()["days"] == 0.5 and r.json()["description"].endswith("(half day, morning)")
    sick = await app_client.post(L, data={"kind": "SICK", "first_day": str(TUE), "part": "PM", "reason": "Fever since morning"})
    assert sick.status_code == 422 and "casual or unpaid" in sick.text
    await _login_admin(app_client)
    assert (await app_client.post(f"{L}/{r.json()['id']}/decide", json={"approve": True})).status_code == 200
    row = await _row(db_session, team["a"]["id"], MON)
    assert (row.half_off, row.expected_in, row.expected_out, row.excused) == ("AM", time(12, 0), time(15, 0), False)

    # 0.5 used; a whole day and another half fit the 2 casual days, a further half does not
    await _as(app_client, team, "a")
    assert (await app_client.get(f"{L}/me")).json()["balances"]["casual_used_month"] == 0.5
    await _login_admin(app_client)
    whole = await app_client.post(f"{L}/record", json={"employee_id": team["a"]["id"], "kind": "CASUAL", "first_day": str(TUE), "part": "FULL", "reason": "Family visit"})
    assert whole.status_code == 201 and whole.json()["status"] == "APPROVED", whole.text
    half = await app_client.post(f"{L}/record", json={"employee_id": team["a"]["id"], "kind": "CASUAL", "first_day": str(WED), "part": "PM", "reason": "Bank work"})
    assert half.status_code == 201, half.text
    assert (await _row(db_session, team["a"]["id"], WED)).expected_out == time(12, 0)
    more = await app_client.post(f"{L}/record", json={"employee_id": team["a"]["id"], "kind": "CASUAL", "first_day": str(WED + timedelta(days=1)), "part": "AM",
                                                      "reason": "One more half"})
    assert more.status_code == 422 and "2 day(s) allowed, 2 already approved, 0.5 asked" in more.text

    # taken back: the day is a full day again
    back = await app_client.post(f"{L}/{half.json()['id']}/end", json={"from_day": str(WED), "reason": "Came for the whole day"})
    assert back.status_code == 200 and back.json()["status"] == "CANCELLED"
    row = await _row(db_session, team["a"]["id"], WED)
    assert (row.half_off, row.expected_out) == (None, time(15, 0))


async def test_an_unpaid_half_day_is_half_a_day_off_the_pay(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    await _login_admin(app_client)
    r = await app_client.post(f"{L}/record", json={"employee_id": team["b"]["id"], "kind": "UNPAID", "first_day": str(WED), "part": "PM", "reason": "Personal work"})
    assert r.status_code == 201, r.text
    run = await _prepare(app_client)
    s = _slip(run, team, "b")
    (ded,) = [x for x in (await app_client.get(f"{PR}/payslips/{s['id']}")).json()["deduction_lines"] if x["source"] == "UNPAID_LEAVE"]
    assert ded["amount"] == pytest.approx(float(pay_rules.unpaid_deduction(30000, int(s["working_days"]), Decimal("0.5"))), abs=0.01)
    assert "(0.5 day" in ded["label"]


def _two_working_days_ahead():
    """The next Monday-Thursday after today whose next day is in the same month: short leave is applied for in advance,
    and the free minutes are counted per month (MON / TUE above can already be past late in a month)."""
    today = institute_today()
    d = today + timedelta(days=1)
    while d.month == today.month:
        if d.weekday() <= 3:
            return d, d + timedelta(days=1)
        d += timedelta(days=1)
    d = d.replace(day=1)
    while d.weekday() > 3:
        d += timedelta(days=1)
    return d, d + timedelta(days=1)


async def test_short_leave_is_free_up_to_the_month_minutes_then_a_late_mark(app_client, admin_user, db_session):
    MON, TUE = _two_working_days_ahead()  # noqa: N806
    team = await _team(app_client, db_session)
    await _login_admin(app_client)
    assert (await app_client.put(f"{SA}/timings/employees/{team['a']['id']}", json=NINE_TO_THREE)).status_code == 204
    await _as(app_client, team, "a")
    past = await app_client.post(L, data={"kind": "SHORT", "first_day": str(institute_today() - timedelta(days=1)), "short_from": "09:00", "short_to": "10:00",
                                          "reason": "Took my child to school"})
    assert past.status_code == 422 and "in advance" in past.text
    long = await app_client.post(L, data={"kind": "SHORT", "first_day": str(MON), "short_from": "09:00", "short_to": "11:30", "reason": "Too long a short leave"})
    assert long.status_code == 422 and "up to 2 hours" in long.text
    r = await app_client.post(L, data={"kind": "SHORT", "first_day": str(MON), "short_from": "09:00", "short_to": "10:30", "reason": "Child's school meeting"})
    assert r.status_code == 201, r.text
    assert r.json()["description"].startswith("Short leave") and r.json()["days"] == 0
    await _login_admin(app_client)
    assert (await app_client.post(f"{L}/{r.json()['id']}/decide", json={"approve": True})).status_code == 200
    assert (await _row(db_session, team["a"]["id"], MON)).expected_in == time(10, 30)                  # arriving by 10:30 is on time

    # 90 of 120 minutes used: another hour is over, approved but still counted (late / early)
    over = await app_client.post(f"{L}/record", json={"employee_id": team["a"]["id"], "kind": "SHORT", "first_day": str(TUE), "short_from": "14:00",
                                                      "short_to": "15:00", "reason": "Left early for a wedding"})
    assert over.status_code == 201, over.text
    assert over.json()["part"] == "OVER" and over.json()["decision_note"].startswith("Over the 120 free minutes")
    tue = await _row(db_session, team["a"]["id"], TUE)
    assert tue is None or (tue.short_from, tue.expected_out) == (None, time(15, 0))                     # the day is left as it is
    await _as(app_client, team, "a")
    b = (await app_client.get(f"{L}/me")).json()["balances"]
    if MON.month == institute_today().month:                       # the balance shown is this month's
        assert (b["short_used_month"], b["short_free_month"]) == (90, 120)


async def test_a_missed_half_day_is_half_an_absence(app_client, admin_user, db_session):
    from app.employees.models import Employee
    from app.timekeeping.service import TimekeepingService

    yesterday = institute_today() - timedelta(days=1)
    if yesterday.month != institute_today().month:
        pytest.skip("needs yesterday in this month")
    team = await _team(app_client, db_session)
    await _login_admin(app_client)
    assert (await app_client.put(f"{SA}/timings/employees/{team['b']['id']}", json=NINE_TO_THREE)).status_code == 204
    r = await app_client.post(f"{L}/record", json={"employee_id": team["b"]["id"], "kind": "UNPAID", "first_day": str(yesterday), "part": "AM", "reason": "Morning off, never came"})
    assert r.status_code == 201, r.text
    emp = await db_session.get(Employee, uuid.UUID(team["b"]["id"]))
    s = (await TimekeepingService(db_session).summary(THIS, [emp]))[emp.id]
    assert yesterday in s["absent_dates"] and s["absent"] == len(s["absent_dates"]) - 0.5
