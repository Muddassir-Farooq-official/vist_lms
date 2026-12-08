"""Student records audit: moving a student to another program tells the accounts office which of the old program's
fees are still owed; suspending or dropping a student needs a reason."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.notifications.models import Notification
from tests.integration.test_access_control import _person
from tests.integration.test_access_scopes import _student, _two_programs
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio
FE = "/api/v1/fees"


async def _program_fee(client, code, name, program_id, amount):
    t = await client.post(f"{FE}/types", json={"code": code, "name": name})
    assert t.status_code == 201, t.text
    s = await client.post(f"{FE}/structures", json={"fee_type_id": t.json()["id"], "name": name, "term_label": "Fall 2026", "total_amount": amount,
                                                     "installment_count": 1, "effective_from": "2026-09-01", "program_ids": [program_id]})
    assert s.status_code == 201, s.text
    assert (await client.post(f"{FE}/structures/{s.json()['id']}/activate")).status_code == 200


async def test_a_program_change_tells_accounts_about_old_fees_still_owed(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sid = await _student(app_client, 51, progs["SCA"])
    acc = await _person(app_client, db_session, "ACP", "ACCOUNTS_OFFICER", "35202-8800001-1")
    await _login_admin(app_client)
    await _program_fee(app_client, "TSA", "SCA Tuition", progs["SCA"], 40000)
    await _program_fee(app_client, "TSB", "SCB Tuition", progs["SCB"], 45000)
    r = await app_client.patch(f"/api/v1/students/{sid}", json={"program_id": progs["SCB"]})
    assert r.status_code == 200, r.text
    fees = {f["fee_name"] for f in (await app_client.get(f"{FE}/accounts/students/{sid}")).json()["assignments"]}
    assert {"SCA Tuition", "SCB Tuition"} <= fees                              # nothing cancelled on its own
    told = (await db_session.execute(select(Notification).where(Notification.user_id == uuid.UUID(acc["user_id"]),
                                                                Notification.title.like("Program changed: old fees still owed%")))).scalars().all()
    assert len(told) == 1 and "SCA Tuition: Rs. 40,000" in told[0].message and "SCB" not in told[0].message


async def test_suspending_or_dropping_needs_a_reason(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sid = await _student(app_client, 52, progs["SCA"])
    await _login_admin(app_client)
    bare = await app_client.post(f"/api/v1/students/{sid}/status", json={"new_status": "SUSPENDED"})
    assert bare.status_code == 422 and "Write why" in bare.text
    ok = await app_client.post(f"/api/v1/students/{sid}/status", json={"new_status": "SUSPENDED", "reason": "Fees unpaid since September"})
    assert ok.status_code == 200, ok.text
    assert (await app_client.post(f"/api/v1/students/{sid}/status", json={"new_status": "ACTIVE"})).status_code == 200      # back to active: no reason needed
