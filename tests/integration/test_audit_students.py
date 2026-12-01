"""Module audit, batch 1 (1.85): the offices can load the program/course lists their filters use, a student is found by
CNIC without dashes, mobile as +92 or roll number in small letters, and the dashboard counts students enrolled now."""
from __future__ import annotations

import uuid

import pytest

from app.students.models import Student, StudentStatus
from tests.integration.test_access_control import _person
from tests.integration.test_fees import _login, _login_admin, _student_payload

pytestmark = pytest.mark.asyncio


async def test_the_offices_can_load_programs_and_courses(app_client, admin_user, db_session):
    for n, role in enumerate(("ACCOUNTS_OFFICER", "EXAM_CONTROLLER", "LIBRARIAN", "STAFF")):
        p = await _person(app_client, db_session, f"AUS{n}", role, f"35202-8710{n:03d}-1")
        await _login(app_client, p["username"], p["pw"])
        assert (await app_client.get("/api/v1/programs")).status_code == 200, role
        assert (await app_client.get("/api/v1/academics/courses")).status_code == 200, role


async def test_student_search_forgives_how_it_is_typed(app_client, admin_user, db_session):
    await _login_admin(app_client)
    r = await app_client.post("/api/v1/students", json=_student_payload(cnic="35202-1234567-1"))
    assert r.status_code == 201, r.text
    sid, roll = r.json()["id"], r.json()["roll_number"]
    phone = (await app_client.get(f"/api/v1/students/{sid}")).json()["contact_no"]
    for q in ("3520212345671", "35202-1234567-1", roll.lower(), "+92" + phone[1:], phone):
        items = (await app_client.get("/api/v1/students", params={"q": q})).json()["items"]
        assert [i["id"] for i in items] == [sid], q


async def test_dashboard_by_program_counts_students_studying_now(app_client, admin_user, db_session):
    await _login_admin(app_client)
    r = await app_client.post("/api/v1/students", json=_student_payload(cnic="35202-1234568-2"))
    s = await db_session.get(Student, uuid.UUID(r.json()["id"]))
    s.status = StudentStatus.GRADUATED
    await db_session.commit()
    dash = (await app_client.get("/api/v1/reports/admin-dashboard")).json()
    assert dash["student_status_counts"]["graduated"] == 1
    assert sum(p["student_count"] for p in dash["students_by_program"]) == 0
