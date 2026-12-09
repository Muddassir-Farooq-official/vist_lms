"""Attendance audit: the marking window runs from the END of the class; teachers are reminded when a class ends unmarked
and before the register closes; a combined class is one entry (with a plain label) on the teacher's schedule and the
weekly timetable; a spreadsheet import does not add a student who is very likely already on record."""
from __future__ import annotations

from datetime import date, datetime, time

import pytest
from sqlalchemy import select

from app.academics.models import ClassSession
from app.attendance.service import AttendanceService
from app.core.exceptions import BusinessRuleViolationError
from app.imports.service import ImportService
from app.imports.validators import RowValidationResult
from app.notifications.models import Notification
from app.teaching.service import REMIND_END, REMIND_SOON, TeachingService
from tests.integration.test_access_scopes import _student, _two_programs
from tests.integration.test_attendance_and_grading import _get_or_create_period
from tests.integration.test_teaching import D0, _class_with_teacher, _clock, _employee
from tests.integration.test_teaching import _no_login_throttle as _no_login_throttle  # noqa: F401
from tests.integration.test_withdraw_combined import _combined_course

pytestmark = pytest.mark.asyncio
AC = "/api/v1/academics"


async def test_the_window_runs_from_the_end_of_the_class_and_teachers_are_reminded(app_client, admin_user, db_session, monkeypatch):
    offering_id, studs, teacher, sessions = await _class_with_teacher(app_client, db_session, "AW1")   # 09:00-10:00 on D0
    svc, teach = AttendanceService(db_session), TeachingService(db_session)
    cs = await db_session.get(ClassSession, sessions[0])
    teacher_user = teacher["user_id"] if "user_id" in teacher else None

    _clock(monkeypatch, datetime.combine(D0, time(9, 50)))            # during the class: nothing to remind yet
    assert await teach.remind_teachers() == 0
    _clock(monkeypatch, datetime.combine(D0, time(10, 5)))            # the class ended unmarked
    assert await teach.remind_teachers() == 1
    assert await teach.remind_teachers() == 0                         # once
    _clock(monkeypatch, datetime.combine(D0, time(10, 22)))           # 8 minutes before the 10:30 close
    assert await teach.remind_teachers() == 1
    notes = (await db_session.execute(select(Notification).where(Notification.title.in_([REMIND_END, REMIND_SOON])))).scalars().all()
    assert {n.title for n in notes} == {REMIND_END, REMIND_SOON} and all(str(cs.id) in n.link for n in notes)
    assert "10:30" in next(n.message for n in notes if n.title == REMIND_END)
    if teacher_user:
        assert {str(n.user_id) for n in notes} == {str(teacher_user)}

    # a teacher marking 20 minutes after the class ended is on time; 35 minutes after, it needs the office
    await svc.mark_session(cs.id, present_student_ids=[__import__("uuid").UUID(studs[0][0])], actor_id=admin_user.id, actor_is_admin=False)
    _clock(monkeypatch, datetime.combine(D0, time(10, 35)))
    with pytest.raises(BusinessRuleViolationError, match="window"):
        await svc.mark_session(cs.id, present_student_ids=[], actor_id=admin_user.id, actor_is_admin=False)
    await db_session.rollback()
    assert await teach.remind_teachers() == 0                         # closed (and taken): nothing more


async def test_a_combined_class_is_one_labelled_entry_for_the_teacher(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    _course, ids = await _combined_course(app_client, db_session, progs)
    teacher = await _employee(app_client, db_session, "CMB", cnic="35202-9200077-1")
    assert (await app_client.patch(f"{AC}/offerings/{ids['SCA']}", json={"assigned_teacher_id": teacher["id"]})).status_code == 200
    period = await _get_or_create_period(app_client, "11:00:00", "12:00:00")
    r = await app_client.post(f"{AC}/offerings/{ids['SCA']}/timetable-slots", json={"day_of_week": "TUESDAY", "period_id": period, "room": "CR1"})
    assert r.status_code == 201, r.text

    off = (await app_client.get(f"{AC}/offerings/{ids['SCB']}")).json()
    assert off["combined_label"] == "Combined class: SCA Program + SCB Program" and off["combined_group_id"]

    week = (await app_client.get(f"{AC}/timetable/weekly", params={"teacher_id": teacher["id"]})).json()
    tuesday = [e for c in week["cells"] if c["day"] == "TUESDAY" for e in c["entries"] if e["course_code"] == "CW101"]
    assert len(tuesday) == 1 and tuesday[0]["combined_label"].startswith("Combined class")
    assert set(tuesday[0]["program_codes"]) >= {"SCA", "SCB"}


async def test_an_import_row_that_is_likely_a_student_already_on_record_is_not_imported(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sid = await _student(app_client, 41, progs["SCA"])
    from app.students.models import Student

    st = await db_session.get(Student, __import__("uuid").UUID(sid))
    st.cnic = None                                                     # kept without a CNIC
    await db_session.commit()

    def row(n, first, last, dob, cnic=None):
        return RowValidationResult(row_number=n, normalized={"first_name": first, "last_name": last, "date_of_birth": dob, "cnic": cnic})

    rows = [row(2, st.first_name, st.last_name, st.date_of_birth, "35202-8411111-1"),      # the same student again
            row(3, "Hina", "Ali", date(2005, 3, 3), None), row(4, "Hina", "Ali", date(2005, 3, 3), "35202-8411112-2"),   # twice in the file
            row(5, "Sara", "Ali", date(2005, 3, 3), "35202-8411113-3"), row(6, "Sara", "Ali", date(2005, 3, 3), "35202-8411114-4")]  # two CNICs: twins
    await ImportService(db_session)._likely_duplicates(rows)
    bad = {r.row_number: r.errors[0].error_type for r in rows if r.errors}
    assert bad == {2: "LIKELY_DUPLICATE", 4: "LIKELY_DUPLICATE_IN_FILE"}


async def test_a_student_is_never_in_two_sections_of_a_combined_class(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sa = await _student(app_client, 42, progs["SCA"])
    _course, ids = await _combined_course(app_client, db_session, progs)
    assert (await app_client.post(f"{AC}/offerings/{ids['SCA']}/enroll-student", json={"student_id": sa})).status_code == 201
    # even an administrator overriding the "other program's section" rule cannot add the second section
    r = await app_client.post(f"{AC}/offerings/{ids['SCB']}/enroll-student", json={"student_id": sa, "override_reason": "Trying the other section too"})
    assert r.status_code == 422 and "already" in r.text.lower(), r.text
