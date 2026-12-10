"""Attendance integrity: a register sent days late carries a penalty on the teacher's next payslip (after approval, can be
waived), and changes that may favour a student are listed for the principal and administration to check."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.attendance.integrity import penalties_payable
from app.attendance.models import AttendanceFlag, AttendanceLatePenalty
from app.core.clock import institute_today
from app.core.config import settings
from app.employees.models import Employee
from app.notifications.models import Notification
from tests.integration.test_attendance_and_grading import _create_n_sessions, _login, _login_admin, _setup_offering_with_enrolled_students
from tests.integration.test_module4_attendance import _no_login_throttle, _teacher_assigned, _teacher_login  # noqa: F401

pytestmark = pytest.mark.asyncio
CHECKS = "/api/v1/attendance/checks"


async def _request(client, session_id, present, reason="Was on exam duty that day"):
    r = await client.post(f"/api/v1/attendance/sessions/{session_id}/correction-request", json={"reason": reason, "present_student_ids": present})
    assert r.status_code == 201, r.text
    return r.json()


async def _approve(client, rid):
    r = await client.post(f"/api/v1/attendance/correction-requests/{rid}/decision", json={"approve": True})
    assert r.status_code == 200, r.text


async def test_late_register_penalty_on_approval_waived_and_switched_off(app_client, admin_user, db_session, monkeypatch):
    monkeypatch.setattr(settings, "attendance_late_after_days", 2)
    monkeypatch.setattr(settings, "attendance_late_penalty", 200.0)
    offering_id, studs = await _setup_offering_with_enrolled_students(app_client, code="LATE1", n_students=1)
    s1 = studs[0][0]
    sess = await _create_n_sessions(app_client, offering_id, 3)
    username = await _teacher_assigned(app_client, db_session, offering_id, code="LTCH", cnic="35202-9100301-1")
    await _teacher_login(app_client, username)
    cfg = (await app_client.get("/api/v1/attendance/config")).json()
    assert cfg["late_after_days"] == 2 and cfg["late_penalty"] == 200
    req = await _request(app_client, sess[0], [s1])
    assert req["is_late"] and req["late_penalty"] == 200
    assert (await app_client.get(CHECKS)).status_code == 403                       # teachers do not see the checks

    await _login_admin(app_client)
    pending = (await app_client.get("/api/v1/attendance/correction-requests", params={"status": "pending"})).json()
    assert pending[0]["is_late"] and pending[0]["late_penalty"] == 200
    await _approve(app_client, req["id"])
    emp = (await db_session.execute(select(Employee).where(Employee.first_name == "LTCH"))).scalar_one()
    pen = (await db_session.execute(select(AttendanceLatePenalty).where(AttendanceLatePenalty.employee_id == emp.id))).scalars().all()
    assert len(pen) == 1 and float(pen[0].amount) == 200 and pen[0].days_late >= 2
    told = (await db_session.execute(select(Notification).where(Notification.user_id == emp.user_id,
                                                                Notification.title == "Attendance correction approved"))).scalars().all()
    assert told and "Rs. 200" in told[-1].message
    assert [p.id for p in await penalties_payable(db_session, emp.id, institute_today(), uuid.uuid4())] == [pen[0].id]

    ck = (await app_client.get(CHECKS)).json()
    row = next(p for p in ck["penalties"] if p["employee_id"] == str(emp.id))
    assert row["status"] == "DUE" and float(row["amount"]) == 200 and ck["settings"]["late_penalty"] == 200
    assert (await app_client.post(f"{CHECKS}/penalties/{row['id']}/waive", json={"reason": "no"})).status_code == 422
    assert (await app_client.post(f"{CHECKS}/penalties/{row['id']}/waive", json={"reason": "Was in hospital, has a note"})).status_code == 200
    assert await penalties_payable(db_session, emp.id, institute_today(), uuid.uuid4()) == []
    assert next(p for p in (await app_client.get(CHECKS)).json()["penalties"] if p["id"] == row["id"])["status"] == "WAIVED"
    assert (await app_client.get("/dashboard/admin/attendance-checks")).status_code == 200

    # rejected: no penalty; switched off: not late at all
    await _login(app_client, username, "TeacherNew12345!")
    r2 = await _request(app_client, sess[1], [s1], "Second register please")
    await _login_admin(app_client)
    assert (await app_client.post(f"/api/v1/attendance/correction-requests/{r2['id']}/decision", json={"approve": False, "note": "No"})).status_code == 200
    monkeypatch.setattr(settings, "attendance_late_after_days", 0)
    await _login(app_client, username, "TeacherNew12345!")
    r3 = await _request(app_client, sess[2], [s1], "Third register please")
    assert not r3["is_late"] and r3["late_penalty"] is None
    assert len((await db_session.execute(select(AttendanceLatePenalty).where(AttendanceLatePenalty.employee_id == emp.id))).scalars().all()) == 1


async def test_changes_that_may_favour_a_student_are_flagged_and_checked(app_client, admin_user, db_session, monkeypatch):
    monkeypatch.setattr(settings, "attendance_late_penalty", 0.0)                  # this test is about the flags
    monkeypatch.setattr(settings, "attendance_eligibility_threshold_percent", 50.0)
    offering_id, studs = await _setup_offering_with_enrolled_students(app_client, code="FAV1", n_students=2)
    s1 = studs[0][0]
    sess = await _create_n_sessions(app_client, offering_id, 3)
    username = await _teacher_assigned(app_client, db_session, offering_id, code="FTCH", cnic="35202-9100302-2")
    first_login = True
    for n, sid in enumerate(sess):
        # the register first goes in with everyone absent, then the teacher asks for the same student to be made present
        for present in ([], [s1]):
            if first_login:
                await _teacher_login(app_client, username)
                first_login = False
            else:
                await _login(app_client, username, "TeacherNew12345!")
            req = await _request(app_client, sid, present, f"Register {n} {'again' if present else 'first'}")
            await _login_admin(app_client)
            await _approve(app_client, req["id"])

    flags = (await db_session.execute(select(AttendanceFlag).order_by(AttendanceFlag.created_at))).scalars().all()
    assert len(flags) == 3 and all(f.student_id == uuid.UUID(s1) and f.from_status == "ABSENT" and f.to_status == "PRESENT" for f in flags)
    assert all({"ABSENT_TO_PRESENT", "LATE_EDIT"} <= set(f.kinds) for f in flags)
    assert "NEAR_LIMIT" in flags[0].kinds                                          # 0% -> 100%, over the 50% minimum
    assert "REPEATED" not in flags[1].kinds and "REPEATED" in flags[2].kinds       # the third time this month
    assert flags[0].applied_by != flags[0].teacher_user_id                         # asked by the teacher, applied by the office

    ck = (await app_client.get(CHECKS)).json()
    mine = [x for x in ck["items"] if x["teacher"] == "FTCH T"]
    assert len(mine) == 3 and any(t["teacher"] == "FTCH T" and t["flags"] == 3 and t["students"] == 1 for t in ck["teachers"])
    assert "Absent changed to present" in mine[0]["kind_labels"]
    ok = await app_client.post(f"{CHECKS}/flags/{mine[0]['id']}/checked", json={"note": "Medical note seen"})
    assert ok.status_code == 200
    left = [x for x in (await app_client.get(CHECKS)).json()["items"] if x["teacher"] == "FTCH T"]
    assert len(left) == 2
    every = [x for x in (await app_client.get(CHECKS, params={"show": "all"})).json()["items"] if x["teacher"] == "FTCH T"]
    assert len(every) == 3 and any(x["check_note"] == "Medical note seen" for x in every)

    # the office's own corrections are not flagged
    await app_client.post(f"/api/v1/attendance/sessions/{sess[0]}/mark", json={"present_student_ids": [s1, studs[1][0]], "late_note": "Office fixed it"})
    assert len((await db_session.execute(select(AttendanceFlag))).scalars().all()) == 3
