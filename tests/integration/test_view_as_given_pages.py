"""A teacher given an administration page on Access control sees it under "Given to you" in the faculty side menu --
and so does an administrator using View as on that teacher (before, only the faculty pages showed; the given page was
reachable only through the small "Switch portal" box)."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests.integration.test_access_control import A, _person
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio


async def test_view_as_lists_the_pages_given_on_top_of_the_role(app_client, admin_user, db_session):
    t = await _person(app_client, db_session, "TGV", "TEACHER", "35202-8730001-1")
    r = await app_client.put(f"{A}/people/{t['user_id']}/rights", json={"overrides": [{"code": "timetable.manage", "effect": "GRANT"}]})
    assert r.status_code == 200, r.text
    await _login_admin(app_client)
    start = await app_client.post("/api/v1/view-as/start", json={"user_id": t["user_id"]})
    assert start.status_code == 200, start.text
    assert start.json()["redirect"].startswith("/dashboard/faculty")              # still their own portal
    me = (await app_client.get("/api/v1/auth/me")).json()
    assert me["viewing_as_by"] and "timetable.manage" in me["extra_permissions"]
    hrefs = [p["href"] for p in me["given_pages"]]
    assert hrefs and me["admin_home"] == hrefs[0] and all(h.startswith("/dashboard/admin") for h in hrefs)
    page = await app_client.get(hrefs[0])
    assert page.status_code == 200
    await app_client.post("/api/v1/view-as/stop")

    # the administrator's own /me lists nothing (they have the whole administration menu)
    await _login_admin(app_client)
    assert (await app_client.get("/api/v1/auth/me")).json()["given_pages"] == []


def test_every_portal_menu_adds_the_given_pages():
    js = Path("static/js/admin-common.js").read_text()
    assert "function addGivenPages(me)" in js and "addGivenPages(me);\n    wireDrawer();" in js and "Given to you" in js
