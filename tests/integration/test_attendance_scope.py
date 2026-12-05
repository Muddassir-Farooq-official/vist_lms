"""An attendance office limited to some programs (Access control) records student leave, runs attendance fines and
decides shortfalls only for its own programs' students (audit: these were not limited before)."""
from __future__ import annotations

import uuid

import pytest

from app.core.clock import institute_today
from tests.integration.test_access_control import A, _person
from tests.integration.test_access_scopes import _student, _two_programs
from tests.integration.test_fees import _login
from tests.integration.test_smart_timetable import _q as _q  # noqa: F401  (rate limits off)

pytestmark = pytest.mark.asyncio
AT = "/api/v1/attendance"


async def test_the_attendance_office_stays_inside_its_programs(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sa, sb = await _student(app_client, 21, progs["SCA"]), await _student(app_client, 22, progs["SCB"])
    t = await _person(app_client, db_session, "ATS", "EXAM_CONTROLLER", "35202-8400089-9")
    r = await app_client.put(f"{A}/people/{t['user_id']}/rights", json={"overrides": [{"code": "attendance.lock", "effect": "GRANT"}]})
    assert r.status_code == 200, r.text
    assert (await app_client.put(f"{A}/people/{t['user_id']}/scope", json={"programs": [progs["SCA"]], "departments": []})).status_code == 200

    await _login(app_client, t["username"], t["pw"])
    day = str(institute_today())
    leave = {"from_date": day, "to_date": day, "reason": "Medical leave"}
    assert (await app_client.post(f"{AT}/students/{sb}/leave", json=leave)).status_code == 403
    assert (await app_client.post(f"{AT}/students/{sa}/leave", json=leave)).status_code in (200, 201)
    assert (await app_client.post(f"{AT}/fines/run", json={"term_label": "Fall 2026"})).status_code == 403          # every program at once
    assert (await app_client.get(f"{AT}/shortfalls")).status_code == 200
    assert (await app_client.post(f"{AT}/shortfalls/{uuid.uuid4()}/decide", json={"decision": "EXCUSE", "note": "Not found here"})).status_code == 404
