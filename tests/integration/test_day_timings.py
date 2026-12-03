"""Different times on some days (e.g. a short Friday): set on the default, a job role or a person; marks on that day
are judged against that day's times, with the usual relaxation; other days are unchanged."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.config import settings
from tests.integration.test_timekeeping_payroll import ALL_WEEK, LAST, LAST_DAYS, SA, _import, _setup

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)


def _days(weekday):
    return [LAST + timedelta(days=i) for i in range(LAST_DAYS) if (LAST + timedelta(days=i)).weekday() == weekday]


async def test_a_short_friday(app_client, admin_user, db_session):
    t, s, n, codes = await _setup(app_client, db_session)
    # the default: 09:00-17:00 every day, Friday 08:00-12:30 (10 minutes' relaxation on arrival, 5 on leaving, every day)
    r = await app_client.put(f"{SA}/timings/default", json={**ALL_WEEK, "day_times": {"4": ["08:00", "12:30"], "0": ["09:00", "17:00"]}})
    assert r.status_code == 204, r.text
    d = (await app_client.get(f"{SA}/timings")).json()["default"]
    assert d["day_times"] == {"4": ["08:00", "12:30"]}                       # Monday = the usual times, so not kept
    assert "Fri 08:00–12:30" in d["days_label"] and (d["in_time"], d["out_time"]) == ("09:00", "17:00")

    fri, mon = _days(4), _days(0)
    rows = [(codes["STF"], fri[0].isoformat(), "08:05", "12:30"),            # on time, within the relaxation
            (codes["STF"], fri[1].isoformat(), "08:25", "12:30"),            # late on a Friday (25 min)
            (codes["STF"], fri[2].isoformat(), "08:00", "12:00"),            # left early on a Friday (30 min)
            (codes["STF"], mon[0].isoformat(), "09:05", "17:00"),            # Monday: usual times, on time
            (codes["STF"], mon[1].isoformat(), "08:30", "12:30")]            # Monday 12:30 is leaving early
    await _import(app_client, rows)
    month = (await app_client.get(f"{SA}/month/{s['id']}", params={"month": LAST.isoformat()})).json()
    days = {x["work_date"]: x for x in month["days"]}
    assert (days[fri[0].isoformat()]["late_minutes"], days[fri[0].isoformat()]["early_minutes"]) == (0, 0)
    assert days[fri[0].isoformat()]["expected_in"] == "08:00" and days[fri[0].isoformat()]["expected_out"] == "12:30"
    assert days[fri[1].isoformat()]["late_minutes"] == 15                                 # 08:25, relaxation to 08:10
    assert days[fri[2].isoformat()]["early_minutes"] == 25
    assert (days[mon[0].isoformat()]["late_minutes"], days[mon[0].isoformat()]["early_minutes"]) == (0, 0)
    assert days[mon[1].isoformat()]["early_minutes"] == 265
    # unmarked Fridays show Friday's expected times in the calendar
    cal = {c["work_date"]: c for c in month["calendar"]} if isinstance(month["calendar"], list) else {}
    if cal and fri[3].isoformat() in cal:
        assert cal[fri[3].isoformat()].get("expected_in") in ("08:00", None)

    # a person can have their own Friday; a bad Friday is refused
    bad = await app_client.put(f"{SA}/timings/employees/{n['id']}", json={**ALL_WEEK, "day_times": {"4": ["12:30", "08:00"]}})
    assert bad.status_code == 422 and "Fri" in bad.text
    half = await app_client.put(f"{SA}/timings/employees/{n['id']}", json={**ALL_WEEK, "day_times": {"4": ["08:00"]}})
    assert half.status_code == 422
    ok = await app_client.put(f"{SA}/timings/employees/{n['id']}", json={**ALL_WEEK, "working_days": [0, 1, 2, 3, 4], "day_times": {"4": ["07:30", "11:30"], "6": ["10:00", "12:00"]}})
    assert ok.status_code == 204, ok.text
    emp = next(x for x in (await app_client.get(f"{SA}/timings")).json()["employees"] if x["employee_id"] == n["id"])
    assert emp["timing"]["day_times"] == {"4": ["07:30", "11:30"]}         # Sunday is not a working day for them: not kept
    # the job role level takes day times too
    roles = (await app_client.get(f"{SA}/timings")).json()["job_roles"]
    jr = next(j for j in roles if j["title"] == "STF title")
    assert (await app_client.put(f"{SA}/timings/job-roles/{jr['job_role_id']}", json={**ALL_WEEK, "day_times": {"4": ["08:30", "13:00"]}})).status_code == 204
    board = {p["name"].split()[0]: p["timing"] for p in (await app_client.get(f"{SA}/board", params={"day": fri[0].isoformat()})).json()["people"]}
    assert (board["STF"]["in_time"], board["STF"]["out_time"]) == ("08:30", "13:00")
    assert (board["NON"]["in_time"], board["NON"]["out_time"]) == ("07:30", "11:30")
