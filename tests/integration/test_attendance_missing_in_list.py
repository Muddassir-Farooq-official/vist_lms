"""The class list on the attendance pages says which classes already have attendance, so the dropdown can highlight the
ones still missing (static/js/attendance-common.js fillSessionSelect)."""
from __future__ import annotations

import pytest

from tests.integration.test_attendance_and_grading import _create_n_sessions, _login_admin, _setup_offering_with_enrolled_students

pytestmark = pytest.mark.asyncio


async def test_class_sessions_say_which_have_attendance(app_client, admin_user):
    await _login_admin(app_client)
    offering_id, students = await _setup_offering_with_enrolled_students(app_client, code="AMS1", n_students=1, cnic_base=8800)
    first, second = await _create_n_sessions(app_client, offering_id, 2)
    r = await app_client.post(f"/api/v1/attendance/sessions/{first}/mark",
                              json={"present_student_ids": [students[0][0]], "late_note": "backfilled test data"})
    assert r.status_code == 200, r.text
    rows = {s["id"]: s for s in (await app_client.get(f"/api/v1/academics/offerings/{offering_id}/class-sessions")).json()}
    assert rows[first]["attendance_marked"] is True and rows[second]["attendance_marked"] is False


async def test_both_marking_pages_use_the_highlighting_dropdown():
    from pathlib import Path

    common = Path("static/js/attendance-common.js").read_text()
    assert "Not marked" in common and "att-opt-missing" in common
    for page in ("static/js/admin-attendance.js", "static/js/faculty-attendance.js"):
        js = Path(page).read_text()
        assert "AU.fillSessionSelect(sessionSelect" in js and "AU.markSessionSaved(" in js
    assert ".att-opt-missing" in Path("static/css/dashboard.css").read_text()
