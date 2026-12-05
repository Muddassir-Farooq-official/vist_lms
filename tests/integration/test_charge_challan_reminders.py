"""Hostel / transport challans are reminded with the fee challans (7 and 3 days before, and on the day)."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from app.charge_challans.models import ChargeChallan
from app.core.clock import institute_today
from app.notifications import family as fam
from app.notifications.models import Notification
from app.students.models import Student
from tests.integration.test_charge_challans import _on as _on, _transport_month  # noqa: F401
from tests.integration.test_families import _at
from tests.integration.test_fees import _create_and_activate_student, _login_admin

pytestmark = pytest.mark.asyncio


async def test_a_hostel_or_transport_challan_due_in_3_days_is_reminded(app_client, admin_user, db_session, monkeypatch):
    a, _ = await _create_and_activate_student(app_client, cnic="78501-0000001-1")
    await _login_admin(app_client)
    await _transport_month(app_client, [a], fee=2500, name="Route M")
    await db_session.execute(update(ChargeChallan).where(ChargeChallan.student_id == uuid.UUID(a)).values(due_date=institute_today() + timedelta(days=3)))
    await db_session.commit()
    ch = (await db_session.execute(select(ChargeChallan).where(ChargeChallan.student_id == uuid.UUID(a)))).scalar_one()
    _at(monkeypatch)
    assert await fam.fee_reminders(db_session) == 1
    st = await db_session.get(Student, uuid.UUID(a))
    n = (await db_session.execute(select(Notification).where(Notification.user_id == st.user_id, Notification.title == "Fee reminder"))).scalars().one()
    assert "hostel / transport" in n.message and "Rs. 2,500" in n.message and ch.consumer_number in n.message and "in 3 days" in n.message
