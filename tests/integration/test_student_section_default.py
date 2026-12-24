"""Every student has a section: A unless another is chosen (form, edit, import), and the form offers A-E plus the
sections already in use."""
from __future__ import annotations

import pytest

from tests.integration.test_access_scopes import _student, _two_programs

pytestmark = pytest.mark.asyncio
S = "/api/v1/students"


async def test_a_new_student_is_section_a_unless_another_is_chosen(app_client, admin_user):
    progs = await _two_programs(app_client)
    sid = await _student(app_client, 41, progs["SCA"])                  # no section given
    assert (await app_client.get(f"{S}/{sid}")).json()["section_label"] == "A"

    # changing it; a blank in an edit keeps the section they have (it is never emptied)
    assert (await app_client.patch(f"{S}/{sid}", json={"section_label": "Morning"})).status_code == 200
    assert (await app_client.get(f"{S}/{sid}")).json()["section_label"] == "Morning"
    assert (await app_client.patch(f"{S}/{sid}", json={"section_label": "  "})).status_code == 200
    assert (await app_client.get(f"{S}/{sid}")).json()["section_label"] == "Morning"

    options = (await app_client.get(f"{S}/section-options")).json()
    assert options[:5] == ["A", "B", "C", "D", "E"] and "Morning" in options and len(options) == len({o.lower() for o in options})


async def test_the_forms_offer_a_section_choice_with_a_chosen(app_client, admin_user):
    from tests.integration.test_fees import _login_admin

    await _login_admin(app_client)
    page = (await app_client.get("/dashboard/admin/students", headers={"accept": "text/html"})).text
    assert '<select id="as-section"' in page and '<option value="A" selected>A</option>' in page
    assert '<select id="es-section"' in page
    js = (await app_client.get("/static/js/students.js")).text
    assert "/api/v1/students/section-options" in js and "setSection(" in js


def test_an_imported_row_without_a_section_is_section_a():
    from app.imports.validators import validate_and_normalize_row
    from tests.unit.test_csv_validators import VALID_ROW

    assert validate_and_normalize_row(2, {**VALID_ROW, "section": ""}).normalized["section_label"] == "A"
    assert validate_and_normalize_row(2, {**VALID_ROW, "section": " b "}).normalized["section_label"] == "b"


async def test_the_office_can_put_a_section_a_student_in_section_b_with_a_reason(app_client, admin_user, db_session):
    import uuid

    from app.academics.models import Course, CourseProgram

    progs = await _two_programs(app_client)
    sid = await _student(app_client, 42, progs["SCA"])
    course = Course(code="SD101", title="Section Default", credit_hours=3)
    db_session.add(course)
    await db_session.flush()
    db_session.add(CourseProgram(course_id=course.id, program_id=uuid.UUID(progs["SCA"]), semester_number=1))
    await db_session.commit()
    r = await app_client.post("/api/v1/academics/offerings", json={"course_id": str(course.id), "term_label": "SCA 1st Fall 2026", "section_label": "B",
                                                                    "term_start_date": "2026-09-01", "term_end_date": "2027-01-15"})
    oid = r.json()["id"]
    r = await app_client.post(f"/api/v1/academics/offerings/{oid}/enroll-student", json={"student_id": sid})
    assert r.status_code == 422 and r.json()["error"]["details"]["overridable"] == "OTHER_SECTION", r.text
    r = await app_client.post(f"/api/v1/academics/offerings/{oid}/enroll-student", json={"student_id": sid, "override_reason": "Section B timetable suits her"})
    assert r.status_code == 201, r.text
