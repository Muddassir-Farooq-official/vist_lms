"""Access control: ready-made roles keep recording and approving apart; approval notices reach whoever holds the
approving right; IT support resets sign-ins but never an administrator's (nor does anyone with "Edit staff")."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.notifications.models import Notification
from tests.integration.test_access_control import A, _person
from tests.integration.test_accounts import _cat, _quiet as _quiet, _spend  # noqa: F401
from tests.integration.test_fees import _login, _login_admin

pytestmark = pytest.mark.asyncio


async def _role_from(client, key):
    t = next(x for x in (await client.get(f"{A}/templates")).json() if x["key"] == key)
    r = await client.post(f"{A}/roles", json={"name": t["name"], "description": t["description"], "rights": t["rights"]})
    assert r.status_code == 201, r.text
    return t, r.json()["code"]


async def _give(client, person, code):
    assert (await client.put(f"{A}/employees/{person['emp']}/roles", json={"extra_roles": [code]})).json()["done"] is True


async def test_the_ready_made_roles_keep_recording_and_approving_apart(app_client, admin_user, db_session):
    await _login_admin(app_client)
    tpls = {t["key"]: set(t["rights"]) for t in (await app_client.get(f"{A}/templates")).json()}
    assert len(tpls) == 14
    assert "account.record" in tpls["accountant"] and "account.approve" not in tpls["accountant"]
    assert "account.approve" in tpls["finance_manager"] and "account.record" not in tpls["finance_manager"]
    assert "salary.manage" in tpls["payroll_officer"] and "payroll.approve" not in tpls["payroll_officer"]
    assert not tpls["hr_officer"] & {"salary.manage", "bonus.manage", "payroll.manage"}
    assert "marks.enter" in tpls["exam_clerk"] and not tpls["exam_clerk"] & {"result.approve", "marks.publish"}
    assert tpls["admission_desk"] >= {"student.create", "enrollment.manage"}
    assert tpls["it_support"] == {"account.support", "employee.view", "student.lookup"}


async def test_an_expense_waiting_is_told_to_a_finance_manager_too(app_client, admin_user, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "expense_approval_limit", 1000.0)
    fm = await _person(app_client, db_session, "FMG", "STAFF", "35202-8100001-1")
    acc = await _person(app_client, db_session, "ACT", "STAFF", "35202-8100002-2")
    await _login_admin(app_client)
    _t, fm_role = await _role_from(app_client, "finance_manager")
    _t, acc_role = await _role_from(app_client, "accountant")
    await _give(app_client, fm, fm_role)
    await _give(app_client, acc, acc_role)
    fuel = await _cat(app_client, "EXPENSE", "fuel")
    await _login(app_client, acc["username"], acc["pw"])
    r = await _spend(app_client, fuel["id"], amount="5000")
    assert r.status_code == 201 and r.json()["status"] == "PENDING_APPROVAL", r.text
    told = (await db_session.execute(select(Notification).where(Notification.user_id == uuid.UUID(fm["user_id"]),
                                                                Notification.title.like("Expense waiting for approval%")))).scalars().all()
    assert len(told) == 1


async def test_it_support_resets_sign_ins_but_never_an_administrators(app_client, admin_user, db_session):
    it = await _person(app_client, db_session, "ITS", "STAFF", "35202-8100003-3")
    staff = await _person(app_client, db_session, "STF", "STAFF", "35202-8100004-4")
    adm2 = await _person(app_client, db_session, "AD2", "ADMIN", "35202-8100005-5")
    hr = await _person(app_client, db_session, "HRO", "STAFF", "35202-8100006-6")
    await _login_admin(app_client)
    _t, it_role = await _role_from(app_client, "it_support")
    _t, hr_role = await _role_from(app_client, "hr_officer")
    await _give(app_client, it, it_role)
    await _give(app_client, hr, hr_role)
    pw = {"new_password": "Fresh-Start-2026!"}

    await _login(app_client, it["username"], it["pw"])
    assert (await app_client.post(f"/api/v1/employees/{staff['emp']}/reset-password", json=pw)).status_code == 204
    adm = await app_client.post(f"/api/v1/employees/{adm2['emp']}/reset-password", json=pw)
    assert adm.status_code == 403 and "Only an administrator" in adm.text
    tf = await app_client.post(f"/api/v1/security/two-factor/{adm2['user_id']}/reset", json={"reason": "Lost phone, confirmed in person"})
    assert tf.status_code == 403
    assert (await app_client.patch(f"/api/v1/employees/{staff['emp']}", json={"contact_no": "03001234567"})).status_code == 403   # changes no records

    await _login(app_client, hr["username"], hr["pw"])                              # "Edit staff" alone: not an administrator's password either
    assert (await app_client.post(f"/api/v1/employees/{adm2['emp']}/reset-password", json=pw)).status_code == 403


async def test_rights_that_should_not_sit_together_need_a_reason_and_show_in_the_review(app_client, admin_user, db_session, monkeypatch):
    from datetime import date, datetime, timezone

    from app.access import review as rv
    from app.audit.models import AuditLog
    from app.core import clock

    p = await _person(app_client, db_session, "CNF", "STAFF", "35202-8100007-7")
    await _login_admin(app_client)
    body = {"overrides": [{"code": "payment.record", "effect": "GRANT"}, {"code": "payment.reverse", "effect": "GRANT"}]}
    pre = (await app_client.post(f"{A}/people/{p['user_id']}/preview", json=body)).json()
    assert [c["rights"] for c in pre["conflicts"]] == [["payment.record", "payment.reverse"]]
    bare = await app_client.put(f"{A}/people/{p['user_id']}/rights", json=body)
    assert bare.status_code == 422 and "should not sit with one person" in bare.text
    ok = await app_client.put(f"{A}/people/{p['user_id']}/rights", json={**body, "conflict_reason": "Only cashier during exam week"})
    assert ok.status_code == 200, ok.text
    logged = (await db_session.execute(select(AuditLog).where(AuditLog.action == "access.conflict_accepted"))).scalars().all()
    assert len(logged) == 1 and logged[0].log_metadata["reason"] == "Only cashier during exam week"

    rev = (await app_client.get(f"{A}/review")).json()
    assert [x["name"] for x in rev["conflicts"]] and any(x["user_id"] == p["user_id"] for x in rev["conflicts"])
    assert any(x["user_id"] == p["user_id"] for x in rev["sensitive"])                     # payment.reverse is a control right

    # the quarterly reminder: once, in the first week of the quarter, from 9 AM
    monkeypatch.setattr(rv, "institute_today", lambda: date(2027, 1, 4))
    monkeypatch.setattr(clock, "institute_now", lambda: datetime(2027, 1, 4, 10, tzinfo=timezone.utc))
    assert await rv.quarterly_round(db_session) >= 1
    assert await rv.quarterly_round(db_session) == 0
    monkeypatch.setattr(rv, "institute_today", lambda: date(2027, 2, 4))
    assert await rv.quarterly_round(db_session) == 0
