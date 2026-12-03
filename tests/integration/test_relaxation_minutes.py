"""1.96.0: late / early minutes are counted from the end of the relaxation, and migration e5a7c9e1f3b5 re-checks unpaid
months once against each person's current relaxation (approved / paid months untouched)."""
from __future__ import annotations

import importlib.util
import uuid

import pytest
from sqlalchemy import select, update

from app.core.config import settings
from app.timekeeping.models import StaffAttendance
from tests.integration.test_timekeeping_payroll import LAST, PR, SA, _import, _month_rows, _setup

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)


def _run_migration(sync_conn):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    spec = importlib.util.spec_from_file_location("m", "migrations/versions/e5a7c9e1f3b5_recheck_relaxation.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with Operations.context(MigrationContext.configure(sync_conn)):
        mod.upgrade()


async def test_minutes_after_the_relaxation_and_the_one_time_recheck(app_client, admin_user, db_session):
    t, s, n, codes = await _setup(app_client, db_session)
    for code in (codes["TCH"], codes["NON"]):
        await _import(app_client, await _month_rows(code))
    await _import(app_client, await _month_rows(codes["STF"]))
    d1, d2 = LAST.replace(day=10), LAST.replace(day=11)
    # 09:22 with 10 minutes' relaxation is 12 minutes late; leaving 16:40 with 5 minutes is 15 minutes early
    r = await app_client.put(f"{SA}/days/{s['id']}/{d1}", json={"check_in": "09:22", "check_out": "16:40"})
    assert (r.json()["day"]["late_minutes"], r.json()["day"]["early_minutes"]) == (12, 15)

    # a day marked before the relaxation existed (stored relaxation 0, counted from 09:00)
    r = await app_client.put(f"{SA}/days/{s['id']}/{d2}", json={"check_in": "09:08", "check_out": "17:00"})
    sid = uuid.UUID(s["id"])
    await db_session.execute(update(StaffAttendance).where(StaffAttendance.employee_id == sid, StaffAttendance.work_date.in_([d1, d2]))
                             .values(grace_in_minutes=0, grace_out_minutes=0))
    await db_session.execute(update(StaffAttendance).where(StaffAttendance.employee_id == sid, StaffAttendance.work_date == d2).values(late_minutes=8))
    await db_session.execute(update(StaffAttendance).where(StaffAttendance.employee_id == sid, StaffAttendance.work_date == d1).values(late_minutes=22, early_minutes=20))
    await db_session.commit()

    conn = await db_session.connection()
    await conn.run_sync(_run_migration)
    await db_session.commit()
    db_session.expire_all()
    rows = {r.work_date: r for r in (await db_session.execute(select(StaffAttendance).where(StaffAttendance.employee_id == sid,
                                                                                             StaffAttendance.work_date.in_([d1, d2])))).scalars()}
    assert (rows[d2].late_minutes, rows[d2].grace_in_minutes) == (0, 10)                       # within the relaxation: on time
    assert (rows[d1].late_minutes, rows[d1].early_minutes) == (12, 15)

    # an approved month is never changed by the re-check
    run = (await app_client.post(f"{PR}/runs", json={"month": LAST.isoformat(), "working_days": 26})).json()
    from tests.integration.test_timekeeping_payroll import _approve
    assert (await _approve(app_client, run["id"])).status_code == 200
    await db_session.execute(update(StaffAttendance).where(StaffAttendance.employee_id == sid, StaffAttendance.work_date == d2).values(late_minutes=8, grace_in_minutes=0))
    await db_session.commit()
    conn = await db_session.connection()
    await conn.run_sync(_run_migration)
    await db_session.commit()
    db_session.expire_all()
    row = (await db_session.execute(select(StaffAttendance).where(StaffAttendance.employee_id == sid, StaffAttendance.work_date == d2))).scalars().one()
    assert row.late_minutes == 8


async def test_new_times_for_days_already_marked_when_asked(app_client, admin_user, db_session):
    """Aisha: marked under 08:30-14:00 with no relaxation, then her timing is set to 08:30-13:00 with 5 / 30 minutes.
    Without the tick box only the relaxation reaches earlier days; with it, the times do too."""
    from tests.integration.test_timekeeping_payroll import ALL_WEEK

    t, s, n, codes = await _setup(app_client, db_session)
    old = {**ALL_WEEK, "in_time": "08:30", "out_time": "14:00", "grace_in_minutes": 0, "grace_out_minutes": 0}
    assert (await app_client.put(f"{SA}/timings/employees/{s['id']}", json=old)).status_code == 204
    day = LAST.replace(day=2)
    r = await app_client.put(f"{SA}/days/{s['id']}/{day}", json={"check_in": "08:35", "check_out": "12:58"})
    assert (r.json()["day"]["late_minutes"], r.json()["day"]["early_minutes"]) == (5, 62)

    new = {**old, "out_time": "13:00", "grace_in_minutes": 5, "grace_out_minutes": 30}
    assert (await app_client.put(f"{SA}/timings/employees/{s['id']}", json=new)).status_code == 204
    d = (await app_client.get(f"{SA}/month/{s['id']}", params={"month": LAST.isoformat()})).json()
    row = next(x for x in d["days"] if x["work_date"] == day.isoformat())
    assert (row["expected_out"], row["late_minutes"], row["early_minutes"]) == ("14:00", 0, 32)     # relaxation only

    assert (await app_client.put(f"{SA}/timings/employees/{s['id']}", json={**new, "apply_to_marked": True})).status_code == 204
    d = (await app_client.get(f"{SA}/month/{s['id']}", params={"month": LAST.isoformat()})).json()
    row = next(x for x in d["days"] if x["work_date"] == day.isoformat())
    assert (row["expected_out"], row["late_minutes"], row["early_minutes"]) == ("13:00", 0, 0)
