"""A transport seat ended part-way through a month already charged: the unpaid charge is replaced by one for the days
used and the month's challan shows the new amount; once paid, what is owed back is reported (as for the hostel)."""
from __future__ import annotations

import calendar
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.clock import institute_today
from app.fines.models import Fine, FineSource, FineStatus
from tests.integration.test_charge_challans import C, T, _ok, _on as _on  # noqa: F401
from tests.integration.test_charge_challans import _transport_month
from tests.integration.test_fees import _create_and_activate_student, _login_admin

pytestmark = pytest.mark.asyncio


async def test_a_seat_ended_mid_month_is_charged_for_the_days_used(app_client, admin_user, db_session):
    today = institute_today()
    days = calendar.monthrange(today.year, today.month)[1]
    if today.day == days:
        pytest.skip("needs a day left in the month")
    a, _ = await _create_and_activate_student(app_client, cnic="77401-0000001-1")
    b, _ = await _create_and_activate_student(app_client, cnic="77401-0000002-2")
    await _login_admin(app_client)
    await _transport_month(app_client, [a, b], fee=3100, name="Route E")
    seats = {x["student_id"]: x["rider_id"] for r in await _ok(await app_client.get(f"{T}/routes")) for x in r["riders"]}
    used = today.day
    want = float((Decimal(3100) * used / days).quantize(Decimal("1")))

    # a: unpaid -> replaced; the challan now asks for the days used
    ended = await _ok(await app_client.post(f"{T}/riders/{seats[a]}/end", json={"end_date": str(today)}))
    assert ended["credited"] == pytest.approx(3100 - want) and ended["refund_due"] == 0
    fines = (await db_session.execute(select(Fine).where(Fine.payer_id == uuid.UUID(a), Fine.source == FineSource.TRANSPORT)
                                      .execution_options(populate_existing=True))).scalars().all()
    assert sorted((f.status, float(f.amount)) for f in fines) == sorted([(FineStatus.WAIVED, 3100.0), (FineStatus.PENDING, want)])
    mine = [x for x in await _ok(await app_client.get(C, params={"status": "PENDING"})) if x["student_id"] == a]
    assert [x["due"] for x in mine] == [want]

    # b: paid first -> the difference is reported to give back
    cb = next(x for x in await _ok(await app_client.get(C, params={"status": "PENDING"})) if x["student_id"] == b)
    await _ok(await app_client.post(f"{C}/{cb['id']}/pay", json={"method": "CASH"}))
    ended = await _ok(await app_client.post(f"{T}/riders/{seats[b]}/end", json={"end_date": str(today)}))
    assert ended["refund_due"] == pytest.approx(3100 - want) and ended["credited"] == 0
