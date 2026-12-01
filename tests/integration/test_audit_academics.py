"""Module audit, batch 2 (1.86): programs keep their names unique and their semesters consistent, a removed holiday brings
its classes back, and promotion moves only students who are studying now."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.academics.models import ClassSession
from app.students.models import Student, StudentStatus
from tests.integration.test_fees import _login_admin, _student_payload
from tests.integration.test_timetable_conflicts import TERM_START, _create_offering, _create_program, _create_slot

pytestmark = pytest.mark.asyncio


async def test_a_program_rename_and_fewer_semesters_are_checked(app_client, admin_user, db_session):
    await _login_admin(app_client)
    a = await _create_program(app_client, code="AUA")
    await _create_program(app_client, code="AUB")
    dup = await app_client.patch(f"/api/v1/programs/{a}", json={"name": "AUB Program"})
    assert dup.status_code == 409 and "already called" in dup.text
    c = (await app_client.post("/api/v1/academics/courses", json={"code": "AUA-701", "title": "Capstone", "credit_hours": 3})).json()["id"]
    assert (await app_client.post(f"/api/v1/academics/courses/{c}/programs", json={"program_id": a, "semester_number": 7})).status_code == 201
    few = await app_client.patch(f"/api/v1/programs/{a}", json={"total_semesters": 6})
    assert few.status_code == 422 and "semester 7" in few.text
    assert (await app_client.patch(f"/api/v1/programs/{a}", json={"total_semesters": 7})).status_code == 200


async def test_removing_a_holiday_brings_its_classes_back(app_client, admin_user, db_session):
    await _login_admin(app_client)
    _c, o = await _create_offering(app_client, code="AUH")
    assert (await _create_slot(app_client, o)).status_code == 201
    h = await app_client.post("/api/v1/calendar", json={"title": "Strike day", "kind": "HOLIDAY", "start_date": str(TERM_START)})
    assert h.status_code == 201, h.text
    cs = (await db_session.execute(select(ClassSession).where(ClassSession.course_offering_id == uuid.UUID(o),
                                                              ClassSession.session_date == TERM_START))).scalar_one()
    assert cs.status.value == "CANCELLED"
    assert (await app_client.delete(f"/api/v1/calendar/{h.json()['id']}")).status_code == 204
    await db_session.refresh(cs)
    assert cs.status.value == "SCHEDULED" and cs.cancelled_reason is None


async def test_promotion_moves_only_students_studying_now(app_client, admin_user, db_session):
    await _login_admin(app_client)
    program = await _create_program(app_client, code="AUP")
    ids = []
    for n in range(2):
        r = await app_client.post("/api/v1/students", json=_student_payload(cnic=f"35202-12345{n}0-1", program_id=program, current_semester=1))
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    dropped = await db_session.get(Student, uuid.UUID(ids[1]))
    dropped.status = StudentStatus.DROPPED
    await db_session.commit()
    pr = await app_client.post("/api/v1/results/class/promote", json={"program_id": program, "semester": 1, "student_ids": ids})
    assert pr.status_code == 200, pr.text
    assert pr.json()["promoted"] == 1 and pr.json()["skipped"] == 1
