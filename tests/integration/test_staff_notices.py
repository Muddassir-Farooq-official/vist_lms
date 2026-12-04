"""Staff are told: marked late / leaving early the same day (with this month's count and the every-N rule), and their
salary being held back when the month is paid, and paid later."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.core.clock import institute_today
from app.core.config import settings
from app.employees.models import Employee
from app.notifications.models import Notification
from tests.integration.test_payroll import PR, TODAY, _approve as _approve_run, _as, _login_admin as _admin, _prepare, _slip, _team
from tests.integration.test_timekeeping_payroll import SA, _setup

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _rules(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)
    monkeypatch.setattr(settings, "payroll_late_marks_per_day", 4)
    monkeypatch.setattr(settings, "payroll_attendance_deductions", 1)


async def _titles(db, user_id, start=""):
    db.expire_all()
    return [n.title for n in (await db.execute(select(Notification).where(Notification.user_id == user_id).order_by(Notification.created_at))).scalars() if n.title.startswith(start)]


async def test_marked_late_today(app_client, admin_user, db_session):
    t, s, n, codes = await _setup(app_client, db_session)
    early_day = {"in_time": "00:01", "out_time": "23:58", "grace_in_minutes": 0, "grace_out_minutes": 0, "working_days": [0, 1, 2, 3, 4, 5, 6]}
    assert (await app_client.put(f"{SA}/timings/employees/{s['id']}", json=early_day)).status_code == 204
    uid = (await db_session.get(Employee, uuid.UUID(s["id"]))).user_id
    today, yesterday = institute_today(), institute_today() - timedelta(days=1)
    assert (await app_client.put(f"{SA}/days/{s['id']}/{yesterday}", json={"check_in": "00:09"})).status_code == 200
    assert await _titles(db_session, uid, "Marked") == []                                       # not for an earlier day
    r = await app_client.put(f"{SA}/days/{s['id']}/{today}", json={"check_in": "00:06"})
    assert r.status_code == 200, r.text
    ts = await _titles(db_session, uid, "Marked")
    assert ts == ["Marked late today (5 min)"]
    msg = (await db_session.execute(select(Notification.message).where(Notification.user_id == uid, Notification.title.like("Marked%")))).scalar_one()
    assert ("2 late / early marks this month" in msg or today.day == 1) and "Every 4" in msg
    assert (await app_client.put(f"{SA}/days/{s['id']}/{today}", json={"check_in": "00:08"})).status_code == 200
    assert await _titles(db_session, uid, "Marked") == ["Marked late today (5 min)"]            # still late: not told twice


async def test_held_salary_is_explained_and_its_payment_told(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    await _as(app_client, team, "officer")
    run = await _prepare(app_client)
    b = _slip(run, team, "b")
    await app_client.patch(f"{PR}/runs/{run['id']}/payslips/{b['id']}", json={"held": True, "held_reason": "Documents incomplete."})
    await _admin(app_client)
    await _approve_run(app_client, run["id"])
    await _as(app_client, team, "officer")
    assert (await app_client.post(f"{PR}/runs/{run['id']}/pay", json={"payment_method": "CASH", "paid_date": str(TODAY - timedelta(days=1))})).status_code == 200
    user_b = (await db_session.get(Employee, uuid.UUID(team["b"]["id"]))).user_id
    ts = await _titles(db_session, user_b)
    assert any(x.endswith("salary is held back") for x in ts) and not any("slip" in x and "is ready" in x for x in ts)
    await _admin(app_client)
    r = await app_client.post(f"{PR}/runs/{run['id']}/payslips/{b['id']}/release", json={"payment_method": "CASH", "paid_date": str(TODAY)})
    assert r.status_code == 200, r.text
    assert any(x.endswith("salary has been paid") for x in await _titles(db_session, user_b))
