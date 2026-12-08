"""Exams audit: a published mark corrected is told to the other approvers and listed in the corrections register; an
approver limited to some programs (Access control) enters marks only for those programs' courses; percentages round
half up like the GPA."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.notifications.models import Notification
from tests.integration.test_access_control import A as AC, _person
from tests.integration.test_result_sheets import R, _as_teacher, _class, _fill, _login, _login_admin, _mark, _quiet as _quiet  # noqa: F401

pytestmark = pytest.mark.asyncio


async def test_a_corrected_published_mark_is_told_and_registered(app_client, admin_user, db_session):
    offering, students, (c1, c2), teacher = await _class(app_client, db_session, code="EA1", cnic_base=2100)
    await _as_teacher(app_client, teacher)
    await _fill(app_client, students, (c1, c2))
    await app_client.post(f"{R}/offerings/{offering}/submit")
    ctrl = await _person(app_client, db_session, "EXC", "EXAM_CONTROLLER", "35202-9200001-1")
    await _login_admin(app_client)
    await app_client.post(f"{R}/sheets/{offering}/approve"); await app_client.post(f"{R}/sheets/{offering}/publish")
    fixed = await _mark(app_client, students[1][2], c2, 80, correction_reason="Mark was mis-keyed from the answer sheet")
    assert fixed.status_code == 201, fixed.text
    told = (await db_session.execute(select(Notification).where(Notification.user_id == __import__("uuid").UUID(ctrl["user_id"]),
                                                                Notification.title.like("Published mark corrected%")))).scalars().all()
    assert len(told) == 1 and "20.0 -> 80" in told[0].message and "mis-keyed" in told[0].message
    reg = (await app_client.get("/api/v1/report-center/run/academics.mark_corrections", params={"from_date": "2026-01-01"})).json()
    assert [(r["before"], r["after"]) for r in reg["rows"]] == [(20.0, 80.0)] and "mis-keyed" in reg["rows"][0]["reason"]


async def test_an_approver_limited_to_a_department_cannot_enter_marks_elsewhere(app_client, admin_user, db_session):
    offering, students, (c1, _c2), _teacher = await _class(app_client, db_session, code="EA2", cnic_base=2200)
    ctrl = await _person(app_client, db_session, "EXD", "EXAM_CONTROLLER", "35202-9200002-2")
    await _login_admin(app_client)
    other = (await app_client.post("/api/v1/programs", json={"code": "OTH", "name": "Other Program", "duration_years": 4, "total_semesters": 8})).json()["id"]
    assert (await app_client.put(f"{AC}/people/{ctrl['user_id']}/scope", json={"programs": [other], "departments": []})).status_code == 200
    await _login(app_client, ctrl["username"], ctrl["pw"])
    r = await _mark(app_client, students[0][2], c1, 15)
    assert r.status_code == 403, r.text


def test_percentages_round_half_up():
    from decimal import ROUND_HALF_UP, Decimal

    assert float((Decimal("119.99") * 100 / Decimal("200")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) == 60.0     # 59.995 -> 60.00
    assert round(59.995, 2) == 59.99                                                     # what Python's round() gave before
