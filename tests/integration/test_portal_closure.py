"""Closing the portal with a message from the owner console (app/closure.py)."""
from __future__ import annotations

import pytest

from app import closure
from tests.integration.test_fees import _login_admin
from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _fresh():
    closure._cache = None
    yield
    closure._cache = None


def _set(st: closure.State) -> None:               # what this worker read (the middleware's database read is not the test's session)
    import time

    closure._cache = (time.monotonic() + 600, st)


async def test_open_by_default(app_client):
    assert (await app_client.get("/?reauth=1")).status_code == 200


async def test_closed_shows_the_message_everywhere_but_keeps_health_and_internal(app_client):
    _set(closure.State(closed=True, title="Closed for maintenance", message="Back at 5 pm.\nCall 0992-123456."))
    r = await app_client.get("/")
    assert r.status_code == 503 and "Closed for maintenance" in r.text and "Back at 5 pm." in r.text and r.headers["retry-after"] == "3600" and r.headers["x-portal-closed"] == "1"
    assert "Administrators: sign in" not in r.text
    for page in ("/dashboard/admin", "/dashboard/student"):
        assert (await app_client.get(page)).status_code == 503
    api = await app_client.post("/api/v1/auth/login", json={"username": "x", "password": "y"})
    assert api.status_code == 503 and api.json()["error"]["code"] == "PORTAL_CLOSED" and "Back at 5 pm." in api.json()["error"]["message"]
    assert (await app_client.get("/health")).status_code != 503
    assert (await app_client.get("/static/css/theme.css")).status_code == 200
    assert (await app_client.get("/internal/console/closure")).status_code == 404          # reaches the app: needs the console's key


async def test_administrators_may_still_enter_when_allowed(app_client, admin_user):
    _set(closure.State(closed=True, title="", message="Fees are overdue.", admins_may_enter=True))
    page = await app_client.get("/?reauth=1")
    assert page.status_code == 200 and "Only administrators can sign in" in page.text and "Fees are overdue." in page.text
    assert (await app_client.get("/dashboard/admin")).status_code == 503                   # not signed in yet
    await _login_admin(app_client)
    assert (await app_client.get("/dashboard/admin")).status_code == 200
    assert (await app_client.get("/api/v1/auth/me")).status_code == 200


async def test_owner_console_closes_and_reopens(console, app_client, db_session):  # noqa: F811
    c = await _signed_in(console)
    iid = (await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})).json()["id"]
    assert (await c.get(f"/api/institutes/{iid}/closure")).json()["closed"] is False
    r = await c.put(f"/api/institutes/{iid}/closure", json={"closed": True, "title": "Closed", "message": ""})
    assert r.status_code != 200                                                               # a message is needed
    r = await c.put(f"/api/institutes/{iid}/closure", json={"closed": True, "title": "Closed for now", "message": "Back on Monday."})
    assert r.status_code == 200 and r.json()["closed"] is True and r.json()["message"] == "Back on Monday."
    assert (await closure._read(db_session)).closed is True
    r = await c.put(f"/api/institutes/{iid}/closure", json={"closed": False})
    assert r.json()["closed"] is False and r.json()["message"] == "Back on Monday."          # kept for next time
