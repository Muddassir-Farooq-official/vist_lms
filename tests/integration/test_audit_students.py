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


def test_csv_from_excel_is_read_whichever_way_it_was_saved():
    from app.core.csvtext import decode_csv
    from app.core.exceptions import ValidationAppError

    assert decode_csv("roll_number,name\n24001,Khán\n".encode("utf-8-sig")) == "roll_number,name\n24001,Khán\n"
    assert decode_csv("roll_number,name\n24001,Khán\n".encode("cp1252")) == "roll_number,name\n24001,Khán\n"   # Excel's plain "CSV"
    with pytest.raises(ValidationAppError, match="Excel workbook"):
        decode_csv(b"PK\x03\x04 rest of an xlsx")


async def test_reg_numbers_from_a_windows_csv_and_an_xlsx_by_mistake(app_client, admin_user, db_session):
    await _login_admin(app_client)
    r = await app_client.post("/api/v1/students", json=_student_payload(cnic="35202-1234569-3"))
    roll = r.json()["roll_number"]
    body = f"roll_number,name,reg_number\n{roll},Fee Payér,2024-UOS-123\n".encode("cp1252")
    up = await app_client.post("/api/v1/students/reg-numbers/import", params={"dry_run": "false"}, files={"file": ("regs.csv", body, "text/csv")})
    assert up.status_code == 200 and up.json().get("applied") == 1, up.text
    bad = await app_client.post("/api/v1/students/reg-numbers/import", files={"file": ("regs.xlsx", b"PK\x03\x04xx", "application/octet-stream")})
    assert bad.status_code == 422 and "Excel workbook" in bad.text
