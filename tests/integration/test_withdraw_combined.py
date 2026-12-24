"""Withdrawal and combined classes: an enrollment made by mistake is removed as if it never happened (no W, no retake
later) while nothing is recorded; a withdrawal before the deadline is not an attempt; a student sees and is put into only
their own program's section of a combined class."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.academics.models import Course, CourseProgram, Enrollment
from app.audit.models import AuditLog
from tests.integration.test_access_scopes import _student, _two_programs
from tests.integration.test_fees import _login, _login_admin
from tests.integration.test_smart_timetable import _q as _q  # noqa: F401  (rate limits off)

pytestmark = pytest.mark.asyncio
AC = "/api/v1/academics"


async def _combined_course(client, db, progs):
    """CW101 in semester 1 of both programs, one section in each program's term, combined into one class."""
    course = Course(code="CW101", title="Combined Writing", credit_hours=3)
    db.add(course)
    await db.flush()
    for pid in progs.values():
        db.add(CourseProgram(course_id=course.id, program_id=uuid.UUID(pid), semester_number=1))
    await db.commit()
    ids = {}
    for code in ("SCA", "SCB"):
        r = await client.post(f"{AC}/offerings", json={"course_id": str(course.id), "term_label": f"{code} 1st Fall 2026", "section_label": "A",
                                                      "term_start_date": "2026-09-01", "term_end_date": "2027-01-15"})
        assert r.status_code == 201, r.text
        ids[code] = r.json()["id"]
        assert (await client.patch(f"{AC}/offerings/{ids[code]}", json={"is_open_for_enrollment": True})).status_code == 200
    r = await client.post(f"{AC}/offerings/{ids['SCA']}/combine", json={"offering_ids": [ids["SCB"]]})
    assert r.status_code == 200, r.text
    return course, ids


async def test_a_student_gets_only_their_own_programs_section_of_a_combined_class(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sa = await _student(app_client, 31, progs["SCA"])
    _course, ids = await _combined_course(app_client, db_session, progs)

    # the office: the other program's section is refused, pointing to the right one; an administrator may still, with a reason
    r = await app_client.post(f"{AC}/offerings/{ids['SCB']}/enroll-student", json={"student_id": sa})
    assert r.status_code == 422 and "SCA 1st Fall 2026 section A" in r.text, r.text
    assert r.json()["error"]["details"]["use_offering_id"] == ids["SCA"]
    r = await app_client.post(f"{AC}/offerings/{ids['SCA']}/enroll-student", json={"student_id": sa})
    assert r.status_code == 201, r.text

    # the student's own "Available this semester" list shows only their program's section
    student = (await app_client.get(f"/api/v1/students/{sa}")).json()
    await _login(app_client, student["roll_number"], "vertex123")
    await app_client.post("/api/v1/auth/change-password", json={"current_password": "vertex123", "new_password": "StudentPass123!"})
    await _login(app_client, student["roll_number"], "StudentPass123!")
    seen = [o["id"] for o in (await app_client.get(f"{AC}/offerings/eligible-for-me")).json()]
    assert ids["SCA"] in seen and ids["SCB"] not in seen


async def test_an_enrollment_made_by_mistake_is_removed_without_a_trace_and_no_retake_later(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sa = await _student(app_client, 32, progs["SCA"])
    _course, ids = await _combined_course(app_client, db_session, progs)
    enr = (await app_client.post(f"{AC}/offerings/{ids['SCA']}/enroll-student", json={"student_id": sa})).json()

    # withdrawn after the mistake (the old way), then shown on the profile with "Added by mistake"
    assert (await app_client.post(f"{AC}/enrollments/{enr['id']}/admin-withdraw", json={"reason": "wrong course"})).status_code == 200
    prof = (await app_client.get(f"/api/v1/students/{sa}/full-profile")).json()
    row = next(e for e in prof["enrollments"] if e["course_code"] == "CW101")
    assert row["status"] == "WITHDRAWN" and row["can_remove"] and row["can_manage"] and row["id"] == enr["id"]

    # the data checker lists it
    dc = (await app_client.get("/api/v1/data-check")).json()
    chk = next(c for c in dc["checks"] if c["key"] == "a_mistaken_withdrawal")
    assert chk["count"] >= 1 and any("CW101" in r["detail"] for r in chk["rows"])

    assert (await app_client.post(f"{AC}/enrollments/{enr['id']}/remove-mistake", json={"reason": "short"})).status_code == 422
    r = await app_client.post(f"{AC}/enrollments/{enr['id']}/remove-mistake", json={"reason": "Enrolled in the wrong course by mistake"})
    assert r.status_code == 200, r.text
    assert (await db_session.get(Enrollment, uuid.UUID(enr["id"]))) is None
    log = (await db_session.execute(select(AuditLog).where(AuditLog.action == "enrollment.removed_as_mistake"))).scalars().first()
    assert log is not None and log.log_metadata["reason"].startswith("Enrolled in the wrong")
    prof = (await app_client.get(f"/api/v1/students/{sa}/full-profile")).json()
    assert not [e for e in prof["enrollments"] if e["course_code"] == "CW101"]

    # enrolled again later: a first attempt, not a retake
    again = (await app_client.post(f"{AC}/offerings/{ids['SCA']}/enroll-student", json={"student_id": sa})).json()
    assert again["is_retake"] is False


async def test_an_early_withdrawal_is_not_an_attempt_and_recorded_work_blocks_removal(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sa = await _student(app_client, 33, progs["SCA"])
    course, ids = await _combined_course(app_client, db_session, progs)
    enr = (await app_client.post(f"{AC}/offerings/{ids['SCA']}/enroll-student", json={"student_id": sa})).json()
    assert (await app_client.post(f"{AC}/enrollments/{enr['id']}/admin-withdraw", json={"reason": "changed mind"})).status_code == 200

    # a second section of the course, in the same term: joining it after an early withdrawal is not a retake
    r = await app_client.post(f"{AC}/offerings", json={"course_id": str(course.id), "term_label": "SCA 1st Fall 2026", "section_label": "B",
                                                     "term_start_date": "2026-09-01", "term_end_date": "2027-01-15"})
    other = r.json()["id"]
    r = await app_client.post(f"{AC}/offerings/{other}/enroll-student", json={"student_id": sa, "override_reason": "Section B fits the timetable"})
    assert r.status_code == 201, r.text
    assert r.json()["is_retake"] is False

    from app.academics.service import EnrollmentService

    es = EnrollmentService(db_session)
    first = await db_session.get(Enrollment, uuid.UUID(enr["id"]))
    assert await es.removal_blockers(first) == []
    # had it been a late withdrawal (W), the later attempt is a retake
    first.withdrawal_reason = "LATE"
    await db_session.flush()
    assert await es.recheck_retakes(first.student_id, course.id) == 1
    second = await db_session.get(Enrollment, uuid.UUID(r.json()["id"]))
    assert second.is_retake is True
    await db_session.commit()


async def _signed_in_student(client, sid):
    roll = (await client.get(f"/api/v1/students/{sid}")).json()["roll_number"]
    await _login(client, roll, "vertex123")
    await client.post("/api/v1/auth/change-password", json={"current_password": "vertex123", "new_password": "StudentPass123!"})
    await _login(client, roll, "StudentPass123!")


async def _section(client, course_id, term):
    r = await client.post(f"{AC}/offerings", json={"course_id": str(course_id), "term_label": term, "section_label": "A",
                                                  "term_start_date": "2026-09-01", "term_end_date": "2027-01-15"})
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    assert (await client.patch(f"{AC}/offerings/{oid}", json={"is_open_for_enrollment": True})).status_code == 200
    return oid


async def test_two_batches_of_one_program_in_a_combined_class_see_only_their_own_terms_section(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)                              # "SCA 1st Fall 2026" is SCA's semester-1 batch
    t = await app_client.post(f"{AC}/academic-terms", json={"label": "SCA 3rd Fall 2026", "start_date": "2026-09-01", "end_date": "2027-01-15",
                                                            "program_id": progs["SCA"], "semester": 3})
    assert t.status_code in (200, 201), t.text
    course = Course(code="CW102", title="Combined Reading", credit_hours=3)
    db_session.add(course)
    await db_session.flush()
    db_session.add(CourseProgram(course_id=course.id, program_id=uuid.UUID(progs["SCA"]), semester_number=1))
    await db_session.commit()
    first, third = await _section(app_client, course.id, "SCA 1st Fall 2026"), await _section(app_client, course.id, "SCA 3rd Fall 2026")
    assert (await app_client.post(f"{AC}/offerings/{first}/combine", json={"offering_ids": [third]})).status_code == 200
    sa = await _student(app_client, 34, progs["SCA"])

    await _signed_in_student(app_client, sa)
    seen = [o["id"] for o in (await app_client.get(f"{AC}/offerings/eligible-for-me")).json()]
    assert first in seen and third not in seen                          # the 3rd-semester batch's section is not theirs


async def test_terms_without_a_program_go_by_who_is_already_in_each_section(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    for label in ("NPA Fall 2026", "NPB Fall 2026"):                     # terms made without a program
        assert (await app_client.post(f"{AC}/academic-terms", json={"label": label, "start_date": "2026-09-01", "end_date": "2027-01-15"})).status_code in (200, 201)
    course = Course(code="CW103", title="Combined Speaking", credit_hours=3)
    db_session.add(course)
    await db_session.flush()
    for pid in progs.values():
        db_session.add(CourseProgram(course_id=course.id, program_id=uuid.UUID(pid), semester_number=1))
    await db_session.commit()
    npa, npb = await _section(app_client, course.id, "NPA Fall 2026"), await _section(app_client, course.id, "npb fall 2026")
    assert (await app_client.post(f"{AC}/offerings/{npa}/combine", json={"offering_ids": [npb]})).status_code == 200
    a1, b1, a2 = await _student(app_client, 35, progs["SCA"]), await _student(app_client, 36, progs["SCB"]), await _student(app_client, 37, progs["SCA"])
    assert (await app_client.post(f"{AC}/offerings/{npa}/enroll-student", json={"student_id": a1})).status_code == 201
    assert (await app_client.post(f"{AC}/offerings/{npb}/enroll-student", json={"student_id": b1})).status_code == 201

    # the office putting another SCA student into SCB's section is told which one is theirs
    r = await app_client.post(f"{AC}/offerings/{npb}/enroll-student", json={"student_id": a2})
    assert r.status_code == 422 and r.json()["error"]["details"]["use_offering_id"] == npa, r.text

    await _signed_in_student(app_client, a2)
    seen = [o["id"] for o in (await app_client.get(f"{AC}/offerings/eligible-for-me")).json()]
    assert npa in seen and npb not in seen


async def test_the_data_check_finds_a_student_in_another_batchs_section_and_move_section_fixes_it(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sa = await _student(app_client, 38, progs["SCA"])
    _course, ids = await _combined_course(app_client, db_session, progs)
    r = await app_client.post(f"{AC}/offerings/{ids['SCB']}/enroll-student", json={"student_id": sa, "override_reason": "Placed here before the fix"})
    assert r.status_code == 201, r.text
    enr = r.json()["id"]

    chk = next(c for c in (await app_client.get("/api/v1/data-check")).json()["checks"] if c["key"] == "a_wrong_section")
    row = next(x for x in chk["rows"] if x["id"] == sa)
    assert "use SCA 1st Fall 2026 A" in row["detail"] and row["link"].endswith(ids["SCB"])

    # Move section offers the combined class's section in the other batch term, named with its term
    options = (await app_client.get(f"{AC}/enrollments/{enr}/sections")).json()
    assert [o["name"] for o in options] == ["A · SCA 1st Fall 2026"]
    r = await app_client.post(f"{AC}/enrollments/{enr}/move", json={"course_offering_id": ids["SCA"]})
    assert r.status_code == 200 and r.json()["course_offering_id"] == ids["SCA"], r.text
    chk = next(c for c in (await app_client.get("/api/v1/data-check")).json()["checks"] if c["key"] == "a_wrong_section")
    assert not [x for x in chk["rows"] if x["id"] == sa]
