"""Timetable clashes explained (1.83): every clash is named, free periods are suggested, the whole timetable can be
checked, and the smart timetable says why a class could not be placed."""
from __future__ import annotations

import pytest

from app.timetabling.solver import Room, Slot, Solver, Teacher, Unit
from tests.integration.test_timetable_conflicts import (
    SLOT_DAY_OF_WEEK, _create_offering, _create_slot, _create_teacher, _get_or_create_period, _login_admin,
)

pytestmark = pytest.mark.asyncio


async def test_every_clash_is_named_and_free_periods_are_suggested(app_client, admin_user, db_session):
    teacher = await _create_teacher(app_client, db_session, code="CLH-T", cnic="70001-0000091-1")
    await _login_admin(app_client)
    _c, a = await _create_offering(app_client, code="CLHA", teacher_id=teacher)
    _c, b = await _create_offering(app_client, code="CLHB", teacher_id=teacher)
    await _get_or_create_period(app_client, "10:00:00", "11:00:00")                    # a second period, free
    assert (await _create_slot(app_client, a, room="Room 9")).status_code == 201

    r = await _create_slot(app_client, b, room="Room 9")                               # same room AND same teacher
    assert r.status_code == 422
    err = r.json()["error"]
    kinds = sorted(c["kind"] for c in err["details"]["clashes"])
    assert kinds == ["room", "teacher"], err
    assert err["message"].startswith("2 clashes here")
    free = err["details"]["suggestions"]
    assert free and free[0]["day_of_week"] == SLOT_DAY_OF_WEEK and free[0]["start"] == "10:00 AM"      # same day first
    assert "Free instead" in err["message"]
    use = await app_client.post(f"/api/v1/academics/offerings/{b}/timetable-slots",
                                json={"day_of_week": free[0]["day_of_week"], "period_id": free[0]["period_id"], "room": free[0]["room"]})
    assert use.status_code == 201, use.text                                            # the suggestion really is free

    report = (await app_client.get("/api/v1/academics/timetable/clashes")).json()
    assert report["count"] == 0 and report["checked"] == 2


async def test_check_clashes_finds_old_clashes_with_free_times(app_client, admin_user, db_session):
    from app.academics.models import DayOfWeek, TimetableSlot

    await _login_admin(app_client)
    _c, a = await _create_offering(app_client, code="CLHC")
    _c, b = await _create_offering(app_client, code="CLHD")
    assert (await _create_slot(app_client, a, room="Hall")).status_code == 201
    await _get_or_create_period(app_client, "11:00:00", "12:00:00")
    # a clash made before the checks existed (e.g. imported): put straight into the table
    import uuid
    from datetime import time

    first = (await app_client.get(f"/api/v1/academics/offerings/{a}/timetable-slots")).json()
    first = first[0] if isinstance(first, list) else first["items"][0]
    db_session.add(TimetableSlot(course_offering_id=uuid.UUID(b), period_id=uuid.UUID(first["period_id"]), day_of_week=DayOfWeek(SLOT_DAY_OF_WEEK),
                                 start_time=time(9), end_time=time(10), room="Hall", created_by=admin_user.id))
    await db_session.commit()
    report = (await app_client.get("/api/v1/academics/timetable/clashes")).json()
    assert report["count"] == 1 and report["clashes"][0]["kind"] == "room"
    assert report["clashes"][0]["suggestions"] and report["clashes"][0]["suggestions"][0]["start"] == "11:00 AM"


def test_the_smart_timetable_says_why_a_class_did_not_fit():
    days = ["MONDAY"]
    periods = {"MONDAY": [Slot(pid=1, start=540, end=600), Slot(pid=2, start=600, end=660)]}
    t = "T1"
    # three classes that each clash with the other two (teacher, students, shared students) and only two periods
    units = [Unit(key="A", label="PHY101 A", need=1, teacher=t, groups=frozenset({"g1"})),
             Unit(key="B", label="CHE101 A", need=1, teacher=t, groups=frozenset({"g2"}), avoid=frozenset({"C"})),
             Unit(key="C", label="BIO101 A", need=1, teacher="T2", groups=frozenset({"g1"}), avoid=frozenset({"B"}))]
    res = Solver(days=days, periods=periods, units=units, teachers={t: Teacher(name="Ms. Sana"), "T2": Teacher(name="Mr. Ali")},
                 rooms=[Room(name="R1", key="r1"), Room(name="R2", key="r2")]).solve(seconds=1)
    assert len(res.unplaced) == 1
    why = res.unplaced[0]["reason"]
    assert "Of the week's 2 periods" in why and "Try:" in why, why
