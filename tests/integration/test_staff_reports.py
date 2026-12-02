"""Staff attendance in detail (1.90): mark everyone / a range present at once (only empty working days, never over a
recorded or excused day), this month's pay worked out with the payroll rules (never saved, and equal to the payroll
once prepared), each person's own month with pay, and the printable month / person / day reports."""
from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.core.clock import institute_today
from app.core.config import settings
from app.payroll.models import PayrollRun
from app.timekeeping.models import StaffAttendance
from tests.integration.test_announcements import _first_login
from tests.integration.test_fees import _login_admin
from tests.integration.test_payroll import _emp
from tests.integration.test_timekeeping_payroll import ALL_WEEK, LAST, LAST_DAYS, SA, _import, _month_rows

pytestmark = pytest.mark.asyncio
WEEKDAYS = {**ALL_WEEK, "working_days": [0, 1, 2, 3, 4]}


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)


async def _two(client, db):
    await _login_admin(client)
    a = await _emp(client, db, "RPA", 60000, "35202-7800001-1", "TEACHER")
    b = await _emp(client, db, "RPB", 30000, "35202-7800002-2", "LIBRARIAN")
    assert (await client.put(f"{SA}/timings/default", json=ALL_WEEK)).status_code == 204
    codes = {p["name"].split()[0]: p["employee_code"] for p in (await client.get(f"{SA}/board")).json()["people"]}
    return a, b, codes


async def test_mark_a_day_present_fills_only_empty_days(app_client, admin_user, db_session):
    a, b, codes = await _two(app_client, db_session)
    day = LAST.replace(day=10)
    # a was late that day; b has nothing recorded
    await _import(app_client, [(codes["RPA"], day.isoformat(), "09:40", "17:05")])
    preview = (await app_client.post(f"{SA}/present/day", json={"day": day.isoformat()})).json()
    assert preview["dry_run"] is True and preview["marked"] == 1 and preview["names"] == ["RPB Z"]
    assert preview["skipped"].get("recorded") == 1
    # nothing saved by the preview
    assert (await db_session.execute(select(func.count()).select_from(StaffAttendance).where(StaffAttendance.work_date == day))).scalar_one() == 1
    done = (await app_client.post(f"{SA}/present/day", json={"day": day.isoformat(), "dry_run": False})).json()
    assert done["marked"] == 1
    board = {p["name"].split()[0]: p for p in (await app_client.get(f"{SA}/board", params={"day": day.isoformat()})).json()["people"]}
    assert board["RPB"]["day"]["check_in"] == "09:00" and board["RPB"]["day"]["check_out"] == "17:00" and board["RPB"]["day"]["source"] == "BULK"
    assert board["RPB"]["day"]["late_minutes"] == 0
    assert board["RPA"]["day"]["check_in"] == "09:40" and board["RPA"]["day"]["late_minutes"] > 0      # the late mark is kept
    again = (await app_client.post(f"{SA}/present/day", json={"day": day.isoformat(), "dry_run": False})).json()
    assert again["marked"] == 0                                                                           # nothing left to fill
    future = await app_client.post(f"{SA}/present/day", json={"day": (institute_today() + timedelta(days=2)).isoformat(), "dry_run": False})
    assert future.status_code == 422


async def test_mark_a_range_present_skips_excused_and_off_days(app_client, admin_user, db_session):
    a, b, codes = await _two(app_client, db_session)
    assert (await app_client.put(f"{SA}/timings/employees/{b['id']}", json=WEEKDAYS)).status_code == 204
    first, last = LAST, LAST.replace(day=LAST_DAYS)
    excused = LAST.replace(day=15)
    assert (await app_client.put(f"{SA}/days/{b['id']}/{excused.isoformat()}", json={"excused": True, "excuse_reason": "Official duty"})).status_code == 200
    r = (await app_client.post(f"{SA}/present/range", json={"employee_id": b["id"], "first_day": first.isoformat(), "last_day": last.isoformat(), "dry_run": False})).json()
    weekdays = sum(1 for n in range(LAST_DAYS) if (first + timedelta(days=n)).weekday() < 5)
    assert r["marked"] == weekdays - (1 if excused.weekday() < 5 else 0)
    assert r["skipped"].get("off", 0) == LAST_DAYS - weekdays
    month = {x["name"].split()[0]: x for x in (await app_client.get(f"{SA}/month", params={"month": LAST.isoformat()})).json()}
    assert month["RPB"]["absent"] == 0 and month["RPB"]["late"] == 0
    detail = (await app_client.get(f"{SA}/month/{b['id']}", params={"month": LAST.isoformat()})).json()
    statuses = {d["work_date"]: d["status"] for d in detail["calendar"]}
    assert statuses[excused.isoformat()] == "EXCUSED"
    too_long = await app_client.post(f"{SA}/present/range", json={"employee_id": b["id"], "first_day": (LAST - timedelta(days=90)).isoformat(), "last_day": last.isoformat()})
    assert too_long.status_code == 422


async def test_pay_estimate_matches_payroll_and_saves_nothing(app_client, admin_user, db_session):
    a, b, codes = await _two(app_client, db_session)
    await _import(app_client, await _month_rows(codes["RPA"], absent={3, 4}, late={6, 7, 8, 9}))
    await _import(app_client, await _month_rows(codes["RPB"]))
    runs_before = (await db_session.execute(select(func.count()).select_from(PayrollRun))).scalar_one()
    est = (await app_client.get(f"{SA}/month-pay", params={"month": LAST.isoformat()})).json()
    assert est["with_pay"] is True and est["pay_is_estimate"] is True
    rows = {r["name"].split()[0]: r for r in est["rows"]}
    pa = rows["RPA"]["pay"]
    assert pa["source"] == "ESTIMATE" and pa["base_salary"] == 60000
    assert pa["attendance_deduction"] > 0 and pa["net"] < pa["gross"]
    assert rows["RPB"]["pay"]["attendance_deduction"] == 0
    assert est["totals"]["net"] == pytest.approx(pa["net"] + rows["RPB"]["pay"]["net"] + sum(
        r["pay"]["net"] for k, r in rows.items() if k not in ("RPA", "RPB") and r["pay"]))
    assert (await db_session.execute(select(func.count()).select_from(PayrollRun))).scalar_one() == runs_before     # nothing saved
    # once payroll is prepared, the same figures come from it
    run = (await app_client.post("/api/v1/payroll/runs", json={"month": LAST.isoformat()})).json()
    after = {r["name"].split()[0]: r for r in (await app_client.get(f"{SA}/month-pay", params={"month": LAST.isoformat()})).json()["rows"]}
    assert after["RPA"]["pay"]["source"] == "PAYROLL" and after["RPA"]["pay"]["status"] == "DRAFT"
    assert after["RPA"]["pay"]["net"] == pytest.approx(pa["net"]) and after["RPA"]["pay"]["gross"] == pytest.approx(pa["gross"])
    assert run["id"]


async def test_staff_see_their_own_month_and_pay(app_client, admin_user, db_session):
    a, b, codes = await _two(app_client, db_session)
    await _import(app_client, await _month_rows(codes["RPB"], absent={5}, late={6}))
    pw = await _first_login(app_client, b["username"], b["pw"])
    me = (await app_client.get(f"{SA}/me/pay", params={"month": LAST.isoformat()})).json()
    assert me["name"].startswith("RPB") and me["summary"]["absent"] == 1 and me["summary"]["late"] == 1
    assert me["pay"]["base_salary"] == 30000 and me["pay"]["source"] == "ESTIMATE" and me["pay"]["net"] <= me["pay"]["gross"]
    cal = {d["work_date"]: d["status"] for d in me["calendar"]}
    assert cal[LAST.replace(day=5).isoformat()] == "ABSENT" and cal[LAST.replace(day=6).isoformat()] == "LATE"
    page = await app_client.get(f"{SA}/me/print", params={"month": LAST.isoformat()})
    assert page.status_code == 200 and "RPB Z" in page.text and "After deductions" in page.text
    # a member of staff cannot print or read anyone else's figures, or mark anyone present
    assert (await app_client.get(f"{SA}/print/month", params={"month": LAST.isoformat()})).status_code == 403
    assert (await app_client.get(f"{SA}/month-pay", params={"month": LAST.isoformat()})).status_code == 403
    assert (await app_client.post(f"{SA}/present/day", json={"day": LAST.isoformat(), "dry_run": False})).status_code == 403
    assert pw


async def test_printable_reports(app_client, admin_user, db_session):
    a, b, codes = await _two(app_client, db_session)
    await _import(app_client, await _month_rows(codes["RPA"], absent={3}, late={6}))
    month = await app_client.get(f"{SA}/print/month", params={"month": LAST.isoformat()})
    assert month.status_code == 200 and month.headers["content-type"].startswith("text/html")
    assert "default-src 'none'" in month.headers["content-security-policy"]
    assert "RPA Z" in month.text and "Actual salary" in month.text and "After deductions" in month.text and "<script>" not in month.text
    one = await app_client.get(f"{SA}/print/employee/{a['id']}", params={"month": LAST.isoformat()})
    assert one.status_code == 200 and "Absent" in one.text and "Basic salary" in one.text
    day = await app_client.get(f"{SA}/print/day", params={"day": LAST.replace(day=6).isoformat()})
    assert day.status_code == 200 and "RPA Z" in day.text and "Signature" in day.text
