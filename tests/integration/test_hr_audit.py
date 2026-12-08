"""HR audit: the salary bank account is not changed quietly or for oneself; nobody changes their own pay while another
administrator could; a leaver's last payslip takes back the whole salary advance and shows what is still owed."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select, update

from app.employees.models import Employee
from app.notifications.models import Notification
from tests.integration.test_access_control import _person
from tests.integration.test_fees import _login, _login_admin
from tests.integration.test_payroll import PR, TODAY, _advance, _as, _prepare, _slip, _team
from tests.integration.test_payroll import _quiet as _quiet  # noqa: F401

pytestmark = pytest.mark.asyncio
E = "/api/v1/employees"


async def _titles(db, user_id, like):
    db.expire_all()
    return [n.title for n in (await db.execute(select(Notification).where(Notification.user_id == uuid.UUID(str(user_id)), Notification.title.like(like)))).scalars()]


async def test_the_salary_bank_account_is_never_changed_quietly(app_client, admin_user, db_session):
    staff = await _person(app_client, db_session, "BKS", "STAFF", "35202-8900001-1")
    adm2 = await _person(app_client, db_session, "BKA", "ADMIN", "35202-8900002-2")
    await _login_admin(app_client)
    new = {"bank_name": "HBL", "bank_account_title": "Staff One", "bank_iban": "PK13HABB0000001123456702"}
    bare = await app_client.patch(f"{E}/{staff['emp']}", json=new)
    assert bare.status_code == 422 and "Confirm you checked it with the employee" in bare.text
    ok = await app_client.patch(f"{E}/{staff['emp']}", json={**new, "bank_checked": True})
    assert ok.status_code == 200, ok.text
    assert await _titles(db_session, staff["user_id"], "Your salary bank account was changed") == ["Your salary bank account was changed"]
    assert await _titles(db_session, adm2["user_id"], "Bank account changed:%") != []
    same = await app_client.patch(f"{E}/{staff['emp']}", json={**new, "contact_no": "03001112233"})                   # unchanged bank: no question
    assert same.status_code == 200, same.text

    await _login(app_client, adm2["username"], adm2["pw"])                                                            # an administrator, own account
    own = await app_client.patch(f"{E}/{adm2['emp']}", json={**new, "bank_iban": "PK85HABB0000009999999999", "bank_checked": True})
    assert own.status_code == 422 and "My profile" in own.text


async def test_nobody_changes_their_own_pay_and_every_change_is_told(app_client, admin_user, db_session):
    adm2 = await _person(app_client, db_session, "PYA", "ADMIN", "35202-8900003-3")
    staff = await _person(app_client, db_session, "PYS", "STAFF", "35202-8900004-4")
    await _login(app_client, adm2["username"], adm2["pw"])
    mine = await app_client.post(f"{E}/{adm2['emp']}/salary", json={"amount": 250000, "effective_from": str(TODAY.replace(day=1)), "reason": "Raise for myself"})
    assert mine.status_code == 422 and "another administrator" in mine.text
    bonus = await app_client.post(f"{E}/{adm2['emp']}/bonuses", json={"amount": 50000, "reason": "Bonus for myself"})
    assert bonus.status_code == 422
    other = await app_client.post(f"{E}/{staff['emp']}/salary", json={"amount": 45000, "effective_from": str(TODAY.replace(day=1)), "reason": "Agreed on joining"})
    assert other.status_code == 200, other.text
    await _login_admin(app_client)
    me = (await app_client.get("/api/v1/auth/me")).json()
    assert any(t.startswith("Pay changed:") for t in await _titles(db_session, me["id"], "Pay changed:%"))


async def test_a_leavers_last_payslip_takes_back_the_whole_advance(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    await _advance(app_client, team, {"employee_id": team["a"]["id"], "amount": 12000, "monthly_recovery": 2000, "reason": "Family medical expense",
                                      "payment_method": "CASH", "granted_on": str(TODAY)})
    await db_session.execute(update(Employee).where(Employee.id == uuid.UUID(team["a"]["id"])).values(left_on=TODAY))
    await db_session.commit()
    run = await _prepare(app_client)
    await _as(app_client, team, "officer")
    lines = (await app_client.get(f"{PR}/payslips/{_slip(run, team, 'a')['id']}")).json()["deduction_lines"]
    adv = next(x for x in lines if x["source"] == "ADVANCE")
    assert adv["amount"] == 12000.0 and "last payslip" in adv["label"] and "STILL OWED" not in adv["label"]
