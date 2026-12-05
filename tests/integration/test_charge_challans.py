"""Hostel / mess / transport challans: one per student per month, due on the 10th, no late fee; paid through 1Bill or at the
counter (each charge on it then paid, with its receipt); a charge paid on its own comes off it."""
from __future__ import annotations

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.charge_challans.models import ChargeChallan
from app.charge_challans.service import due_date_for
from app.core.clock import institute_today
from app.core.config import settings
from app.fees import onebill as ob
from app.fines.models import Fine, FineSource, FineStatus
from app.notifications.models import Notification
from app.students.models import Student
from tests.integration.test_fees import _create_and_activate_student, _login, _login_admin

pytestmark = pytest.mark.asyncio
T, M, C, OB = "/api/v1/transport", "/api/v1/monthly-charges", "/api/v1/charge-challans", "/api/v1/onebill"
H = {"username": "vist-1bill", "password": "s3cret-pass"}


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "one_bill_enabled", 1)
    monkeypatch.setattr(settings, "one_bill_username", H["username"])
    monkeypatch.setattr(settings, "one_bill_password", H["password"])
    monkeypatch.setattr(settings, "one_bill_allowed_ips", "")
    monkeypatch.setattr(settings, "one_bill_convenience_fixed", 0.0)
    monkeypatch.setattr(settings, "one_bill_convenience_percent", 0.0)


def test_due_on_the_10th_or_a_week_after_a_late_charge():
    assert due_date_for(date(2026, 12, 1), date(2026, 12, 2)) == date(2026, 12, 10)
    assert due_date_for(date(2026, 12, 1), date(2026, 12, 10)) == date(2026, 12, 10)
    assert due_date_for(date(2026, 12, 1), date(2026, 12, 15)) == date(2026, 12, 22)


async def _ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


async def _transport_month(client, students, fee=3000, name="Route C"):
    route = await _ok(await client.post(f"{T}/routes", json={"name": name, "seats": 10, "monthly_fee": fee}), 201)
    month = institute_today().replace(day=1)
    for sid in students:
        await _ok(await client.post(f"{T}/riders", json={"route_id": route["id"], "student_id": sid, "start_date": str(month)}), 201)
    d = await _ok(await client.post(f"{M}/prepare", json={"kind": "TRANSPORT", "month": str(month)}))
    await _ok(await client.post(f"{M}/{d['id']}/approve"))
    return month


async def test_a_month_charged_makes_one_challan_paid_through_1bill(app_client, admin_user, db_session):
    a, ua = await _create_and_activate_student(app_client, cnic="77301-0000001-1")
    b, _ub = await _create_and_activate_student(app_client, cnic="77301-0000002-2")
    await _login_admin(app_client)
    month = await _transport_month(app_client, [a, b])
    chs = (await db_session.execute(select(ChargeChallan).where(ChargeChallan.student_id == uuid.UUID(a)))).scalars().all()
    assert len(chs) == 1 and float(chs[0].amount) == 3000.0 and chs[0].due_date == due_date_for(month, institute_today())
    ch = chs[0]
    from types import SimpleNamespace
    ch = SimpleNamespace(id=ch.id, consumer_number=ch.consumer_number)
    st = await db_session.get(Student, uuid.UUID(a))
    told = (await db_session.execute(select(Notification.title).where(Notification.user_id == st.user_id, Notification.title.like("%challan is ready")))).scalars().all()
    assert told == [f"Your {month:%B %Y} hostel / transport challan is ready"]

    # the student sees it and can print it
    await _login(app_client, ua, "StudentPass123!")
    mine = await _ok(await app_client.get(f"{C}/me"))
    assert [(x["consumer_number"], x["due"], x["status"]) for x in mine] == [(ch.consumer_number, 3000.0, "PENDING")]
    pdf = await app_client.get(f"{C}/{ch.id}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    other = (await db_session.execute(select(ChargeChallan).where(ChargeChallan.student_id == uuid.UUID(b)))).scalars().one()
    assert (await app_client.get(f"{C}/{other.id}/pdf")).status_code == 404                       # not someone else's

    # 1Bill: inquiry shows what is due (no late fee), the payment pays the charge with a receipt
    inq = (await app_client.post(f"{OB}/inquiry", json={"consumer_number": ch.consumer_number, "bank_mnemonic": "HBL", "reserved": ""}, headers=H)).json()
    assert inq["response_Code"] == ob.OK and inq["bill_status"] == ob.UNPAID and inq["amount_within_dueDate"] == inq["amount_after_dueDate"]
    pay = {"consumer_number": ch.consumer_number, "tran_auth_id": "778899", "transaction_amount": ob.money(3000), "tran_date": institute_today().strftime("%Y%m%d"),
           "tran_time": "101500", "bank_mnemonic": "HBL", "reserved": ""}
    await db_session.commit()                    # (tests share one session: a refused payment rolls back to here)
    wrong = (await app_client.post(f"{OB}/payment", json={**pay, "transaction_amount": ob.money(2999)}, headers=H)).json()
    assert wrong["response_Code"] == ob.INVALID
    done = (await app_client.post(f"{OB}/payment", json=pay, headers=H)).json()
    assert done["response_Code"] == ob.OK and done["Identification_parameter"].startswith("FINE-")
    again = (await app_client.post(f"{OB}/payment", json=pay, headers=H)).json()
    assert again["response_Code"] == ob.OK                                                         # the bank sent it twice
    db_session.expire_all()
    fine = (await db_session.execute(select(Fine).where(Fine.payer_id == uuid.UUID(a), Fine.source == FineSource.TRANSPORT))).scalars().one()
    assert fine.status == FineStatus.PAID and fine.payment_reference == "1BILL-HBL-778899"
    assert (await db_session.get(ChargeChallan, ch.id)).status == "PAID"
    inq = (await app_client.post(f"{OB}/inquiry", json={"consumer_number": ch.consumer_number, "bank_mnemonic": "HBL", "reserved": ""}, headers=H)).json()
    assert inq["bill_status"] == ob.PAID


async def test_paid_at_the_counter_or_a_charge_paid_on_its_own(app_client, admin_user, db_session):
    a, _ = await _create_and_activate_student(app_client, cnic="77302-0000001-1")
    b, _ = await _create_and_activate_student(app_client, cnic="77302-0000002-2")
    await _login_admin(app_client)
    await _transport_month(app_client, [a, b], fee=2500, name="Route D")
    listed = await _ok(await app_client.get(C, params={"status": "PENDING"}))
    ca, cb = (next(x for x in listed if x["student_id"] == s) for s in (a, b))
    paid = await _ok(await app_client.post(f"{C}/{ca['id']}/pay", json={"method": "CASH"}))
    assert paid["status"] == "PAID" and len(paid["receipts"]) == 1 and paid["due"] == 0
    assert (await app_client.post(f"{C}/{ca['id']}/pay", json={"method": "CASH"})).status_code == 422

    # b pays the charge itself at the Fines counter: the challan has nothing left and is closed
    fine = (await db_session.execute(select(Fine).where(Fine.payer_id == uuid.UUID(b), Fine.source == FineSource.TRANSPORT))).scalars().one()
    r = await app_client.post(f"/api/v1/fines/{fine.id}/mark-paid", json={"method": "CASH"})
    assert r.status_code == 200, r.text
    after = await _ok(await app_client.get(C, params={"status": ""}))
    assert next(x for x in after if x["id"] == cb["id"])["status"] == "CLOSED"
