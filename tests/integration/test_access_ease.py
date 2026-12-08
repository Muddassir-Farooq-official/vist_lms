"""Access control made easier (1.82): ready-made roles, staff asking for a page, and leavers losing extra access."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.access.ease import leaver_round
from app.access.models import UserAccessOverride
from app.core.clock import institute_today
from tests.integration.test_access_control import A, _person
from tests.integration.test_fees import _login, _login_admin

pytestmark = pytest.mark.asyncio


async def test_a_ready_made_role_becomes_a_working_custom_role(app_client, admin_user, db_session):
    await _login_admin(app_client)
    tpls = (await app_client.get(f"{A}/templates")).json()
    assert {"Fee clerk (cashier)", "Admission officer", "Receptionist", "HR officer", "Finance manager", "IT support"} <= {t["name"] for t in tpls}
    clerk = next(t for t in tpls if t["key"] == "fee_clerk")
    assert "payment.record" in clerk["rights"] and "fees" in clerk["pages"]
    r = await app_client.post(f"{A}/roles", json={"name": clerk["name"], "description": clerk["description"], "rights": clerk["rights"]})
    assert r.status_code == 201, r.text
    s = await _person(app_client, db_session, "EZA", "STAFF", "35202-8300001-1")
    assert (await app_client.put(f"{A}/employees/{s['emp']}/roles", json={"extra_roles": [r.json()["code"]]})).json()["done"] is True
    await _login(app_client, s["username"], s["pw"])
    assert "fees" in (await app_client.get(f"{A}/my-pages")).json()["pages"]
    assert (await app_client.get("/api/v1/students")).status_code == 200


async def test_staff_ask_for_a_page_and_one_administrator_gives_it_until_a_date(app_client, admin_user, db_session):
    s = await _person(app_client, db_session, "EZB", "STAFF", "35202-8300002-2")
    await _login(app_client, s["username"], s["pw"])
    assert (await app_client.post(f"{A}/ask", json={"page": "/dashboard/admin/fees", "reason": "x"})).status_code == 422          # say why
    assert (await app_client.post(f"{A}/ask", json={"page": "/dashboard/admin/access", "reason": "I want it"})).status_code == 422  # admin only
    r = await app_client.post(f"{A}/ask", json={"page": "/dashboard/admin/fees", "reason": "Fee collection week help"})
    assert r.status_code == 201, r.text
    again = await app_client.post(f"{A}/ask", json={"page": "/dashboard/admin/fines", "reason": "Same module again"})
    assert again.status_code == 422                                                         # Fees & fines already asked for
    assert (await app_client.get(f"{A}/requests")).status_code == 403                       # deciding stays with administrators

    await _login_admin(app_client)
    assert (await app_client.post(f"{A}/ask", json={"page": "/dashboard/admin/fees", "reason": "Admins have it"})).status_code == 422
    assert all(x["kind"] != "ACCESS_REQUEST" for x in (await app_client.get("/api/v1/approvals")).json())   # not on Approvals
    waiting = (await app_client.get(f"{A}/requests")).json()
    assert len(waiting) == 1 and waiting[0]["module"] == "Fees & fines" and "Take payments" in waiting[0]["levels"]["edit"]
    until = institute_today() + timedelta(days=30)
    ok = await app_client.post(f"{A}/requests/{waiting[0]['id']}/decide", json={"approve": True, "level": "edit", "until": str(until)})
    assert ok.status_code == 200 and ok.json()["status"] == "APPROVED", ok.text
    assert (await app_client.get(f"{A}/requests")).json() == []

    await _login(app_client, s["username"], s["pw"])
    me = (await app_client.get("/api/v1/auth/me")).json()
    assert "payment.record" in me["permissions"] and "fee.refund.approve" not in me["permissions"]   # edit, not approve
    assert "fees" in (await app_client.get(f"{A}/my-pages")).json()["pages"]
    rows = (await db_session.execute(select(UserAccessOverride).where(UserAccessOverride.user_id == uuid.UUID(s["user_id"])))).scalars().all()
    assert rows and all(o.until == until for o in rows)
    mine = (await app_client.get(f"{A}/ask/mine")).json()
    assert mine[0]["status"] == "APPROVED"

    # refused: a reason is needed, and they are told
    r = await app_client.post(f"{A}/ask", json={"page": "/dashboard/admin/hostel", "reason": "Cover the hostel office"})
    assert r.status_code == 201, r.text
    await _login_admin(app_client)
    rid = (await app_client.get(f"{A}/requests")).json()[0]["id"]
    assert (await app_client.post(f"{A}/requests/{rid}/decide", json={"approve": False})).status_code == 422
    assert (await app_client.post(f"{A}/requests/{rid}/decide", json={"approve": False, "note": "The warden is back"})).json()["status"] == "REJECTED"


async def test_after_the_last_day_a_leaver_loses_extra_roles_and_own_rights(app_client, admin_user, db_session):
    from app.employees.models import EmployeeStatus
    from app.employees.service import EmployeeService

    s = await _person(app_client, db_session, "EZC", "STAFF", "35202-8300003-3")
    r = await app_client.post(f"{A}/roles", json={"name": "Desk helper", "description": "x", "rights": ["student.lookup"]})
    code = r.json()["code"]
    await app_client.put(f"{A}/employees/{s['emp']}/roles", json={"extra_roles": [code]})
    await app_client.put(f"{A}/people/{s['user_id']}/rights", json={"overrides": [{"code": "library.view", "effect": "GRANT"}]})

    # still working (last day today): nothing removed yet
    await EmployeeService(db_session).change_status(uuid.UUID(s["emp"]), new_status=EmployeeStatus.TERMINATED, reason="Contract ended",
                                                    actor_id=admin_user.id, left_on=institute_today())
    await db_session.commit()
    assert await leaver_round(db_session) == 0

    from app.employees.models import Employee

    emp = await db_session.get(Employee, uuid.UUID(s["emp"]))
    emp.left_on = institute_today() - timedelta(days=1)
    await db_session.commit()
    assert await leaver_round(db_session) == 1
    await db_session.commit()
    roles = (await app_client.get(f"/api/v1/employees/{s['emp']}/access-roles")).json()
    assert roles["extra_roles"] == [] and roles["main_role"] == "STAFF"                   # the job title's role stays
    assert (await db_session.execute(select(UserAccessOverride).where(UserAccessOverride.user_id == uuid.UUID(s["user_id"])))).scalars().all() == []
    hist = (await app_client.get(f"{A}/history")).json()
    assert any(h["kind"] == "PERSON_ROLES" and h["by"] in (None, "") for h in hist)
    assert await leaver_round(db_session) == 0                                            # once
