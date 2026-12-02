"""Choosing a teacher who is busy at a section's times (1.87): the message names the class in the way with readable
times, and lists teachers who are free at all the section's times (one press to choose)."""
from __future__ import annotations

import pytest

from tests.integration.test_timetable_conflicts import _create_offering, _create_slot, _create_teacher, _login_admin

pytestmark = pytest.mark.asyncio


async def test_a_busy_teacher_gets_a_clear_reason_and_free_teachers(app_client, admin_user, db_session):
    busy = await _create_teacher(app_client, db_session, code="TCH-B", cnic="70001-0000071-1")
    free = await _create_teacher(app_client, db_session, code="TCH-F", cnic="70001-0000072-2")
    await _login_admin(app_client)
    _c, a = await _create_offering(app_client, code="TCHA", teacher_id=busy)
    _c, b = await _create_offering(app_client, code="TCHB")
    assert (await _create_slot(app_client, a, room="R1")).status_code == 201
    assert (await _create_slot(app_client, b, room="R2")).status_code == 201
    from tests.integration.test_timetable_conflicts import _get_or_create_period

    await _get_or_create_period(app_client, "10:00:00", "11:00:00")                 # a period the class can move to
    r = await app_client.patch(f"/api/v1/academics/offerings/{b}", json={"assigned_teacher_id": busy})
    assert r.status_code == 422
    err = r.json()["error"]
    assert "TCHA-C" in err["message"] and "9:00 AM" in err["message"] and "11:00:00" not in err["message"]
    assert [t["id"] for t in err["details"]["free_teachers"]] == [free]
    assert "Free at this section's times" in err["message"]
    # or keep that teacher: free times for THIS section's class when the teacher is free too
    keep = err["details"]["keep_teacher"]
    assert len(keep) == 1 and keep[0]["suggestions"], keep
    assert "To keep" in err["message"]
    s = keep[0]["suggestions"][0]
    mv = await app_client.post(f"/api/v1/academics/timetable-slots/{keep[0]['slot_id']}/change",
                               json={"from_date": keep[0]["from_date"], "day_of_week": s["day_of_week"], "period_id": s["period_id"], "room": s["room"]})
    assert mv.status_code == 200, mv.text
    kept = await app_client.patch(f"/api/v1/academics/offerings/{b}", json={"assigned_teacher_id": busy})
    assert kept.status_code == 200, kept.text                                       # the class moved: the teacher is free now
    await app_client.patch(f"/api/v1/academics/offerings/{b}", json={"assigned_teacher_id": None})
    assert (await app_client.patch(f"/api/v1/academics/offerings/{b}", json={"assigned_teacher_id": free})).status_code == 200
