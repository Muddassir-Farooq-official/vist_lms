"""Module audit, batch 4 (1.88): a paper cannot be put on a calendar holiday, and a student sitting papers of two
datesheets at the same time is a clash."""
from __future__ import annotations

from datetime import timedelta

import pytest

from tests.integration.test_attendance_and_grading import TERM_START, _setup_offering_with_enrolled_students

pytestmark = pytest.mark.asyncio
S = "/api/v1/exams/schedules"


async def test_no_paper_on_a_holiday_and_clashes_across_datesheets(app_client, admin_user, db_session):
    offering, _studs = await _setup_offering_with_enrolled_students(app_client, code="AXE", n_students=1, cnic_base=4700)
    day = (TERM_START + timedelta(days=30)).isoformat()
    hol = await app_client.post("/api/v1/calendar", json={"title": "Kashmir Day", "kind": "HOLIDAY", "start_date": day})
    assert hol.status_code == 201, hol.text
    mid = (await app_client.post(S, json={"term_label": "Fall 2026", "name": "Midterm"})).json()["id"]
    paper = {"course_offering_id": offering, "exam_date": day, "start_time": "09:00", "end_time": "11:00", "room": "Hall"}
    r = await app_client.post(f"{S}/{mid}/papers", json=paper)
    assert r.status_code == 422 and "Kashmir Day" in r.text
    other_day = (TERM_START + timedelta(days=31)).isoformat()
    assert (await app_client.post(f"{S}/{mid}/papers", json={**paper, "exam_date": other_day})).status_code == 201

    sup = (await app_client.post(S, json={"term_label": "Fall 2026", "name": "Retake"})).json()["id"]
    assert (await app_client.post(f"{S}/{sup}/papers", json={**paper, "exam_date": other_day, "room": "Room 2"})).status_code == 201
    found = (await app_client.get(f"{S}/{sup}")).json()["clashes"]
    assert any(c["kind"] == "STUDENT" and "Midterm" in c["detail"] for c in found), found
