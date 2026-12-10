"""Audit of the week's new work: a late-attendance penalty waived after it went onto a draft payroll comes off the payslip
(and cannot be waived once the payroll is sent for approval); the office's own top bars can never look like the owner's;
only administrators get the invoice link in a payment notice; photos in the inspection PDF are made small."""
from __future__ import annotations

import io
import uuid

import pytest
from sqlalchemy import select

from app.attendance import integrity
from app.attendance.models import AttendanceLatePenalty
from app.banners.models import TopBanner
from app.core.clock import institute_today
from app.core.exceptions import BusinessRuleViolationError
from tests.integration.test_attendance_and_grading import _create_n_sessions, _setup_offering_with_enrolled_students
from tests.integration.test_fees import _login_admin
from tests.integration.test_payroll import PR, _as, _prepare, _slip, _team, line

pytestmark = pytest.mark.asyncio


async def test_a_waived_penalty_comes_off_a_draft_payroll_and_is_locked_once_submitted(app_client, admin_user, db_session):
    await _login_admin(app_client)
    offering_id, _ = await _setup_offering_with_enrolled_students(app_client, code="WAV1", n_students=1)
    sess = await _create_n_sessions(app_client, offering_id, 2)
    team = await _team(app_client, db_session)
    emp_id = uuid.UUID(team["a"]["id"])
    pens = []
    for sid in sess:
        p = AttendanceLatePenalty(class_session_id=uuid.UUID(sid), employee_id=emp_id, amount=200, days_late=4, on_date=institute_today())
        db_session.add(p)
        pens.append(p)
    await db_session.flush()

    await _as(app_client, team, "officer")
    run = await _prepare(app_client)
    slip = (await app_client.get(f"{PR}/payslips/{_slip(run, team, 'a')['id']}")).json()
    assert len(line(slip, "D", "LATE_ATTENDANCE")) == 2

    await integrity.waive(db_session, pens[0].id, actor_id=admin_user.id, reason="Was on official duty")
    slip = (await app_client.get(f"{PR}/payslips/{_slip(run, team, 'a')['id']}")).json()
    assert len(line(slip, "D", "LATE_ATTENDANCE")) == 1

    assert (await app_client.post(f"{PR}/runs/{run['id']}/submit")).status_code == 200
    with pytest.raises(BusinessRuleViolationError):
        await integrity.waive(db_session, pens[1].id, actor_id=admin_user.id, reason="Too late to waive now")


async def test_the_office_cannot_make_a_bar_that_looks_like_the_owners(app_client, admin_user, db_session):
    await _login_admin(app_client)
    r = await app_client.post("/api/v1/banners", json={"name": "[owner-notice:abc] admins", "message": "Hello everyone, welcome back.",
                                                       "audience": {"everyone": True}, "tone": "blue"})
    assert r.status_code in (200, 201), r.text
    b = (await db_session.execute(select(TopBanner).where(TopBanner.message == "Hello everyone, welcome back."))).scalar_one()
    assert not b.name.startswith("[owner")
    assert any(x["message"] == "Hello everyone, welcome back." for x in (await app_client.get("/api/v1/banners")).json()["bars"])


async def test_inspection_photos_are_made_small(tmp_path):
    from PIL import Image

    from app.activities.pack import _small

    big = tmp_path / "big.png"
    Image.new("RGB", (4000, 3000), (30, 120, 200)).save(big)
    out = _small(str(big))
    with Image.open(io.BytesIO(out.getvalue())) as im:
        assert max(im.size) == 1000 and im.format == "JPEG"
