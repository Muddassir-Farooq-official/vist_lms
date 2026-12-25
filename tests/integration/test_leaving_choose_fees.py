"""Leaving the institute: the office ticks which fees (tuition included, due or not) and fines to cancel (2.4.18)."""
from __future__ import annotations

import pytest

from app.core.config import settings
from tests.integration.test_fee_rules import _fee
from tests.integration.test_fees import _create_and_activate_student, _login_admin

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)


async def _acct(client, sid):
    return (await client.get(f"/api/v1/fees/accounts/students/{sid}")).json()


async def test_ticked_fee_and_fine_are_cancelled_paid_part_stays(app_client, admin_user):
    sid, aid = await _fee(app_client)
    pay = await app_client.post(f"/api/v1/fees/assignments/{aid}/payments", json={"amount": 15000, "method": "CASH"})
    assert pay.status_code == 201, pay.text
    fine = (await app_client.post("/api/v1/fines", json={"payer_type": "STUDENT", "payer_id": sid, "amount": 800, "reason": "Hostel December"})).json()

    dues = (await app_client.get(f"/api/v1/students/{sid}/leaving-dues")).json()
    assert dues["can_cancel_fees"] and dues["can_cancel_fines"]
    [f] = dues["fees"]
    assert f["id"] == aid and f["paid"] == 15000 and f["owed"] == 45000 and f["due_now"] > 0 and f["not_yet_due"] > 0
    assert [x["id"] for x in dues["fines"]] == [fine["id"]]

    r = await app_client.post(f"/api/v1/students/{sid}/status", json={"new_status": "DROPPED", "reason": "Entered twice",
                                                                      "cancel_fee_ids": [aid], "cancel_fine_ids": [fine["id"]]})
    assert r.status_code == 200, r.text
    acct = await _acct(app_client, sid)
    a = acct["assignments"][0]
    assert a["remaining"] == 0 and a["paid"] == 15000
    assert any(c["name"].startswith("Cancelled when the student left") for c in a["concessions"])
    after = (await app_client.get(f"/api/v1/students/{sid}/leaving-dues")).json()
    assert after["fees"] == [] and after["fines"] == [] and after["total"] == 0


async def test_unticked_fee_stays_owed_in_full(app_client, admin_user):
    sid, aid = await _fee(app_client)
    before = (await _acct(app_client, sid))["summary"]["remaining"]
    r = await app_client.post(f"/api/v1/students/{sid}/status", json={"new_status": "DROPPED", "reason": "Left for another city",
                                                                      "cancel_fee_ids": [], "cancel_fine_ids": []})
    assert r.status_code == 200, r.text
    assert (await _acct(app_client, sid))["summary"]["remaining"] == before      # the general "not yet due" rule did not run


async def test_already_left_student_can_be_cleared_later(app_client, admin_user):
    sid, aid = await _fee(app_client)
    assert (await app_client.post(f"/api/v1/students/{sid}/status", json={"new_status": "DROPPED", "reason": "Left"})).status_code == 200
    assert (await _acct(app_client, sid))["summary"]["remaining"] > 0            # what was already due stayed owed
    r = await app_client.post(f"/api/v1/students/{sid}/leaving-dues/cancel", json={"reason": "Duplicate entry", "cancel_fee_ids": [aid]})
    assert r.status_code == 200, r.text
    assert r.json()["fees"] == 1 and r.json()["fees_amount"] > 0
    assert (await _acct(app_client, sid))["summary"]["remaining"] == 0


async def test_refuses_another_students_fee_and_active_students(app_client, admin_user):
    sid, aid = await _fee(app_client)
    other, _ = await _create_and_activate_student(app_client, cnic="75001-0000002-1")
    await _login_admin(app_client)
    r = await app_client.post(f"/api/v1/students/{other}/status", json={"new_status": "DROPPED", "reason": "Left", "cancel_fee_ids": [aid]})
    assert r.status_code in (409, 422), r.text
    assert (await app_client.get(f"/api/v1/students/{other}")).json()["status"] == "ACTIVE"     # nothing half-done
    r = await app_client.post(f"/api/v1/students/{sid}/leaving-dues/cancel", json={"reason": "Duplicate entry", "cancel_fee_ids": [aid]})
    assert r.status_code in (409, 422), r.text                                     # still active: not allowed
