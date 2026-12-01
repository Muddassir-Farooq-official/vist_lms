"""Module audit, batch 3 (1.87): approved staff leave can be ended early."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from tests.integration.test_staff_leave import L, MON, TUE, WED, _rules  # noqa: F401
from tests.integration.test_payroll import _as, _team
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio


async def test_approved_leave_can_be_ended_early(app_client, admin_user, db_session):
    from app.timekeeping.models import StaffAttendance

    team = await _team(app_client, db_session)
    await _as(app_client, team, "a")
    r = await app_client.post(L, data={"kind": "UNPAID", "first_day": str(MON), "last_day": str(WED), "reason": "Village visit"})
    assert r.status_code == 201, r.text
    await _login_admin(app_client)
    assert (await app_client.post(f"{L}/{r.json()['id']}/decide", json={"approve": True})).status_code == 200
    short = await app_client.post(f"{L}/{r.json()['id']}/end", json={"from_day": str(TUE), "reason": "Came back early"})
    assert short.status_code == 200, short.text
    assert short.json()["last_day"] == str(MON) and short.json()["days"] == 1 and short.json()["status"] == "APPROVED"
    days = (await db_session.execute(select(StaffAttendance).where(StaffAttendance.employee_id == uuid.UUID(team["a"]["id"]))
                                     .execution_options(populate_existing=True))).scalars().all()
    assert sorted(d.work_date for d in days if d.excused) == [MON]
    whole = await app_client.post(f"{L}/{r.json()['id']}/end", json={"from_day": str(MON), "reason": "Did not go after all"})
    assert whole.json()["status"] == "CANCELLED"
    assert (await app_client.post(f"{L}/{r.json()['id']}/end", json={"reason": "again please"})).status_code == 422
