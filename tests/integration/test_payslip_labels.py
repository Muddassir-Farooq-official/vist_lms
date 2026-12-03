"""Small wording fixes (1.95.0): a held payslip in a paid month is "Held – not paid yet" (not "Paid") until it is paid
on its own, then shows the date it was paid; amounts in words never say "Rupees Rupees"."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.employees.models import Employee
from app.fees.challan_pdf import amount_in_words
from app.payroll.estimate import month_pay
from tests.integration.test_payroll import PR, THIS, TODAY, _approve, _as, _login_admin, _prepare, _slip, _team

pytestmark = pytest.mark.asyncio


def test_amount_in_words():
    assert amount_in_words(45230) == "Rupees Forty Five Thousand Two Hundred Thirty Only"
    assert amount_in_words(0.5) == "Fifty Paisa Only"
    assert amount_in_words(0) == "Zero Rupees Only"
    assert "Rupees Rupees" not in amount_in_words(1250.75)


async def test_a_held_payslip_is_held_not_paid_until_paid_on_its_own(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    await _as(app_client, team, "officer")
    run = await _prepare(app_client)
    b = _slip(run, team, "b")
    await app_client.patch(f"{PR}/runs/{run['id']}/payslips/{b['id']}", json={"held": True, "held_reason": "Documents incomplete."})
    await _login_admin(app_client)
    await _approve(app_client, run["id"])
    await _as(app_client, team, "officer")
    await app_client.post(f"{PR}/runs/{run['id']}/pay", json={"payment_method": "CASH", "paid_date": str(TODAY - timedelta(days=1))})

    emp_b = await db_session.get(Employee, uuid.UUID(team["b"]["id"]))
    emp_a = await db_session.get(Employee, uuid.UUID(team["a"]["id"]))
    pay = await month_pay(db_session, THIS, [emp_a, emp_b])
    assert pay[emp_a.id]["status_label"] == "Paid"
    assert pay[emp_b.id]["status_label"] == "Held – not paid yet" and pay[emp_b.id]["held"] is True

    later = TODAY
    await _login_admin(app_client)
    r = await app_client.post(f"{PR}/runs/{run['id']}/payslips/{b['id']}/release", json={"payment_method": "CASH", "paid_date": str(later)})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    emp_b = (await db_session.execute(select(Employee).where(Employee.id == uuid.UUID(team["b"]["id"])))).scalars().one()
    pay = await month_pay(db_session, THIS, [emp_b])
    assert pay[emp_b.id]["status_label"] == f"Paid separately on {later:%d %b %Y}" and pay[emp_b.id]["held"] is False
    await _as(app_client, team, "b")
    mine = (await app_client.get(f"{PR}/me")).json()
    assert [m["paid_date"] for m in mine] == [str(later)]
