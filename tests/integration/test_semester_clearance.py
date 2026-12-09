"""Semester clearance: before ending a term the administrator sees, course by course, classes held with no attendance,
attendance not locked, results not published, the classes still scheduled and the teacher who is freed. Ending early
cancels the remaining classes (the term ends today) and frees the teachers; who taught stays on record."""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.academics.models import ClassSession, ClassSessionStatus, CourseOffering, Enrollment, EnrollmentStatus
from tests.integration.test_module3_sections_allocation import _admin, _course, _offering, _period, _program, _slot, _student, _teacher
from tests.integration.test_weekly_timetable import SPAN, TODAY

pytestmark = pytest.mark.asyncio
ES = "/api/v1/academics/end-semester"


async def test_clearance_then_ending_early_cancels_remaining_classes(app_client, admin_user, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "require_results_before_end_semester", True)          # the institute's default
    await _admin(app_client)
    bscs = await _program(db_session, "BSCS")
    p1 = await _period(app_client, "09:00:00", "10:00:00")
    t1 = await _teacher(app_client, db_session, "CLA", "35202-9100001-1")
    t2 = await _teacher(app_client, db_session, "CLB", "35202-9100002-2")
    term = "BSCS 1st Fall 2026"
    o1 = await _offering(app_client, await _course(app_client, "CL-101", str(bscs.id), 1), term=term, teacher=t1, **SPAN)
    o2 = await _offering(app_client, await _course(app_client, "CL-102", str(bscs.id), 1), term=term, teacher=t2, **SPAN)
    for oid, day in ((o1, "MONDAY"), (o2, "TUESDAY")):
        assert (await _slot(app_client, oid, p1, "R-1", day=day)).status_code == 201
    st = await _student(db_session, 41, bscs)
    db_session.add(Enrollment(student_id=st.id, course_offering_id=uuid.UUID(o1), status=EnrollmentStatus.ENROLLED, enrolled_at=datetime.now(timezone.utc)))
    # two classes held with no attendance taken, on days that are not Monday (the weekly slot makes its own Monday classes)
    for back in [b for b in range(3, 17) if (TODAY - timedelta(days=b)).weekday() != 0][:2]:
        db_session.add(ClassSession(course_offering_id=uuid.UUID(o1), session_date=TODAY - timedelta(days=back), start_time=time(9), end_time=time(10),
                                    room="R-1", status=ClassSessionStatus.SCHEDULED))
    await db_session.commit()

    p = (await app_client.get(f"{ES}/preview", params={"term_label": term})).json()
    c1 = next(c for c in p["clearance"] if c["course"].startswith("CL-101"))
    c2 = next(c for c in p["clearance"] if c["course"].startswith("CL-102"))
    held = c1["unmarked_count"]                               # the two added + the past Mondays made from the weekly slot
    assert held >= 2 and c1["students"] == 1 and c1["result"] == "NONE" and not c1["attendance_locked"]
    assert c1["pending"][0] == f"{held} class(es) not marked" and "result not started" in c1["pending"]
    assert c2["pending"] == []                                # no students: nothing to finish
    assert c1["remaining_classes"] > 0 and c2["remaining_classes"] > 0
    assert p["totals"]["classes_not_marked"] == held + c2["unmarked_count"] and p["totals"]["results_not_published"] == 1 and len(p["totals"]["teachers_freed"]) == 2
    assert p["override_needed"] is True

    assert (await app_client.post(ES, params={"term_label": term})).status_code == 422          # pending: a reason is needed
    done = await app_client.post(ES, params={"term_label": term, "override_reason": "Semester closed early by the board"})
    assert done.status_code == 200, done.text
    assert done.json()["classes_cancelled"] == p["totals"]["classes_to_cancel"] and done.json()["teachers_freed"] == 2

    db_session.expire_all()
    off = await db_session.get(CourseOffering, uuid.UUID(o1))
    assert off.term_end_date == TODAY and str(off.assigned_teacher_id) == t1                    # who taught stays on record
    left = (await db_session.execute(select(func.count()).select_from(ClassSession).where(
        ClassSession.course_offering_id.in_([uuid.UUID(o1), uuid.UUID(o2)]), ClassSession.status == ClassSessionStatus.SCHEDULED,
        ClassSession.session_date > TODAY))).scalar_one()
    assert left == 0
