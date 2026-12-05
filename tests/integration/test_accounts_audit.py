"""Accounts audit fixes: a refund is not approved by the person who asked for it (when someone else can), an accounts
officer limited to some programs sees and collects only for those programs' students, and a reversed charge payment
puts its hostel / transport challan back to unpaid."""
from __future__ import annotations

import pytest

from tests.integration.test_access_control import A, _person
from tests.integration.test_access_scopes import _student, _two_programs
from tests.integration.test_charge_challans import C, _ok, _on as _on, _transport_month  # noqa: F401
from tests.integration.test_fees import _create_and_activate_student, _login, _login_admin
from tests.integration.test_refunds import F, _quiet as _quiet, _setup  # noqa: F401

pytestmark = pytest.mark.asyncio


async def test_a_refund_is_approved_by_someone_other_than_who_asked(app_client, admin_user, db_session):
    _sid, _user, aid, _acc = await _setup(app_client, db_session, "78101-0000001-1", total=10000, n=2, paid=10000)
    other = await _person(app_client, db_session, "ADM2", "ADMIN", "35202-8600001-1")
    await _login_admin(app_client)
    rid = (await _ok(await app_client.post(F, json={"fee_assignment_id": aid, "kind": "WITHDRAWAL", "amount": 2000, "write_off": 3000,
                                                       "reason": "Left in week one"}), 201))["id"]
    own = await app_client.post(f"{F}/{rid}/decision", json={"approve": True})
    assert own.status_code == 422 and "another administrator" in own.text
    await _login(app_client, other["username"], other["pw"])
    assert (await app_client.post(f"{F}/{rid}/decision", json={"approve": True})).status_code == 200


async def test_an_accounts_officer_limited_to_a_program_stays_inside_it(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sa, sb = await _student(app_client, 31, progs["SCA"]), await _student(app_client, 32, progs["SCB"])
    acc = await _person(app_client, db_session, "ACS", "ACCOUNTS_OFFICER", "35202-8600002-2")
    assert (await app_client.put(f"{A}/people/{acc['user_id']}/scope", json={"programs": [progs["SCA"]], "departments": []})).status_code == 200
    await _login(app_client, acc["username"], acc["pw"])
    assert (await app_client.get(f"/api/v1/fees/accounts/students/{sb}")).status_code == 403
    assert (await app_client.get(f"/api/v1/fees/accounts/students/{sa}")).status_code == 200
    st = await app_client.get("/api/v1/report-center/run/fees.statement", params={"student_id": sb})
    assert st.status_code in (403, 404), st.text
    dfl = await _ok(await app_client.get("/api/v1/fee-defaulters"))
    assert all(r["student_id"] != sb for r in dfl.get("students", dfl.get("rows", [])))


async def test_a_reversed_charge_payment_reopens_its_challan(app_client, admin_user, db_session):
    a, _ = await _create_and_activate_student(app_client, cnic="78102-0000001-1")
    await _login_admin(app_client)
    await _transport_month(app_client, [a], fee=2000, name="Route R")
    ch = next(x for x in await _ok(await app_client.get(C, params={"status": "PENDING"})) if x["student_id"] == a)
    await _ok(await app_client.post(f"{C}/{ch['id']}/pay", json={"method": "CASH"}))
    fine_id = ch["charges"][0]["id"]
    await _ok(await app_client.post(f"/api/v1/fines/{fine_id}/reverse-payment", json={"reason": "Counted twice by mistake"}))
    again = next(x for x in await _ok(await app_client.get(C, params={"status": ""})) if x["id"] == ch["id"])
    assert (again["status"], again["due"]) == ("PENDING", 2000.0)
