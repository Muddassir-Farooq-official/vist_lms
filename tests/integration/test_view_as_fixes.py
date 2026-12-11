"""View as: the end of a view is logged however it ends (Exit, signing out, the 30 minutes running out / the tab closed
then the next refresh); the pages are told when the view ends (so they never carry on as the administrator's own
session on the person's screens); the person search shows real names and role names and skips switched-off accounts."""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select, update

from app.audit.models import AuditLog
from app.auth.models import User
from tests.integration.test_custom_role_landing import _admission_officer
from tests.integration.test_fees import _create_and_activate_student, _login_admin

pytestmark = pytest.mark.asyncio
V = "/api/v1/view-as"


async def _start(client, user_id):
    r = await client.post(f"{V}/start", json={"user_id": str(user_id)})
    assert r.status_code == 200, r.text
    assert client.cookies.get("view_as_open") and client.cookies.get("vist_viewing") == "1"
    return r


async def test_every_way_a_view_ends_is_logged_once(app_client, admin_user, db_session):
    sid, username = await _create_and_activate_student(app_client, cnic="35202-8750001-1")
    uid = (await db_session.execute(select(User.id).where(User.username == username))).scalar_one()

    # 1. Exit view
    await _login_admin(app_client)
    await _start(app_client, uid)
    me = (await app_client.get("/api/v1/auth/me")).json()
    assert me["viewing_as_by"] and me["viewing_as_until"]                  # the bar counts down to this
    assert (await app_client.post(f"{V}/stop")).status_code == 200
    assert not app_client.cookies.get("view_as_open") and not app_client.cookies.get("vist_viewing")
    # 2. signing out from inside the view
    await _start(app_client, uid)
    assert (await app_client.post("/api/v1/auth/logout")).status_code == 204
    # 3. the view's pass is gone (30 minutes, or the tab was closed): the next refresh brings the administrator back
    await _login_admin(app_client)
    await _start(app_client, uid)
    app_client.cookies.delete("access_token")
    assert (await app_client.post("/api/v1/auth/refresh")).status_code == 200
    assert (await app_client.get("/api/v1/auth/me")).json()["viewing_as_by"] is None
    assert not app_client.cookies.get("vist_viewing")

    rows = (await db_session.execute(select(AuditLog).where(AuditLog.action == "view_as.ended", AuditLog.entity_id == uid)
                                     .order_by(AuditLog.created_at))).scalars().all()
    assert len(rows) == 3, [r.action for r in rows]
    started = (await db_session.execute(select(AuditLog).where(AuditLog.action == "view_as.started", AuditLog.entity_id == uid))).scalars().all()
    assert len(started) == 3
    act = (await app_client.get("/api/v1/audit/activity", params={"action": "view_as", "page_size": 10})).json()["items"]
    hows = [x["summary"] for x in act if x["action"] == "view_as.ended"]
    assert {"Ended: Exit view", "Ended: signed out", "Ended: left the view"} <= set(hows), hows


async def test_search_names_and_switched_off_accounts(app_client, admin_user, db_session):
    sid, username = await _create_and_activate_student(app_client, cnic="35202-8750002-2")
    await _login_admin(app_client)
    made = (await app_client.post(f"/api/v1/parents/students/{sid}")).json()
    # the parent: by the guardian's own name, shown with it (not "Guardian")
    found = (await app_client.get(f"{V}/people", params={"q": "guardian payer"})).json()
    par = [p for p in found if p["kind"] == "Parent" and p["detail"].endswith(made["username"])]
    assert par and par[0]["name"] == "Guardian Payer" and par[0]["roles"] == ["Parent"]
    # a custom role by its name, not its code
    o = await _admission_officer(app_client, db_session, "VAF", "35202-8750003-3", only_custom=False)
    await _login_admin(app_client)
    row = next(p for p in (await app_client.get(f"{V}/people", params={"q": o["username"]})).json() if p["user_id"] == o["user_id"])
    assert any(r.startswith("Admission officer") for r in row["roles"]) and not any(r.startswith("C_") for r in row["roles"])
    # a switched-off account: listed, said so, no View-as button, and starting is refused
    await db_session.execute(update(User).where(User.username == username).values(is_active=False))
    await db_session.commit()
    stu = next(p for p in (await app_client.get(f"{V}/people", params={"q": username})).json() if p["kind"] == "Student")
    assert stu["can_view"] is False and "switched off" in stu["detail"]


def test_pages_never_carry_on_as_the_administrator():
    js = Path("static/js/admin-common.js").read_text()
    assert "function viewWasOpen()" in js and "if (viewWasOpen()) { viewEnded(); return { ok: false, status: 401, body: null }; }" in js
    assert "if (viewWasOpen()) { viewEnded(); return me; }" in js
    assert "viewAsCountdown(bar, me.viewing_as_until)" in js and "showViewAsBar(me.body);" in js
    css = Path("static/css/dashboard.css").read_text()
    assert "body.is-viewing-as #portal-switch" not in css                  # the person's other portals stay reachable
    assert 'id="va-ended"' in Path("templates/admin/view_as.html").read_text()
