"""A person whose work is a custom role (e.g. "Admission officer") lands on the administration pages they were given --
when they sign in, and when an administrator uses View as -- instead of an empty staff portal or "no portal for your
role" (1.87)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.auth.models import Role, UserRole
from tests.integration.test_access_control import A, _person
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio
RIGHTS = ["parent.access.manage", "student.create", "student.import", "student.lookup", "student.update"]


async def _admission_officer(app_client, db_session, code, cnic, *, only_custom: bool):
    p = await _person(app_client, db_session, code, "STAFF", cnic)
    r = await app_client.post(f"{A}/roles", json={"name": f"Admission officer {code}", "description": "Admissions", "rights": RIGHTS})
    assert r.status_code == 201, r.text
    assert (await app_client.put(f"{A}/employees/{p['emp']}/roles", json={"extra_roles": [r.json()["code"]]})).json()["done"] is True
    if only_custom:                                   # a job title whose role is the custom one: no built-in portal at all
        staff = (await db_session.execute(select(Role).where(Role.code == "STAFF"))).scalar_one()
        await db_session.execute(delete(UserRole).where(UserRole.user_id == uuid.UUID(p["user_id"]), UserRole.role_id == staff.id))
        await db_session.commit()
    return p


async def test_signing_in_lands_on_the_pages_they_were_given(app_client, admin_user, db_session):
    for n, only in enumerate((False, True)):
        await _login_admin(app_client)
        p = await _admission_officer(app_client, db_session, f"ADM{n}", f"35202-8720{n:03d}-1", only_custom=only)
        r = await app_client.post("/api/v1/auth/login", json={"username": p["username"], "password": p["pw"]})
        assert r.status_code == 200, r.text
        assert r.json()["redirect_to"] == "/dashboard/admin/students", (only, r.json()["redirect_to"])
        assert (await app_client.get("/api/v1/students")).status_code == 200
        home = await app_client.get("/", follow_redirects=False)
        assert home.status_code == 302 and home.headers["location"] == "/dashboard/admin/students"


async def test_view_as_opens_the_pages_they_were_given(app_client, admin_user, db_session):
    await _login_admin(app_client)
    p = await _admission_officer(app_client, db_session, "ADMV", "35202-8729999-1", only_custom=True)
    await _login_admin(app_client)
    r = await app_client.post("/api/v1/view-as/start", json={"user_id": p["user_id"]})
    assert r.status_code == 200, r.text
    assert r.json()["redirect"] == "/dashboard/admin/students"
    me = (await app_client.get("/api/v1/auth/me")).json()
    assert "student.lookup" in me["extra_permissions"] and me["admin_home"] == "/dashboard/admin/students"
    assert (await app_client.get("/api/v1/students")).status_code == 200
