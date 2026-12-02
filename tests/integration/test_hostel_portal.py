"""The hostel section of the student and parent portals (GET /hostel/me, the parent's child view and receipts), the
administrator's direct charge including the mess, the library not counting hostel / transport / store charges as
fines, and the mess charge credited like the rent when a student leaves part-way through the month."""
from __future__ import annotations

import calendar
import uuid

import pytest
from sqlalchemy import select

from app.core.clock import institute_today
from app.core.config import settings
from app.fines.models import CHARGE_SOURCES, Fine, FinePayerType, FineSource, FineStatus
from app.fines.repository import FineRepository
from tests.integration.test_fees import _create_and_activate_student, _login, _login_admin
from tests.integration.test_parent_portal import _parent_login

pytestmark = pytest.mark.asyncio
H = "/api/v1/hostel"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)


async def _ok(r, code=200):
    assert r.status_code == code, r.text
    return r.json()


async def _charges(db, sid):
    db.expire_all()
    q = select(Fine).where(Fine.payer_id == uuid.UUID(str(sid)), Fine.source == FineSource.HOSTEL).order_by(Fine.amount)
    return (await db.execute(q)).scalars().all()


async def test_student_and_parent_see_room_charges_and_receipts(app_client, admin_user, db_session, monkeypatch):
    monkeypatch.setattr(settings, "hostel_mess_fee", 0.0)
    sid, username = await _create_and_activate_student(app_client, cnic="76301-0000001-1")
    other, _ = await _create_and_activate_student(app_client, cnic="76301-0000002-2")
    await _login_admin(app_client)
    made = await _ok(await app_client.post(f"/api/v1/parents/students/{sid}"))
    month = institute_today().replace(day=1)
    room = await _ok(await app_client.post(f"{H}/rooms", json={"code": "P1", "capacity": 2, "monthly_fee": 8000}), 201)
    stay = await _ok(await app_client.post(f"{H}/stays", json={"room_id": room["id"], "student_id": sid, "start_date": str(month)}), 201)
    await _ok(await app_client.post(f"{H}/stays/{stay['id']}/mess", json={"mess_fee": 4000}))

    # the administrator's direct charge: rent and mess, through the same approved draft records
    dry = await _ok(await app_client.post(f"{H}/charges", json={"month": str(month), "dry_run": True}))
    assert dry["students"] == 1 and dry["total"] == 12000.0
    assert await _charges(db_session, sid) == []
    done = await _ok(await app_client.post(f"{H}/charges", json={"month": str(month)}))
    assert done["total"] == 12000.0
    rent, mess = sorted(await _charges(db_session, sid), key=lambda f: float(f.amount), reverse=True)
    assert (float(rent.amount), float(mess.amount)) == (8000.0, 4000.0)
    assert (await _ok(await app_client.post(f"{H}/charges", json={"month": str(month)})))["students"] == 0   # never twice
    assert len(await _charges(db_session, sid)) == 2

    # the library does not count these charges as fines
    bal = await FineRepository(db_session).balance_for(FinePayerType.STUDENT, uuid.UUID(sid), exclude=CHARGE_SOURCES)
    assert bal["total_pending"] == 0.0
    full = await FineRepository(db_session).balance_for(FinePayerType.STUDENT, uuid.UUID(sid))
    assert full["total_pending"] == 12000.0

    # the accounts office takes the rent
    paid = await _ok(await app_client.post(f"/api/v1/fines/{rent.id}/mark-paid", json={"note": "Cash at counter"}))
    assert paid["status"] == "PAID"

    # the student's portal
    await _login(app_client, username, "StudentPass123!")
    me = await _ok(await app_client.get(f"{H}/me"))
    assert me["lives_in_hostel"] and me["current"]["room"] == "P1" and me["current"]["total_monthly"] == 12000.0
    kinds = {c["kind"]: c for c in me["charges"]}
    assert set(kinds) == {"RENT", "MESS"}
    assert kinds["RENT"]["status"] == "PAID" and kinds["RENT"]["receipt_url"] == f"/api/v1/fines/{rent.id}/receipt.pdf"
    assert kinds["MESS"]["status"] == "PENDING" and kinds["MESS"]["receipt_url"] is None
    assert me["unpaid"] == 4000.0 and me["paid"] == 8000.0 and me["unpaid_count"] == 1
    pdf = await app_client.get(kinds["RENT"]["receipt_url"])
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    # "My fines" leaves the monthly charges out when asked to
    fines = await _ok(await app_client.get("/api/v1/fines/me", params={"monthly": "false"}))
    assert all(f["source"] not in ("HOSTEL", "TRANSPORT") for f in fines)
    assert len(await _ok(await app_client.get("/api/v1/fines/me"))) >= 2

    # the parent's view of the same child, with the receipt
    await _parent_login(app_client, made["username"], made["temporary_password"])
    seen = await _ok(await app_client.get(f"/api/v1/parents/me/children/{sid}/hostel"))
    rent_row = next(c for c in seen["charges"] if c["kind"] == "RENT")
    assert rent_row["receipt_url"] == f"/api/v1/parents/me/children/{sid}/charges/{rent.id}/receipt.pdf"
    pdf = await app_client.get(rent_row["receipt_url"])
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    # an unpaid charge has no receipt; another student is not theirs
    assert (await app_client.get(f"/api/v1/parents/me/children/{sid}/charges/{mess.id}/receipt.pdf")).status_code == 404
    assert (await app_client.get(f"/api/v1/parents/me/children/{other}/hostel")).status_code in (403, 404)
    assert (await app_client.get(f"/api/v1/parents/me/children/{other}/charges/{rent.id}/receipt.pdf")).status_code in (403, 404)


async def test_leaving_mid_month_credits_the_mess_like_the_rent(app_client, admin_user, db_session, monkeypatch):
    monkeypatch.setattr(settings, "hostel_mess_fee", 0.0)
    today = institute_today()
    days = calendar.monthrange(today.year, today.month)[1]
    if today.day == days:
        pytest.skip("last day of the month: nothing to credit")
    sid, _ = await _create_and_activate_student(app_client, cnic="76301-0000003-3")
    await _login_admin(app_client)
    month = today.replace(day=1)
    room = await _ok(await app_client.post(f"{H}/rooms", json={"code": "P2", "capacity": 2, "monthly_fee": 9000}), 201)
    stay = await _ok(await app_client.post(f"{H}/stays", json={"room_id": room["id"], "student_id": sid, "start_date": str(month)}), 201)
    await _ok(await app_client.post(f"{H}/stays/{stay['id']}/mess", json={"mess_fee": 6000}))
    await _ok(await app_client.post(f"{H}/charges", json={"month": str(month)}))
    out = await _ok(await app_client.post(f"{H}/stays/{stay['id']}/out", json={"end_date": str(today), "reason": "Moved home"}))
    rent_kept, mess_kept = round(9000 * today.day / days), round(6000 * today.day / days)
    assert out["credited"] == (9000 - rent_kept) + (6000 - mess_kept) and out["refund_due"] == 0
    rows = await _charges(db_session, sid)
    pending = sorted(float(f.amount) for f in rows if f.status == FineStatus.PENDING)
    assert pending == sorted([float(rent_kept), float(mess_kept)])
    assert sum(1 for f in rows if f.status == FineStatus.WAIVED) == 2
    # the month is not charged again after leaving
    assert (await _ok(await app_client.post(f"{H}/charges", json={"month": str(month), "dry_run": True})))["students"] == 0
