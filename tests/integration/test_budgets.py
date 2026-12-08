"""Budget vs actual: a yearly budget per expense category; an expense that would go over it waits for an administrator,
marked over budget; the Budget vs actual report shows budget to date, spent, over / under and what is left."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.accounts.budgets import fy_start_for
from app.core.clock import institute_today
from app.notifications.models import Notification
from tests.integration.test_accounts import A, _as_officer, _cat, _officer, _quiet as _quiet, _spend  # noqa: F401
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio


async def test_over_budget_waits_for_approval_and_the_report_adds_up(app_client, admin_user, db_session):
    fy = fy_start_for(institute_today()).year
    officer = await _officer(app_client, db_session)
    await _login_admin(app_client)
    fuel = await _cat(app_client, "EXPENSE", "fuel")
    assert (await app_client.put(f"{A}/budgets", json={"fy": fy, "category_id": fuel["id"], "amount": 30000})).status_code == 200
    await _as_officer(app_client, officer)
    assert (await app_client.put(f"{A}/budgets", json={"fy": fy, "category_id": fuel["id"], "amount": 99})).status_code == 403   # administrators set them

    first = await _spend(app_client, fuel["id"], amount="20000")
    assert first.status_code == 201 and first.json()["status"] == "APPROVED"
    second = await _spend(app_client, fuel["id"], amount="15000")                   # 35,000 > 30,000
    assert second.status_code == 201 and second.json()["status"] == "PENDING_APPROVAL"
    told = (await db_session.execute(select(Notification).where(Notification.title.like("Expense waiting for approval (over budget)%")))).scalars().all()
    assert told and "budget for the year (Rs. 30,000; Rs. 20,000 already used, Rs. 35,000 with this)" in told[0].message

    await _login_admin(app_client)
    b = (await app_client.get(f"{A}/budgets", params={"fy": fy})).json()
    row = next(r for r in b["rows"] if r["category_id"] == fuel["id"])
    assert (row["budget"], row["spent"], row["remaining"], row["over"]) == (30000.0, 20000.0, 10000.0, False)     # pending is not spent yet
    rep = (await app_client.get("/api/v1/report-center/run/accounts.budget_vs_actual", params={"fy_start": fy})).json()
    line = next(r for r in rep["rows"] if r["category"] == fuel["name"])
    assert line["budget"] == 30000 and line["spent"] == 20000 and line["used"] == "66.7%"
    assert (await app_client.put(f"{A}/budgets", json={"fy": fy, "category_id": fuel["id"], "amount": None})).status_code == 200   # cleared
    assert next(r for r in (await app_client.get(f"{A}/budgets", params={"fy": fy})).json()["rows"] if r["category_id"] == fuel["id"])["budget"] is None
