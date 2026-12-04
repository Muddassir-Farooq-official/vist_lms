"""Date-range timings (e.g. Ramadan): other arrival / leaving times between two dates on the default, a job role's or a
person's timing; relaxation and working days stay; the usual times come back by themselves; a default period marked
"everyone" also covers staff with their own timing, but their own period wins."""
from __future__ import annotations

import pytest

from app.core.config import settings
from tests.integration.test_timekeeping_payroll import ALL_WEEK, LAST, SA, _import, _setup

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)


async def _day(client, emp_id, day):
    d = (await client.get(f"{SA}/month/{emp_id}", params={"month": LAST.isoformat()})).json()
    return next(x for x in d["days"] if x["work_date"] == day.isoformat())


async def test_a_ramadan_timing(app_client, admin_user, db_session):
    t, s, n, codes = await _setup(app_client, db_session)
    assert (await app_client.put(f"{SA}/timings/default", json=ALL_WEEK)).status_code == 204
    assert (await app_client.put(f"{SA}/timings/employees/{s['id']}", json={**ALL_WEEK, "in_time": "08:30", "out_time": "14:00"})).status_code == 204
    d1, d2 = LAST.replace(day=10), LAST.replace(day=20)
    body = {"label": "Ramadan timing", "start_date": str(d1), "end_date": str(d2), "in_time": "08:00", "out_time": "13:00", "everyone": True}
    r = await app_client.post(f"{SA}/timings/default/periods", json=body)
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    # overlapping the same timing: refused; a backwards range and a job role with no timing: refused
    assert (await app_client.post(f"{SA}/timings/default/periods", json={**body, "start_date": str(d2)})).status_code == 422
    assert (await app_client.post(f"{SA}/timings/default/periods", json={**body, "label": "x", "start_date": str(d2), "end_date": str(d1)})).status_code == 422
    listed = (await app_client.get(f"{SA}/timings")).json()
    assert [p["label"] for p in listed["default"]["periods"]] == ["Ramadan timing"]
    role = next(j for j in listed["job_roles"] if j["timing"] is None)
    assert (await app_client.post(f"{SA}/timings/job-roles/{role['job_role_id']}/periods", json=body)).status_code == 422

    inside, outside = LAST.replace(day=12), LAST.replace(day=22)
    await _import(app_client, [(codes["NON"], inside.isoformat(), "08:05", "13:00"),        # on time in Ramadan (default)
                               (codes["STF"], inside.isoformat(), "08:20", "13:00"),        # own timing, but "everyone": 10 late
                               (codes["NON"], outside.isoformat(), "09:00", "17:00")])      # after it: usual times again
    nd, sd, after = await _day(app_client, n["id"], inside), await _day(app_client, s["id"], inside), await _day(app_client, n["id"], outside)
    assert (nd["expected_in"], nd["expected_out"], nd["late_minutes"], nd["early_minutes"]) == ("08:00", "13:00", 0, 0)
    assert (sd["expected_in"], sd["expected_out"], sd["late_minutes"]) == ("08:00", "13:00", 10)
    assert (after["expected_in"], after["expected_out"]) == ("09:00", "17:00")

    # STF's own period wins over the default one
    own = await app_client.post(f"{SA}/timings/employees/{s['id']}/periods", json={**body, "label": "Ramadan (lab)", "in_time": "09:00", "out_time": "14:00", "everyone": True})
    assert own.status_code == 201 and own.json()["everyone"] is False                        # "everyone" is for the default only
    board = {p["name"].split()[0]: p["timing"] for p in (await app_client.get(f"{SA}/board", params={"day": LAST.replace(day=15).isoformat()})).json()["people"]}
    assert (board["STF"]["in_time"], board["STF"]["out_time"]) == ("09:00", "14:00") and board["STF"]["period"]["label"] == "Ramadan (lab)"
    assert (board["NON"]["in_time"], board["NON"]["period"]["label"]) == ("08:00", "Ramadan timing")

    # removed: the usual times again for marks made afterwards
    assert (await app_client.delete(f"{SA}/timings/periods/{pid}")).status_code == 204
    board = {p["name"].split()[0]: p["timing"] for p in (await app_client.get(f"{SA}/board", params={"day": LAST.replace(day=15).isoformat()})).json()["people"]}
    assert (board["NON"]["in_time"], board["NON"]["period"]) == ("09:00", None)
