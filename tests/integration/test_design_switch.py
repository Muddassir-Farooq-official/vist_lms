"""The owner console's design switch (app/designs.py): classic unless the owner chooses new, per institute, back to
classic at once; nothing else can change it; it is in the institute's activity log."""
from __future__ import annotations

import pytest

from app import designs
from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


async def _linked(c):
    r = await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_classic_until_the_owner_switches_and_back_again(console, app_client, db_session):  # noqa: F811
    designs._cache.clear()
    assert await designs.get_all(db_session, fresh=True) == {"signin": "classic", "home": "classic", "menu": "classic"}
    c = await _signed_in(console)
    iid = await _linked(c)
    r = await c.get(f"/api/institutes/{iid}/designs")
    assert r.status_code == 200, r.text
    assert {d["key"]: d["value"] for d in r.json()["designs"]} == {"signin": "classic", "home": "classic", "menu": "classic"}

    r = await c.put(f"/api/institutes/{iid}/designs", json={"key": "signin", "value": "new"})
    assert r.status_code == 200, r.text
    assert {d["key"]: d["value"] for d in r.json()["designs"]} == {"signin": "new", "home": "classic", "menu": "classic"}
    r = await c.put(f"/api/institutes/{iid}/designs", json={"key": "signin", "value": "classic"})
    assert {d["key"]: d["value"] for d in r.json()["designs"]}["signin"] == "classic"

    assert (await c.put(f"/api/institutes/{iid}/designs", json={"key": "signin", "value": "fancy"})).status_code == 422
    assert (await c.put(f"/api/institutes/{iid}/designs", json={"key": "nothing", "value": "new"})).status_code in (404, 502)


async def test_only_the_console_can_change_it(app_client):
    assert (await app_client.get("/internal/console/designs")).status_code == 404
    assert (await app_client.put("/internal/console/designs", json={"key": "home", "value": "new"})).status_code == 404
    bad = {"X-Console-Token": "wrong"}
    assert (await app_client.put("/internal/console/designs", json={"key": "home", "value": "new"}, headers=bad)).status_code == 404


async def test_a_bad_stored_value_or_a_read_error_means_classic(db_session):
    from datetime import datetime, timezone

    from app.policy.models import PolicySetting

    db_session.add(PolicySetting(key="design.home", value="weird", updated_at=datetime.now(timezone.utc)))
    await db_session.flush()
    designs._cache.clear()
    assert await designs.choice(db_session, "home") == "classic"

    class Broken:
        async def execute(self, *a, **k):
            raise RuntimeError("database away")
    designs._cache.clear()
    assert await designs.choice(Broken(), "signin") == "classic"
