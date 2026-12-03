"""A bonus given after the month's payroll draft was prepared goes onto that draft at once (it used to appear only after
Recalculate); with the month already approved it goes to the next payroll, and the answer says which."""
from __future__ import annotations

import pytest

from tests.integration.test_payroll import PR, _approve, _as, _login_admin, _prepare, _slip, _team

pytestmark = pytest.mark.asyncio


async def _bonus_lines(client, slip_id):
    return [(l["amount"], l["label"]) for l in (await client.get(f"{PR}/payslips/{slip_id}")).json()["earnings"] if l["source"] == "BONUS"]


async def test_a_bonus_reaches_the_open_draft_at_once(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    a = team["a"]["id"]
    await _login_admin(app_client)
    early = (await app_client.post(f"/api/v1/employees/{a}/bonuses", json={"amount": 1000, "reason": "Before payroll"})).json()
    assert "when the" in early["payroll_note"] and "prepared" in early["payroll_note"]

    await _as(app_client, team, "officer")
    run = await _prepare(app_client)
    slip = _slip(run, team, "a")
    assert [x[0] for x in await _bonus_lines(app_client, slip["id"])] == [1000.0]

    await _login_admin(app_client)
    r = await app_client.post(f"/api/v1/employees/{a}/bonuses", json={"amount": 5000, "reason": "Best results this term"})
    assert r.status_code == 201 and r.json()["payroll_note"].startswith("Added to"), r.text
    await _as(app_client, team, "officer")
    assert sorted(x[0] for x in await _bonus_lines(app_client, slip["id"])) == [1000.0, 5000.0]
    detail = (await app_client.get(f"{PR}/runs/{run['id']}")).json()
    assert next(s for s in detail["payslips"] if s["id"] == slip["id"])["gross"] == slip["gross"] + 5000
    assert detail["total_gross"] == run["total_gross"] + 5000

    # the month approved: a new bonus waits for the next payroll
    await _login_admin(app_client)
    assert (await _approve(app_client, run["id"])).status_code == 200
    later = (await app_client.post(f"/api/v1/employees/{a}/bonuses", json={"amount": 700, "reason": "After approval"})).json()
    assert "already approved" in later["payroll_note"] and "paid with the" in later["payroll_note"]
    await _as(app_client, team, "officer")
    assert sorted(x[0] for x in await _bonus_lines(app_client, slip["id"])) == [1000.0, 5000.0]
