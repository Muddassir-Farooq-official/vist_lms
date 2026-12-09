"""Academic summary: classes marked on time / late / not marked per teacher, results still to do once a term has
ended, class averages, the weekly trend, programs, students below the minimum -- and the PDF with graphs."""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone

import pytest

from app.academics.models import ClassSession
from app.attendance.models import AttendanceRecord, AttendanceStatus
from app.reports.academic_summary import AcademicSummary
from tests.integration.test_attendance_and_grading import _create_n_sessions, _login_admin, _setup_offering_with_enrolled_students
from tests.integration.test_teaching import _employee

pytestmark = pytest.mark.asyncio
API = "/api/v1/reports/academic-summary"
PKT = timezone(timedelta(hours=5))


async def test_the_summary_shows_who_has_not_marked_results_to_do_and_attendance(app_client, admin_user, db_session):
    off, studs = await _setup_offering_with_enrolled_students(app_client, code="ASM1", n_students=2, cnic_base=7311)   # Jan-Mar 2026: over
    teacher = await _employee(app_client, db_session, "ASM", cnic="35202-9200311-1")
    await _login_admin(app_client)
    assert (await app_client.patch(f"/api/v1/academics/offerings/{off}", json={"assigned_teacher_id": teacher["id"]})).status_code == 200
    sessions = await _create_n_sessions(app_client, off, 3)
    a, b = (uuid.UUID(s[0]) for s in studs)

    # class 1 marked 5 minutes after it ended (on time), class 2 two days later (late), the rest never marked
    for i, when in ((0, timedelta(minutes=5)), (1, timedelta(days=2))):
        cs = await db_session.get(ClassSession, uuid.UUID(sessions[i]))
        cs.attendance_taken_at = (datetime.combine(cs.session_date, time(10, 0), tzinfo=PKT) + when).astimezone(timezone.utc)
        db_session.add(AttendanceRecord(class_session_id=cs.id, student_id=a, status=AttendanceStatus.PRESENT, marked_at=cs.attendance_taken_at))
        db_session.add(AttendanceRecord(class_session_id=cs.id, student_id=b, status=AttendanceStatus.ABSENT, marked_at=cs.attendance_taken_at))
    await db_session.commit()

    terms = (await app_client.get(f"{API}/terms")).json()
    assert "Fall 2026" in [t["label"] for t in terms]
    r = await app_client.get(API, params={"terms": "Fall 2026"})
    assert r.status_code == 200, r.text
    d = r.json()
    t = next(x for x in d["teachers"] if x["teacher"] == f"{teacher['first_name']} {teacher['last_name']}")
    total = len([s for s in (await app_client.get(f"/api/v1/academics/offerings/{off}/class-sessions")).json() if s["status"] != "CANCELLED"])
    assert t["held"] == total and t["on_time"] == 1 and t["late"] == 1 and t["unmarked"] == total - 2
    assert t["results_due"] == 1 and t["results_pending"] == 1                     # no marks yet: with the teacher
    res = next(x for x in d["results"] if x["code"].startswith("ASM1"))
    assert res["stage"] == "Marks not fully entered" and res["waiting_on"] == "teacher"
    cls = next(x for x in d["classes"] if x["code"].startswith("ASM1"))
    assert cls["average"] == 50.0 and cls["below"] == 1 and cls["students"] == 2
    assert [x["percentage"] for x in d["at_risk"] if x["course"].startswith("ASM1")] == [0.0]
    assert d["trend"] and all(w["average"] == 50.0 for w in d["trend"])
    assert any(p["average"] == 50.0 for p in d["programs"])
    assert d["kpis"]["unmarked"] >= total - 2 and d["kpis"]["late"] >= 1
    assert t["unmarked_classes"][0].endswith("19 Jan")

    pdf = await app_client.get(f"{API}/pdf", params={"terms": "Fall 2026"})
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF" and len(pdf.content) > 3000
    assert (await app_client.get("/dashboard/admin/academic-summary")).status_code == 200
    assert (await app_client.get(API, params={"terms": ""})).status_code == 422


async def test_no_terms_or_empty_terms_are_handled(app_client, admin_user, db_session):
    empty = await AcademicSummary(db_session).build(["No Such Term"])
    assert empty["teachers"] == [] and empty["kpis"]["classes_held"] == 0
    from app.reports.academic_summary import render_pdf

    assert render_pdf(empty)[:4] == b"%PDF"
