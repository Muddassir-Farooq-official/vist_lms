"""Timetable loopholes closed (1.84): a teacher's "cannot teach" times, the warnings a person may override with a reason,
section dates that move the classes with them, a section letter that would clash, and a cover given to someone busy."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.academics.models import ClassSession
from tests.integration.test_timetable_conflicts import (
    SLOT_DAY_OF_WEEK, TERM_END, TERM_START, _create_offering, _create_program, _create_slot, _create_teacher,
    _get_or_create_period, _login_admin,
)

pytestmark = pytest.mark.asyncio
O = "/api/v1/academics/offerings"


async def _classes(db, offering_id) -> int:
    return (await db.execute(select(func.count()).select_from(ClassSession).where(
        ClassSession.course_offering_id == uuid.UUID(offering_id), ClassSession.status == "SCHEDULED"))).scalar_one()


async def test_a_teachers_cannot_teach_time_is_a_clash(app_client, admin_user, db_session):
    from app.timetabling.models import TeacherAvailability

    teacher = await _create_teacher(app_client, db_session, code="GAP-T", cnic="70001-0000081-1")
    await _login_admin(app_client)
    _c, a = await _create_offering(app_client, code="GAPA", teacher_id=teacher)
    pid = await _get_or_create_period(app_client, "09:00:00", "10:00:00")
    await _get_or_create_period(app_client, "10:00:00", "11:00:00")
    db_session.add(TeacherAvailability(employee_id=uuid.UUID(teacher), blocked=[f"{SLOT_DAY_OF_WEEK}|{pid}"]))
    await db_session.commit()
    r = await _create_slot(app_client, a)
    assert r.status_code == 422
    err = r.json()["error"]
    assert [c["kind"] for c in err["details"]["clashes"]] == ["unavailable"] and "cannot teach" in err["message"]
    assert err["details"]["suggestions"][0]["start"] == "10:00 AM"                        # the free period, not the blocked one


async def test_twice_a_day_needs_a_reason(app_client, admin_user, db_session):
    await _login_admin(app_client)
    _c, a = await _create_offering(app_client, code="GAPB")
    assert (await _create_slot(app_client, a)).status_code == 201
    second = await _create_slot(app_client, a, start="11:00:00", end="12:00:00")
    assert second.status_code == 422 and second.json()["error"]["details"]["needs_reason"] is True
    assert second.json()["error"]["details"]["warnings"][0]["kind"] == "sameday"
    pid = await _get_or_create_period(app_client, "11:00:00", "12:00:00")
    ok = await app_client.post(f"{O}/{a}/timetable-slots", json={"day_of_week": SLOT_DAY_OF_WEEK, "period_id": pid, "room": "Room 1",
                                                                 "override_reason": "Make-up week before exams"})
    assert ok.status_code == 201, ok.text
    report = (await app_client.get("/api/v1/academics/timetable/clashes")).json()
    assert report["count"] == 0 and [w["kind"] for w in report["warnings"]] == ["sameday"]


async def test_new_dates_move_the_classes_with_them(app_client, admin_user, db_session):
    await _login_admin(app_client)
    _c, a = await _create_offering(app_client, code="GAPC")
    assert (await _create_slot(app_client, a)).status_code == 201
    assert await _classes(db_session, a) == 10
    longer = {"term_start_date": str(TERM_START), "term_end_date": str(TERM_END + timedelta(weeks=2))}
    pv = (await app_client.post(f"{O}/{a}/dates-preview", json=longer)).json()
    assert pv == {"added": 2, "removed": 0, "kept_cancelled": 0}
    assert await _classes(db_session, a) == 10                                            # the preview changed nothing
    assert (await app_client.patch(f"{O}/{a}", json=longer)).status_code == 200
    assert await _classes(db_session, a) == 12
    shorter = {"term_start_date": str(TERM_START), "term_end_date": str(TERM_END - timedelta(weeks=3))}
    assert (await app_client.post(f"{O}/{a}/dates-preview", json=shorter)).json()["removed"] == 5
    assert (await app_client.patch(f"{O}/{a}", json=shorter)).status_code == 200
    assert await _classes(db_session, a) == 7


async def test_a_new_section_letter_must_not_clash(app_client, admin_user, db_session):
    await _login_admin(app_client)
    program = await _create_program(app_client, code="GAPP")
    _c, a = await _create_offering(app_client, code="GAPD", program_id=program)
    _c2, b = await _create_offering(app_client, code="GAPE", program_id=program)
    assert (await app_client.patch(f"{O}/{b}", json={"section_label": "B"})).status_code == 200
    assert (await _create_slot(app_client, a, room="R1")).status_code == 201
    assert (await _create_slot(app_client, b, room="R2")).status_code == 201             # different sections: fine
    back = await app_client.patch(f"{O}/{b}", json={"section_label": "A"})
    assert back.status_code == 422 and "clash" in back.json()["error"]["message"]


async def test_a_cover_given_to_someone_busy_needs_a_note(app_client, admin_user, db_session):
    t1 = await _create_teacher(app_client, db_session, code="GAP-T1", cnic="70001-0000082-2")
    t2 = await _create_teacher(app_client, db_session, code="GAP-T2", cnic="70001-0000083-3")
    await _login_admin(app_client)
    _c, a = await _create_offering(app_client, code="GAPF", teacher_id=t1)
    _c, b = await _create_offering(app_client, code="GAPG", teacher_id=t2)
    assert (await _create_slot(app_client, a, room="R1")).status_code == 201
    assert (await _create_slot(app_client, b, room="R2")).status_code == 201
    cs = (await db_session.execute(select(ClassSession).where(ClassSession.course_offering_id == uuid.UUID(a),
                                                              ClassSession.session_date == TERM_START))).scalar_one()
    r = await app_client.post(f"/api/v1/teaching/classes/{cs.id}/cover", json={"substitute_id": t2})
    assert r.status_code == 422 and r.json()["error"]["details"]["needs_note"] is True and "teaching" in r.json()["error"]["message"]
    ok = await app_client.post(f"/api/v1/teaching/classes/{cs.id}/cover", json={"substitute_id": t2, "note": "Combined in the hall this once"})
    assert ok.status_code == 201, ok.text
