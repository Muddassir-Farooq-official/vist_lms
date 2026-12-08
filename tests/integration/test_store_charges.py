"""Store and monthly charges: money paid back for returned store items waits for the accounts approver; selling below
an item's sale price needs a reason; whoever prepared a month's hostel / transport charges does not approve them when
someone else can; everyone with the approval right is told a month is waiting."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.accounts.models import Expense, ExpenseStatus
from app.audit.models import AuditLog
from app.core.clock import institute_today
from app.notifications.models import Notification
from tests.integration.test_access_control import A, _person
from tests.integration.test_fees import _create_and_activate_student, _login, _login_admin
from tests.integration.test_inventory import I, _item
from tests.integration.test_purchasing import _quiet  # noqa: F401  (autouse)

pytestmark = pytest.mark.asyncio
H, M = "/api/v1/hostel", "/api/v1/monthly-charges"


async def _approver(client, db, code, cnic, rights):
    p = await _person(client, db, code, "STAFF", cnic)
    r = await client.put(f"{A}/people/{p['user_id']}/rights", json={"overrides": [{"code": c, "effect": "GRANT"} for c in rights],
                                                                    "conflict_reason": "Test: a second approver for the accounts office"})
    assert r.status_code == 200, r.text
    return p


async def test_a_store_refund_waits_for_another_approver_and_a_lower_price_needs_a_reason(app_client, admin_user, db_session):
    sid, _ = await _create_and_activate_student(app_client, cnic="71001-0000091-1")
    await _login_admin(app_client)
    fm = await _approver(app_client, db_session, "FMR", "35202-8400081-1", ["account.approve", "account.view"])
    await _login_admin(app_client)
    paper = await _item(app_client, opening_quantity=10, opening_unit_cost=900)        # sale price Rs. 1,200

    # below the sale price: a reason, kept in the activity log
    cheap = {"item_id": paper["id"], "quantity": 1, "party_type": "STUDENT", "party_id": sid, "charge_mode": "PAID_NOW", "payment_method": "CASH", "unit_price": 100}
    r = await app_client.post(f"{I}/issue", json=cheap)
    assert r.status_code == 422 and "below" in r.text and "sale price" in r.text
    r = await app_client.post(f"{I}/issue", json={**cheap, "reason": "Damaged ream, sold off cheaply"})
    assert r.status_code == 201, r.text
    log = (await db_session.execute(select(AuditLog).where(AuditLog.action == "inventory.sold_below_price"))).scalars().first()
    assert log is not None and float(log.log_metadata["discount"]) == 1100 and "Damaged" in log.log_metadata["reason"]

    # a full-price sale returned with the money paid back: the refund waits for the finance manager
    sale = (await app_client.post(f"{I}/issue", json={**cheap, "unit_price": None, "quantity": 2})).json()
    back = await app_client.post(f"{I}/movements/{sale['id']}/return", json={"quantity": 2, "reason": "Wrong size", "refund": True, "refund_method": "CASH"})
    assert back.status_code == 201, back.text
    assert back.json()["refund_pending"] is True
    exp = (await db_session.execute(select(Expense).where(Expense.title.like("Store refund%")))).scalars().first()
    assert exp.status == ExpenseStatus.PENDING_APPROVAL and exp.decided_by is None and float(exp.amount) == 2400.0
    told = (await db_session.execute(select(Notification).where(Notification.title.like("Store refund to approve%")))).scalars().all()
    assert {str(n.user_id) for n in told} == {str(fm["user_id"])}


async def test_the_preparer_does_not_approve_and_every_approver_is_told(app_client, admin_user, db_session):
    a, _ = await _create_and_activate_student(app_client, cnic="76201-0000091-1")
    await _login_admin(app_client)
    fm = await _approver(app_client, db_session, "FMC", "35202-8400082-2", ["charges.approve"])
    await _login_admin(app_client)
    month = institute_today().replace(day=1)
    room = (await app_client.post(f"{H}/rooms", json={"code": "S1", "capacity": 2, "monthly_fee": 8000})).json()
    assert (await app_client.post(f"{H}/stays", json={"room_id": room["id"], "student_id": a, "start_date": str(month), "mess_fee": 0})).status_code == 201

    draft = (await app_client.post(f"{M}/prepare", json={"kind": "HOSTEL", "month": str(month)})).json()
    told = (await db_session.execute(select(Notification).where(Notification.title.like("Hostel and mess charges%")))).scalars().all()
    assert str(fm["user_id"]) in {str(n.user_id) for n in told} and str(admin_user.id) not in {str(n.user_id) for n in told}

    r = await app_client.post(f"{M}/{draft['id']}/approve")                  # the administrator prepared it: someone else approves
    assert r.status_code == 422 and "someone else" in r.text
    await _login(app_client, fm["username"], fm["pw"])
    r = await app_client.post(f"{M}/{draft['id']}/approve")
    assert r.status_code == 200 and r.json()["charged"] == 1, r.text
