"""Someone limited to some programs (Access control) acts only on those programs' students: editing, status, password
reset, the admission slip (it can show a temporary password), photos, certificates, Reg No and the bulk semester advance
were not limited before (only viewing was)."""
from __future__ import annotations

import pytest

from tests.integration.test_access_control import A, _person
from tests.integration.test_access_scopes import _student, _two_programs
from tests.integration.test_fees import _login, _login_admin
from tests.integration.test_smart_timetable import _q as _q  # noqa: F401  (rate limits off)

pytestmark = pytest.mark.asyncio
ST = "/api/v1/students"


async def test_actions_on_a_student_stay_inside_the_limit(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sa, sb = await _student(app_client, 11, progs["SCA"]), await _student(app_client, 12, progs["SCB"])
    t = await _person(app_client, db_session, "SCU", "EXAM_CONTROLLER", "35202-8400088-8")
    r = await app_client.put(f"{A}/people/{t['user_id']}/rights", json={"overrides": [{"code": "student.update", "effect": "GRANT"},
                                                                                     {"code": "student.lookup", "effect": "GRANT"},
                                                                                     {"code": "records.documents", "effect": "GRANT"}]})
    assert r.status_code == 200, r.text
    assert (await app_client.put(f"{A}/people/{t['user_id']}/scope", json={"programs": [progs["SCA"]], "departments": []})).status_code == 200

    await _login(app_client, t["username"], t["pw"])
    outside = [
        ("GET", f"{ST}/{sb}/admission-slip", None),
        ("PATCH", f"{ST}/{sb}", {"city": "Multan"}),
        ("POST", f"{ST}/{sb}/reset-password", None),
        ("POST", f"{ST}/{sb}/status", {"new_status": "SUSPENDED", "reason": "Test of the limit"}),
        ("DELETE", f"{ST}/{sb}/photo", None),
        ("POST", "/api/v1/students/advance-semester", {"program_id": progs["SCB"]}),
        ("POST", "/api/v1/students/advance-semester", {}),
        ("GET", f"/api/v1/records/students/{sb}/documents", None),
        ("GET", f"/api/v1/records/students/{sb}/clearance", None),
    ]
    for method, url, body in outside:
        r = await app_client.request(method, url, json=body) if body is not None else await app_client.request(method, url)
        assert r.status_code == 403, (method, url, r.status_code, r.text)
    # their own program's student: allowed
    assert (await app_client.get(f"{ST}/{sa}/admission-slip")).status_code == 200
    assert (await app_client.patch(f"{ST}/{sa}", json={"city": "Multan"})).status_code == 200
    assert (await app_client.post(f"{ST}/{sa}/reset-password")).status_code == 204
    assert (await app_client.get(f"/api/v1/records/students/{sa}/documents")).status_code == 200
