"""Defaulters (Fee defaulters and Finance reports): real fines and hostel / transport / store charges are shown apart."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from app.core.clock import institute_today
from app.core.config import settings
from app.fines.models import FinePayerType, FineSource
from app.fines.service import FineService
from tests.integration.test_attendance_and_grading import _login_admin
from tests.integration.test_fee_defaulters import _due
from tests.integration.test_fees import _create_active_fee_structure
from tests.integration.test_result_sheets import _class

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)


async def test_fines_and_charges_apart(app_client, admin_user, db_session):
    _o, students, _a, _t = await _class(app_client, db_session, code="FDC", n=1, with_teacher=False)
    sid = uuid.UUID(students[0][0])
    await _login_admin(app_client)
    await _create_active_fee_structure(app_client, total_amount=6000, installment_count=1)
    await _due(db_session, sid, institute_today() - timedelta(days=20))
    svc = FineService(db_session)
    await svc.issue(payer_type=FinePayerType.STUDENT, payer_id=sid, amount=500, reason="Library book lost", source=FineSource.LIBRARY, actor_id=admin_user.id)
    await svc.issue(payer_type=FinePayerType.STUDENT, payer_id=sid, amount=8000, reason="Hostel November", source=FineSource.HOSTEL, actor_id=admin_user.id)
    await db_session.commit()
    rep = (await app_client.get("/api/v1/finance-reports/defaulters")).json()
    row = next(s for s in rep["students"] if str(s["student_id"]) == str(sid))
    assert (row["fines_pending"], row["charges_pending"]) == (500.0, 8000.0)
    csv = await app_client.get("/api/v1/finance-reports/defaulters.csv")
    head = csv.text.splitlines()[0]
    assert "Fines pending" in head and "Hostel / transport / store charges pending" in head
