"""Admissions: someone limited to some programs admits and enrols only into theirs; a student very like one already on
record (blank CNIC) or a full program needs a reason; only an administrator admits over a program's seat limit."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.audit.models import AuditLog
from tests.integration.test_access_control import A, _person
from tests.integration.test_access_scopes import _student, _two_programs
from tests.integration.test_fees import _login, _login_admin
from tests.integration.test_smart_timetable import _q as _q  # noqa: F401  (rate limits off)

pytestmark = pytest.mark.asyncio
ST = "/api/v1/students"
AC = "/api/v1/academics"


def _full(n, **kw):
    """A complete admission form (the default field rules ask for all of these)."""
    return {"first_name": f"Ad{n}", "last_name": "Mit", "date_of_birth": f"2004-02-{n:02d}", "gender": "Female",
            "cnic": f"35202-86000{n:02d}-2", "contact_no": "03001234567", "marital_status": "Single", "religion": "Islam",
            "nationality": "Pakistani", "guardian_name": f"Guardian {n}", "guardian_cnic": f"35202-87000{n:02d}-1",
            "relation_with_guardian": "Father", "emergency_contact_no": "03001234568", "present_address": "X",
            "province": "Punjab", "district": "Lahore", "city": "Lahore", "current_semester": 1, **kw}


async def test_a_limited_admission_officer_admits_and_enrols_only_into_their_programs(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    sb = await _student(app_client, 21, progs["SCB"])
    t = await _person(app_client, db_session, "ADM", "STAFF", "35202-8400071-1")
    r = await app_client.put(f"{A}/people/{t['user_id']}/rights", json={"overrides": [
        {"code": c, "effect": "GRANT"} for c in ("student.create", "student.lookup", "enrollment.manage")]})
    assert r.status_code == 200, r.text
    assert (await app_client.put(f"{A}/people/{t['user_id']}/scope", json={"programs": [progs["SCA"]], "departments": []})).status_code == 200

    await _login(app_client, t["username"], t["pw"])
    r = await app_client.post(ST, json=_full(1, program_id=progs["SCB"]))
    assert r.status_code == 403, r.text
    assert (await app_client.post(ST, json=_full(2))).status_code == 403
    r = await app_client.post(ST, json=_full(3, program_id=progs["SCA"]))
    assert r.status_code == 201, r.text
    off = uuid.uuid4()
    assert (await app_client.post(f"{AC}/offerings/{off}/enroll-student", json={"student_id": sb})).status_code == 403
    assert (await app_client.post(f"{AC}/offerings/{off}/enroll-batch", json={"program_id": progs["SCB"]})).status_code == 403
    assert (await app_client.post(f"{AC}/offerings/{off}/enroll-batch", json={"student_ids": [sb]})).status_code == 403


async def test_a_likely_duplicate_or_a_full_program_needs_a_reason(app_client, admin_user, db_session):
    progs = await _two_programs(app_client)
    await _login_admin(app_client)
    base = _full(4, first_name="Ayesha", last_name="Noor", program_id=progs["SCA"])
    first = await app_client.post(ST, json=base)
    assert first.status_code == 201
    from app.students.models import Student

    old = await db_session.get(Student, uuid.UUID(first.json()["id"]))
    old.cnic = None                                         # an older record kept without a CNIC
    await db_session.commit()
    assert (await app_client.post(ST, json=_full(7, first_name="Ayesha", last_name="Noor"))).status_code == 201   # another Ayesha Noor, own CNIC and birthday
    base = {**base, "cnic": "35202-8600099-2"}             # the same girl again: same name, same date of birth
    r = await app_client.post(ST, json=base)
    assert r.status_code in (400, 409, 422), r.text
    assert "already in the system" in r.text and "Give a reason" in r.text
    r = await app_client.post(ST, json={**base, "override_reason": "Twin sister, same name"})
    assert r.status_code == 201, r.text
    log = (await db_session.execute(select(AuditLog).where(AuditLog.action == "student.created_manually")
                                    .order_by(AuditLog.created_at.desc()))).scalars().first()
    assert log.log_metadata["reason"] == "Twin sister, same name"

    # seats: 2 taken in semester 1 of SCA, limit 2
    assert (await app_client.patch(f"/api/v1/programs/{progs['SCA']}", json={"intake_limit": 2})).status_code == 200
    assert (await app_client.get(f"/api/v1/programs/{progs['SCA']}")).json()["intake_limit"] == 2
    r = await app_client.post(ST, json=_full(5, program_id=progs["SCA"]))
    assert "is full" in r.text and r.status_code != 201
    r = await app_client.post(ST, json=_full(5, program_id=progs["SCA"], override_reason="Board approved an extra seat"))
    assert r.status_code == 201, r.text

    t = await _person(app_client, db_session, "ADN", "STAFF", "35202-8400072-2")
    await app_client.put(f"{A}/people/{t['user_id']}/rights", json={"overrides": [{"code": "student.create", "effect": "GRANT"}]})
    await _login(app_client, t["username"], t["pw"])
    r = await app_client.post(ST, json=_full(6, program_id=progs["SCA"], override_reason="Please let me add her"))
    assert r.status_code != 201 and "Only an administrator" in r.text
    await _login_admin(app_client)
    assert (await app_client.patch(f"/api/v1/programs/{progs['SCA']}", json={"intake_limit": 0})).json()["intake_limit"] is None
