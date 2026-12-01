"""The owner console shows how far each institute has got with setting up (the administrators' own "Set up your LMS"
checklist, app/onboarding), on the Institutes table and on the institute's page."""
from __future__ import annotations

import pytest

from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


async def test_the_setup_progress_reaches_the_console(console, app_client, admin_user):  # noqa: F811
    c = await _signed_in(console)
    r = await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})
    assert r.status_code == 201, r.text
    await c.post("/api/round")
    ov = (await c.get("/api/overview")).json()["institutes"][0]
    su = ov["setup"]
    assert su["total"] == 11 and 0 <= su["done"] < su["total"]
    assert {s["key"] for s in su["steps"]} >= {"programs", "students", "timetable", "fees"}
    assert all(set(s) == {"key", "title", "done", "text"} for s in su["steps"])
    page = (await c.get(f"/api/institutes/{r.json()['id']}")).json()
    assert page["summary"]["setup"]["total"] == 11
