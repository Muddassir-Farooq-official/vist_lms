"""Arrears: a basic salary changed for a month whose payroll is already approved / paid is settled on the next payroll -- an
"Arrears for <month>" earning for a raise, a "Recovery for <month>" deduction when it was lowered -- exactly once."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from app.payroll import rules
from tests.integration.test_payroll import PR, THIS, _as, _login_admin, _prepare, _slip, _team
from tests.integration.test_timekeeping_payroll import _approve

pytestmark = pytest.mark.asyncio

LAST = (THIS - timedelta(days=1)).replace(day=1)
LAST2 = (LAST - timedelta(days=1)).replace(day=1)
LINKED = ("BASE", "ABSENT", "LATE", "UNPAID", "UNPAID_LEAVE")


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)


async def _detail(client, slip_id):
    return (await client.get(f"{PR}/payslips/{slip_id}")).json()


def _linked(d) -> Decimal:
    return sum((Decimal(str(e["amount"])) for e in d["earnings"] if e["source"] in LINKED), Decimal(0)) - \
        sum((Decimal(str(e["amount"])) for e in d["deduction_lines"] if e["source"] in LINKED), Decimal(0))


def _arrears(d):
    return [("E", e["label"], e["amount"]) for e in d["earnings"] if e["source"] == "ARREARS"] + \
           [("D", e["label"], e["amount"]) for e in d["deduction_lines"] if e["source"] == "ARREARS"]


async def _run(client, team, month):
    await _as(client, team, "officer")
    return await _prepare(client, month)


async def _set_salary(client, team, amount, start):
    await _login_admin(client)
    r = await client.post(f"/api/v1/employees/{team['a']['id']}/salary", json={"amount": amount, "effective_from": str(start), "reason": "Raise agreed"})
    assert r.status_code == 200, r.text


async def test_a_raise_dated_back_is_paid_as_arrears_once_and_a_cut_is_recovered(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    old = await _run(app_client, team, LAST2)
    await _login_admin(app_client)
    assert (await _approve(app_client, old["id"])).status_code == 200
    paid_slip = await _detail(app_client, _slip(old, team, "a")["id"])
    linked = _linked(paid_slip)
    assert paid_slip["base_salary"] == 60000.0 and linked > 0

    # raised to 66,000 from two months back: allowed now (no longer refused); the approved payslip keeps 60,000
    await _set_salary(app_client, team, 66000, LAST2)
    assert (await _detail(app_client, paid_slip["id"]))["base_salary"] == 60000.0

    # the next payroll (last month) pays the difference for that month
    run = await _run(app_client, team, LAST)
    await _login_admin(app_client)
    d = await _detail(app_client, _slip(run, team, "a")["id"])
    due = rules.q2(linked * Decimal(66000) / Decimal(60000) - linked)
    assert _arrears(d) == [("E", f"Arrears for {LAST2:%B %Y} (basic Rs. 60,000 → Rs. 66,000)", float(due))]
    assert d["base_salary"] == 66000.0
    assert _slip(run, team, "b")["gross"] == (await _detail(app_client, _slip(run, team, "b")["id"]))["gross"]   # others untouched
    assert not _arrears(await _detail(app_client, _slip(run, team, "b")["id"]))
    # recalculating the draft does not add it twice
    run = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    assert len(_arrears(await _detail(app_client, _slip(run, team, "a")["id"]))) == 1
    assert (await _approve(app_client, run["id"])).status_code == 200
    last_linked = _linked(await _detail(app_client, _slip(run, team, "a")["id"]))

    # this month: already settled, nothing more
    now = await _run(app_client, team, THIS)
    await _login_admin(app_client)
    assert _arrears(await _detail(app_client, _slip(now, team, "a")["id"])) == []

    # then corrected down to 63,000 from the same date: what was overpaid is recovered on the open draft, for both months
    await _set_salary(app_client, team, 63000, LAST2)
    now = (await app_client.post(f"{PR}/runs/{now['id']}/recalculate")).json()
    d = await _detail(app_client, _slip(now, team, "a")["id"])
    back2 = rules.q2(linked * Decimal(63000) / Decimal(60000) - linked - due)               # paid 66,000-worth, owed 63,000-worth
    back1 = rules.q2(last_linked * Decimal(63000) / Decimal(66000) - last_linked)
    assert _arrears(d) == [("D", f"Recovery for {LAST2:%B %Y} (basic Rs. 60,000 → Rs. 63,000)", float(-back2)),
                           ("D", f"Recovery for {LAST:%B %Y} (basic Rs. 66,000 → Rs. 63,000)", float(-back1))]
    assert d["base_salary"] == 63000.0


def test_the_salary_in_force_in_a_month():
    from datetime import date

    h = [(date(2026, 1, 1), date(2026, 3, 1), 50000), (date(2026, 3, 1), date(2026, 2, 28), 70000),      # replaced by a correction
         (date(2026, 3, 1), None, 55000)]
    assert rules.salary_in_month(h, date(2026, 2, 1)) == Decimal(50000)
    assert rules.salary_in_month(h, date(2026, 3, 1)) == Decimal(55000)
    assert rules.salary_in_month(h, date(2025, 12, 1)) is None
