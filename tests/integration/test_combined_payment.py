"""One payment (one old challan or bank slip) covering several fees of one student: each fee gets its share and its own
receipt, the slip number is checked once, and if any part is refused nothing is recorded."""
from __future__ import annotations

import pytest

from tests.integration.test_fees import _create_and_activate_student, _login_admin

pytestmark = pytest.mark.asyncio
FE = "/api/v1/fees"


async def _fee(client, code, name, amount):
    t = await client.post(f"{FE}/types", json={"code": code, "name": name})
    assert t.status_code == 201, t.text
    s = await client.post(f"{FE}/structures", json={"fee_type_id": t.json()["id"], "name": f"{name} — Fall 2026", "term_label": "Fall 2026",
                                                     "total_amount": amount, "installment_count": 1, "effective_from": "2026-09-01"})
    assert s.status_code == 201, s.text
    assert (await client.post(f"{FE}/structures/{s.json()['id']}/activate")).status_code == 200


async def test_one_old_challan_paid_tuition_clinical_and_retention(app_client, admin_user, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "fee_payment_max_backdate_days", 3650)     # the fixed dates below grow older every day
    sid, _ = await _create_and_activate_student(app_client, cnic="78201-0000001-1")
    await _login_admin(app_client)
    for code, name, amount in (("TUI", "Tuition Fee", 50000), ("CLN", "Clinical Fee", 8000), ("RET", "Retention Fee", 2000)):
        await _fee(app_client, code, name, amount)
    acct = (await app_client.get(f"{FE}/accounts/students/{sid}")).json()
    fees = {f["fee_name"].split(" —")[0]: f["id"] for f in acct["assignments"]}
    url = f"{FE}/accounts/students/{sid}/combined-payment"
    parts = [{"assignment_id": fees["Tuition Fee"], "amount": 50000}, {"assignment_id": fees["Clinical Fee"], "amount": 8000},
             {"assignment_id": fees["Retention Fee"], "amount": 2000}]

    # more than one fee owes: refused as a whole, nothing recorded
    bad = await app_client.post(url, json={"parts": parts[:2] + [{"assignment_id": fees["Retention Fee"], "amount": 2500}], "method": "BANK_DEPOSIT",
                                           "reference": "OLD-4471", "paid_on": "2026-09-10"})
    assert bad.status_code == 422, bad.text
    assert (await app_client.get(f"{FE}/accounts/students/{sid}")).json()["summary"]["paid"] == 0

    ok = await app_client.post(url, json={"parts": parts, "method": "BANK_DEPOSIT", "reference": "OLD-4471", "paid_on": "2026-09-10",
                                          "note": "Old manual challan"})
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["total"] == 60000 and len({r["receipt_number"] for r in body["receipts"]}) == 3
    acct = (await app_client.get(f"{FE}/accounts/students/{sid}")).json()
    assert acct["summary"]["paid"] == 60000 and acct["summary"]["remaining"] == 0
    refs = sorted(p.get("reference") or p.get("payment_reference") or "" for p in acct["payments"])
    assert refs == ["OLD-4471 part 1 of 3", "OLD-4471 part 2 of 3", "OLD-4471 part 3 of 3"], acct["payments"]

    # the same slip number cannot be used again
    again = await app_client.post(url, json={"parts": parts[:1], "method": "BANK_DEPOSIT", "reference": "OLD-4471"})
    assert again.status_code == 422


async def test_only_this_students_fees(app_client, admin_user, db_session):
    a, _ = await _create_and_activate_student(app_client, cnic="78202-0000001-1")
    b, _ = await _create_and_activate_student(app_client, cnic="78202-0000002-2")
    await _login_admin(app_client)
    await _fee(app_client, "TUI", "Tuition Fee", 10000)
    fb = (await app_client.get(f"{FE}/accounts/students/{b}")).json()["assignments"][0]["id"]
    r = await app_client.post(f"{FE}/accounts/students/{a}/combined-payment", json={"parts": [{"assignment_id": fb, "amount": 100}], "method": "CASH"})
    assert r.status_code == 422 and "this student" in r.text
