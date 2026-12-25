"""A combined class is one class for assignments: one post reaches every section's students (each section often in
its own batch term), the same assignment can't be set twice, and a copy set twice earlier shows students one card."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.assignments.models import Assignment
from tests.integration.test_assignments import API, GOOD, PW, _in, _quiet  # noqa: F401 - the fixture
from tests.integration.test_attendance_and_grading import _login, _login_admin
from tests.integration.test_combined_classes import A, _two_programs_one_course

pytestmark = pytest.mark.asyncio


async def _username(client, kind, id_):
    await _login_admin(client)
    body = (await client.get(f"/api/v1/{kind}/{id_}")).json()
    return body["username"] if kind == "employees" else body["roll_number"]


async def _teacher_in(client, username):
    await _login(client, username, "FirstPass#12345")
    await client.post("/api/v1/auth/change-password", json={"current_password": "FirstPass#12345", "new_password": "TeacherNew12345!"})
    await _login(client, username, "TeacherNew12345!")


async def test_one_assignment_reaches_every_section_of_a_combined_class(app_client, admin_user, db_session):
    (oa, ob), (s1, _s2, s3), (t1, _t2) = await _two_programs_one_course(app_client, db_session)
    assert (await app_client.post(f"{A}/offerings/{oa}/combine", json={"offering_ids": [ob], "teacher_id": str(t1.id)})).status_code == 200
    teacher = await _username(app_client, "employees", t1.id)
    u1, u3 = await _username(app_client, "students", s1), await _username(app_client, "students", s3)

    await _teacher_in(app_client, teacher)
    overview = (await app_client.get(f"{A}/offerings/me/overview")).json()
    assert {o["combined_group_id"] for o in overview if o["offering_id"] in (oa, ob)} != {None}
    r = await app_client.post(API, json={"course_offering_id": oa, "title": "Research gap", "instructions": "Find a research gap online.", "deadline": _in(48)})
    assert r.status_code == 201 and r.json()["enrolled"] == 3, r.text                   # both sections' students
    aid = r.json()["id"]
    # setting it again on the other section (or the same one) is refused: one card per student
    again = await app_client.post(API, json={"course_offering_id": ob, "title": " research GAP ", "instructions": "Again.", "deadline": _in(72)})
    assert again.status_code == 422 and "combined class" in again.text and again.json()["error"]["details"]["assignment_id"] == aid
    assert [x["id"] for x in (await app_client.get(f"{API}/teaching", params={"offering_id": ob})).json()] == [aid]

    # the Dental student, in the other section (other term), sees it once and hands it in; the teacher sees the work
    await _login(app_client, u3, PW)
    mine = (await app_client.get(f"{API}/mine")).json()
    assert [x["id"] for x in mine] == [aid]
    assert (await app_client.post(f"{API}/{aid}/submit", json={"drive_url": GOOD})).status_code in (200, 201)
    await _login(app_client, teacher, "TeacherNew12345!")
    roster = (await app_client.get(f"{API}/{aid}/submissions")).json()
    assert len(roster) == 3 and sum(1 for x in roster if x["state"] == "SUBMITTED") == 1
    assert (await app_client.get(f"{API}/teaching")).json()[0]["submitted"] == 1

    # an older double post (once on each section, before this change) shows one card -- the copy holding their work
    first = await db_session.get(Assignment, uuid.UUID(aid))
    db_session.add(Assignment(course_offering_id=uuid.UUID(ob), title=first.title, instructions=first.instructions, deadline=first.deadline,
                              created_by=first.created_by))
    await db_session.commit()
    assert len((await db_session.execute(select(Assignment).where(Assignment.title == "Research gap"))).scalars().all()) == 2
    for user in (u1, u3):
        await _login(app_client, user, PW)
        assert [x["id"] for x in (await app_client.get(f"{API}/mine")).json()] == [aid]

    # the same assignment posted twice on the same section shows one card too
    db_session.add(Assignment(course_offering_id=uuid.UUID(oa), title=first.title, instructions=first.instructions, deadline=first.deadline,
                              created_by=first.created_by))
    await db_session.commit()
    await _login(app_client, u1, PW)
    assert len((await app_client.get(f"{API}/mine")).json()) == 1
