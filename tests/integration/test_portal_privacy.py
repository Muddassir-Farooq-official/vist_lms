"""Privacy probe for the student and parent portals: signed in as one student (and as that student's parent), every
GET endpoint of the API is called, with another student's id put into every path parameter, and no answer may show the
other student's id, name, CNIC, phone number or roll number."""
from __future__ import annotations

import inspect
import re
import uuid

import pytest
from fastapi.routing import APIRoute

from tests.integration.test_fees import _create_and_activate_student, _login, _login_admin, _student_payload

pytestmark = pytest.mark.asyncio

SKIP = re.compile(r"^/api/v1/(auth|health)|/stream|/events$")


def _routes(app):
    def walk(routes, prefix=""):
        for r in routes:
            if type(r).__name__ == "_IncludedRouter":
                yield from walk(r.original_router.routes, prefix + (getattr(r.include_context, "prefix", "") or ""))
            elif isinstance(r, APIRoute):
                yield prefix + r.path, r
    for path, r in walk(app.routes):
        if "GET" in r.methods and path.startswith("/api/v1/") and not SKIP.search(path):
            yield path


async def _probe(client, app, other: dict, fill: str) -> list[str]:
    """Every GET with `fill` in each path parameter; the other student's markers must not appear (an id we put in the
    path and that is only echoed back is not a leak)."""
    marks = [m for m in (other["id"], other["cnic"], other["cnic"].replace("-", ""), other.get("last_name"), other.get("contact"),
                         other.get("roll"), other.get("enrollment")) if m and m != fill]
    leaks = []
    for path in sorted(set(_routes(app))):
        url = re.sub(r"\{[^}]+\}", fill, path)
        try:
            r = await client.get(url)
        except Exception as exc:  # noqa: BLE001 - a crash is a bug too, but not a leak
            leaks.append(f"CRASH {url}: {type(exc).__name__}")
            continue
        if r.status_code >= 500:
            leaks.append(f"SERVER ERROR {r.status_code} {url}")            # a crash is a bug, even when nothing leaks
            continue
        if r.status_code >= 400:
            continue
        body = r.text
        # whole values only: a roll number like 26002 can also turn up inside an unrelated number (a percentage like 0.426002)
        hit = [m for m in marks if m and re.search(r"(?<![\w.-])" + re.escape(m) + r"(?![\w-])(?!\.\d)", body)]
        if hit:
            leaks.append(f"{url} -> {hit}")
    return leaks


async def test_a_student_and_their_parent_never_see_a_classmate(app_client, admin_user, db_session):
    """Two students in the same class, with attendance marked and fees assigned: student A (and A's parent) probe every
    GET with B's id, B's enrollment id and the shared class's id."""
    from app.main import app
    from tests.integration.test_attendance_and_grading import _create_n_sessions, _setup_offering_with_enrolled_students
    from tests.integration.test_fees import _create_active_fee_structure

    offering_id, studs = await _setup_offering_with_enrolled_students(app_client, code="PRIV1", n_students=2, cnic_base=7620)
    (a, ua, _ea), (b, _ub, eb) = studs
    sess = await _create_n_sessions(app_client, offering_id, 2)
    for sid in sess:
        assert (await app_client.post(f"/api/v1/attendance/sessions/{sid}/mark", json={"present_student_ids": [a], "late_note": "Marked by the office"})).status_code == 200
    await _create_active_fee_structure(app_client, total_amount=9000, installment_count=1)
    await _login_admin(app_client)
    bd = (await app_client.get(f"/api/v1/students/{b}")).json()
    info = {"id": b, "cnic": bd["cnic"], "roll": bd.get("roll_number"), "enrollment": eb}
    from sqlalchemy import select

    from app.fees.models import FeeAssignment
    fa = (await db_session.execute(select(FeeAssignment.id).where(FeeAssignment.payer_id == uuid.UUID(b)))).scalars().first()
    fills = [b, eb, offering_id] + ([str(fa)] if fa else [])

    await _login(app_client, ua, "StudentPass123!")
    leaks = []
    for fill in fills:
        leaks += await _probe(app_client, app, info, fill)
    await _login_admin(app_client)
    made = (await app_client.post(f"/api/v1/parents/students/{a}")).json()
    await _login(app_client, made["username"], made["temporary_password"])
    assert (await app_client.post("/api/v1/auth/change-password", json={"current_password": made["temporary_password"], "new_password": "Parent#Pass-2026"})).status_code == 204
    await _login(app_client, made["username"], "Parent#Pass-2026")
    for fill in fills:
        leaks += ["PARENT " + x for x in await _probe(app_client, app, info, fill)]
    assert fa is not None, "the classmate should have a fee assignment to probe"
    assert not leaks, "\n".join(leaks)


async def test_a_student_and_their_parent_never_see_another_student(app_client, admin_user, db_session):
    from app.main import app

    a, _ua = await _create_and_activate_student(app_client, cnic="76101-0000001-1")
    await _login_admin(app_client)
    other = await app_client.post("/api/v1/students", json=_student_payload(cnic="76101-0000009-9", first_name="Zarnigar", last_name="Qadeerkhanzai",
                                                                            contact_no="03117776655", guardian_cnic="76109-9999999-9"))
    assert other.status_code == 201, other.text
    ob = other.json()
    info = {"id": ob["id"], "cnic": "76101-0000009-9", "last_name": "Qadeerkhanzai", "contact": "03117776655", "roll": ob.get("roll_number")}

    await _login(app_client, _ua, "StudentPass123!")
    leaks = await _probe(app_client, app, info, info["id"])

    await _login_admin(app_client)
    made = (await app_client.post(f"/api/v1/parents/students/{a}")).json()
    await _login(app_client, made["username"], made["temporary_password"])
    assert (await app_client.post("/api/v1/auth/change-password", json={"current_password": made["temporary_password"], "new_password": "Parent#Pass-2026"})).status_code == 204
    await _login(app_client, made["username"], "Parent#Pass-2026")
    leaks += ["PARENT " + x for x in await _probe(app_client, app, info, info["id"])]
    assert not leaks, "\n".join(leaks)
