"""Pay clearance: a salary is held until the month's duties are done (tasks; for teachers class attendance, lesson topics and
results of ended terms). Off by default; only an administrator can excuse someone."""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone

import pytest
from sqlalchemy import select

from app.academics.models import ClassSession, Course, CourseOffering, Enrollment, EnrollmentStatus, ResultSheet, ResultSheetStatus
from app.attendance.models import AttendanceCorrectionRequest
from app.core.config import settings
from app.notifications.models import Notification
from app.payroll.models import Payslip
from app.substitutes.models import ClassSubstitute
from app.tasks.models import Task, TaskStatus
from tests.integration.test_announcements import _student
from tests.integration.test_fees import _login_admin
from tests.integration.test_payroll import PR, THIS, _as, _team

pytestmark = pytest.mark.asyncio
PREV = (THIS - timedelta(days=1)).replace(day=1)         # last month: every class in it is over, whatever day the tests run
D = lambda n: PREV + timedelta(days=n)                    # noqa: E731


async def _uid(db, emp_id):
    from app.employees.models import Employee

    return (await db.execute(select(Employee.user_id).where(Employee.id == uuid.UUID(emp_id)))).scalar_one()


async def _setup(client, db, admin_user):
    """Teacher a: one class last month with no attendance and no topic, and a course whose term ended (with a student) whose
    results are not submitted. Librarian b: a task due last month still open."""
    team = await _team(client, db)
    a = uuid.UUID(team["a"]["id"])
    c = Course(code="PCL101", title="Clearance", credit_hours=3)
    db.add(c)
    await db.flush()
    teaching = CourseOffering(course_id=c.id, term_label="Clearance term", section_label="A", assigned_teacher_id=a,
                              term_start_date=D(-60), term_end_date=D(60))
    ended = CourseOffering(course_id=c.id, term_label="Old term", section_label="B", assigned_teacher_id=a,
                           term_start_date=D(-120), term_end_date=D(2))
    ancient = CourseOffering(course_id=c.id, term_label="Ancient term", section_label="C", assigned_teacher_id=a,
                             term_start_date=D(-400), term_end_date=D(-300))          # before the portal: never counts
    db.add_all([teaching, ended, ancient])
    await db.flush()
    cls = ClassSession(course_offering_id=teaching.id, session_date=D(9), start_time=time(9), end_time=time(10), room="R1")
    covered = ClassSession(course_offering_id=teaching.id, session_date=D(10), start_time=time(9), end_time=time(10), room="R1")
    db.add_all([cls, covered])
    await db.flush()
    await _login_admin(client)
    sid = (await client.get("/api/v1/students", params={"search": (await _student(client, 71))[0]})).json()["items"][0]["id"]
    for off in (ended, ancient):
        db.add(Enrollment(student_id=uuid.UUID(sid), course_offering_id=off.id, status=EnrollmentStatus.ENROLLED, enrolled_at=datetime.now(timezone.utc)))
    # a was on leave for the second class: a substitute (b, for the test) covered it -- it is never a's
    db.add(ClassSubstitute(class_session_id=covered.id, absent_employee_id=a, substitute_employee_id=uuid.UUID(team["b"]["id"]), status="PROPOSED"))
    b_user = await _uid(db, team["b"]["id"])
    due = datetime.combine(D(5), time(17), tzinfo=timezone.utc)
    db.add_all([Task(title="Stock-take of the reading room", description="Count", assigner_user_id=admin_user.id, assignee_user_id=b_user,
                     status=TaskStatus.ACCEPTED, deadline=due, original_deadline=due),
                Task(title="Already done, waiting for the assigner", description="x", assigner_user_id=admin_user.id, assignee_user_id=b_user,
                     status=TaskStatus.AWAITING_CONFIRMATION, deadline=due, original_deadline=due),
                Task(title="Due next month", description="x", assigner_user_id=admin_user.id, assignee_user_id=b_user,
                     status=TaskStatus.PENDING, deadline=due + timedelta(days=40), original_deadline=due + timedelta(days=40))])
    await db.commit()
    return team, {"cls": cls.id, "covered": covered.id, "ended": ended.id, "teaching": teaching.id}


def _row(report, team, who):
    return next(p for p in report["people"] if p["employee_id"] == team[who]["id"])


async def test_off_by_default_nothing_is_held(app_client, admin_user, db_session):
    team, _ids = await _setup(app_client, db_session, admin_user)
    assert int(settings.pay_clearance_on) == 0
    await _as(app_client, team, "officer")
    run = (await app_client.post(f"{PR}/runs", json={"month": str(PREV)})).json()
    assert run["held_count"] == 0
    rep = (await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json()
    assert rep["on"] is False


async def test_not_clear_holds_the_salary_until_done_and_only_an_admin_can_excuse(app_client, admin_user, db_session, monkeypatch):
    monkeypatch.setattr(settings, "pay_clearance_on", 1)
    team, ids = await _setup(app_client, db_session, admin_user)
    await _as(app_client, team, "officer")
    rep = (await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json()
    a, b = _row(rep, team, "a"), _row(rep, team, "b")
    assert a["status"] == "NOT_CLEAR" and {i["key"]: i["count"] for i in a["items"]} == {"ATTENDANCE": 1, "TOPICS": 1, "RESULTS": 1}, a
    assert b["status"] == "NOT_CLEAR" and {i["key"]: i["count"] for i in b["items"]} == {"TASKS": 1}, b      # done-awaiting and next month don't count
    assert rep["can_excuse"] is False

    run = (await app_client.post(f"{PR}/runs", json={"month": str(PREV)})).json()
    slips = {s["employee_id"]: s for s in run["payslips"]}
    assert slips[team["a"]["id"]]["held"] and "class without attendance" in slips[team["a"]["id"]]["held_reason"]
    assert slips[team["b"]["id"]]["held"] and slips[team["b"]["id"]]["held_reason"].startswith("Not clear: 1 task")
    told = (await db_session.execute(select(Notification.title).where(Notification.user_id == await _uid(db_session, team["b"]["id"])))).scalars().all()
    assert any("is held" in t for t in told)

    # the accounts office cannot simply untick it, nor excuse anyone
    bslip = slips[team["b"]["id"]]["id"]
    no = await app_client.patch(f"{PR}/runs/{run['id']}/payslips/{bslip}", json={"held": False})
    assert no.status_code == 422 and "not clear" in no.json()["error"]["message"]
    assert (await app_client.post(f"{PR}/clearance/excuses", json={"employee_id": team["b"]["id"], "month": str(PREV), "reason": "Was ill all week"})).status_code == 403

    # an administrator excuses b: the draft follows at once
    await _login_admin(app_client)
    ok = await app_client.post(f"{PR}/clearance/excuses", json={"employee_id": team["b"]["id"], "month": str(PREV), "reason": "Was ill all week"})
    assert ok.status_code == 201, ok.text
    again = await app_client.post(f"{PR}/clearance/excuses", json={"employee_id": team["b"]["id"], "month": str(PREV), "reason": "Twice"})
    assert again.status_code == 422
    slip_b = await db_session.get(Payslip, uuid.UUID(bslip))
    await db_session.refresh(slip_b)
    assert slip_b.held is False and slip_b.clearance_hold is False

    # the teacher catches up: a correction request for the class, its topic, and the result submitted
    db_session.add(AttendanceCorrectionRequest(class_session_id=ids["cls"], reason="Forgot", present_student_ids=[], status="PENDING"))
    cs = await db_session.get(ClassSession, ids["cls"])
    cs.title = "Introduction"
    db_session.add(ResultSheet(course_offering_id=ids["ended"], status=ResultSheetStatus.SUBMITTED))
    await db_session.commit()
    await _as(app_client, team, "officer")
    rec = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    assert not {s["employee_id"]: s for s in rec["payslips"]}[team["a"]["id"]]["held"]
    rep = (await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json()
    assert _row(rep, team, "a")["status"] == "CLEAR" and _row(rep, team, "b")["status"] == "EXCUSED"


async def test_a_hand_made_hold_is_never_touched_and_the_person_sees_why(app_client, admin_user, db_session, monkeypatch):
    monkeypatch.setattr(settings, "pay_clearance_on", 1)
    monkeypatch.setattr(settings, "pay_clearance_warn_from_day", 1)
    team, ids = await _setup(app_client, db_session, admin_user)
    await _as(app_client, team, "officer")
    run = (await app_client.post(f"{PR}/runs", json={"month": str(PREV)})).json()
    aslip = {s["employee_id"]: s for s in run["payslips"]}[team["a"]["id"]]["id"]

    # the teacher sees the dialog's content: last month's salary held, and why
    await _as(app_client, team, "a")
    me = (await app_client.get(f"{PR}/clearance/me")).json()
    assert me["on"] and me["show"] and me["held"] and me["held"][0]["month"] == str(PREV)
    assert {i["key"] for i in me["held"][0]["items"]} == {"ATTENDANCE", "TOPICS", "RESULTS"} and me["held"][0]["now_clear"] is False

    # the office holds a's slip for its own reason; even once a is clear, that hold stays
    await _as(app_client, team, "officer")
    r = await app_client.patch(f"{PR}/runs/{run['id']}/payslips/{aslip}", json={"held": True, "held_reason": "Bank details missing"})
    assert r.status_code == 200, r.text
    cs = await db_session.get(ClassSession, ids["cls"])
    cs.title, cs.attendance_taken_at = "Intro", datetime.now(timezone.utc)
    db_session.add(ResultSheet(course_offering_id=ids["ended"], status=ResultSheetStatus.PUBLISHED))
    await db_session.commit()
    rec = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    mine = {s["employee_id"]: s for s in rec["payslips"]}[team["a"]["id"]]
    assert mine["held"] and mine["held_reason"] == "Bank details missing"

    # turning pay clearance off lets every clearance hold go at the next recalculation
    monkeypatch.setattr(settings, "pay_clearance_on", 0)
    rec = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    assert not {s["employee_id"]: s for s in rec["payslips"]}[team["b"]["id"]]["held"]


async def test_settings_show_the_pay_clearance_rules(app_client, admin_user):
    await _login_admin(app_client)
    keys = {p["key"]: p for p in (await app_client.get("/api/v1/policy")).json()}
    for k in ("pay_clearance_on", "pay_clearance_warn_from_day", "pay_clearance_tasks", "pay_clearance_class_attendance",
              "pay_clearance_lesson_topics", "pay_clearance_results", "pay_clearance_results_grace_days", "pay_clearance_results_lookback_days"):
        assert k in keys and keys[k]["ui"]["section"] == "Pay clearance"
    assert keys["pay_clearance_on"]["value"] == 0


async def test_someone_who_left_counts_only_up_to_their_last_day(app_client, admin_user, db_session, monkeypatch):
    """A teacher who left in the month is still paid for the days worked, so they are on the list -- but classes left on
    their name after their last day are not theirs, and someone who left before the month is not checked at all."""
    from app.employees.models import Employee, EmployeeStatus

    monkeypatch.setattr(settings, "pay_clearance_on", 1)
    team, ids = await _setup(app_client, db_session, admin_user)        # a's unmarked classes are on D(9) and D(10)
    emp = await db_session.get(Employee, uuid.UUID(team["a"]["id"]))
    emp.status, emp.left_on = EmployeeStatus.TERMINATED, D(5)            # left before both classes and the term's end + grace
    await db_session.commit()
    await _as(app_client, team, "officer")
    rep = (await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json()
    a = _row(rep, team, "a")
    assert a["left_on"] == str(D(5)) and a["status"] == "CLEAR", a
    # had the class been before the last day, it would count
    cs = await db_session.get(ClassSession, ids["cls"])
    cs.session_date = D(3)
    await db_session.commit()
    a = _row((await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json(), team, "a")
    assert a["status"] == "NOT_CLEAR" and {i["key"] for i in a["items"]} >= {"ATTENDANCE", "TOPICS"} and "RESULTS" not in {i["key"] for i in a["items"]}
    # the month after they left: not on the list at all
    nxt = (await app_client.get(f"{PR}/clearance", params={"month": str(THIS)})).json()
    assert team["a"]["id"] not in {p["employee_id"] for p in nxt["people"]}


async def test_someone_who_left_without_notice_is_not_paid_so_nothing_is_held(app_client, admin_user, db_session, monkeypatch):
    """A resignation short of the notice period (or leaving with no notice at all) means the month's worked days are not paid,
    so pay clearance shows them as "Not paid" and never holds their payslip. Enough notice, or a termination, and the
    normal check is back (up to the last day)."""
    from app.employees.models import Employee, EmployeeStatus

    monkeypatch.setattr(settings, "pay_clearance_on", 1)
    team, _ids = await _setup(app_client, db_session, admin_user)       # a's unmarked classes are on D(9) and D(10)
    emp = await db_session.get(Employee, uuid.UUID(team["a"]["id"]))
    emp.status, emp.left_on, emp.leaving_type, emp.notice_given_on = EmployeeStatus.TERMINATED, D(12), "RESIGNED", None
    await db_session.commit()
    await _as(app_client, team, "officer")
    a = _row((await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json(), team, "a")
    assert a["status"] == "NOT_PAID" and a["items"] == [] and a["not_paid"]["short"] == settings.payroll_notice_days, a
    run = (await app_client.post(f"{PR}/runs", json={"month": str(PREV)})).json()
    slip = {s["employee_id"]: s for s in run["payslips"]}[team["a"]["id"]]
    assert not slip["held"], slip

    # a few days' notice is still short
    emp.notice_given_on = D(2)
    await db_session.commit()
    a = _row((await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json(), team, "a")
    assert a["status"] == "NOT_PAID" and a["not_paid"]["short"] == settings.payroll_notice_days - 10, a

    # full notice: paid for the days worked, so the duties count again
    emp.notice_given_on = D(12) - timedelta(days=settings.payroll_notice_days)
    await db_session.commit()
    a = _row((await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json(), team, "a")
    assert a["status"] == "NOT_CLEAR" and a.get("not_paid") is None and {i["key"] for i in a["items"]} >= {"ATTENDANCE", "TOPICS"}, a

    # terminated by the institute: paid for the days worked, so checked as usual
    emp.leaving_type, emp.notice_given_on = "TERMINATED", None
    await db_session.commit()
    a = _row((await app_client.get(f"{PR}/clearance", params={"month": str(PREV)})).json(), team, "a")
    assert a["status"] == "NOT_CLEAR" and a.get("not_paid") is None, a


async def test_last_month_is_shown_before_the_payroll_is_made(app_client, admin_user, db_session, monkeypatch):
    """From the 1st until the accounts office makes last month's payroll, the dialog shows last month's open items every
    day (whatever the warn-from day); once the payroll is made, its holds take over. Someone hired after that month is not asked."""
    from app.employees.models import Employee

    monkeypatch.setattr(settings, "pay_clearance_on", 1)
    monkeypatch.setattr(settings, "pay_clearance_warn_from_day", 31)          # the current month would never show
    team, _ids = await _setup(app_client, db_session, admin_user)
    await _as(app_client, team, "a")
    me = (await app_client.get(f"{PR}/clearance/me")).json()
    assert me["show"] and me["previous"]["month"] == str(PREV) and not me["held"]
    assert {i["key"] for i in me["previous"]["items"]} >= {"ATTENDANCE", "TOPICS"}
    # the payroll for last month is made: from now on it is "held", not "previous"
    await _as(app_client, team, "officer")
    assert (await app_client.post(f"{PR}/runs", json={"month": str(PREV)})).status_code in (200, 201)
    await _as(app_client, team, "a")
    me = (await app_client.get(f"{PR}/clearance/me")).json()
    assert me["previous"] is None and me["held"] and me["show"]
    # hired after last month: nothing of it is theirs
    emp = await db_session.get(Employee, uuid.UUID(team["b"]["id"]))
    emp.hire_date = THIS + timedelta(days=1)
    await db_session.commit()
    from app.payroll.clearance import ClearanceService
    r = await ClearanceService(db_session).check(emp, PREV)
    assert r["clear"] and r["items"] == []
