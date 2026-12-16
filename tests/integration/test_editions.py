"""Two products on one system: the owner console chooses each institute's edition (University, or School & College),
which sets its institute type and shows the product's name; the institute's admin can't change the type."""
from __future__ import annotations

import pytest

from app import edition
from app.core.config import settings
from tests.integration.test_fees import _login_admin
from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    edition._cache = None
    monkeypatch.setattr(settings, "school_mode", 0)
    yield
    edition._cache = None


async def test_console_sets_the_edition_and_names_the_products(console, app_client, admin_user, db_session):  # noqa: F811
    c = await _signed_in(console)
    assert (await c.put("/api/products", json={"university": "VIST LMS", "school": "VIST School"})).json()["names"]["school"] == "VIST School"
    r = await c.post("/api/institutes", json={"name": "Green Valley School", "slug": "gvs", "url": "http://127.0.0.1:8001", "token": TOKEN,
                                              "edition": "school"})
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    e = (await c.get(f"/api/institutes/{iid}/edition")).json()
    assert e["kind"] == "school" and e["product"] == "VIST School" and e["locked"]
    assert settings.school_mode == 1                                             # the institute type follows the edition
    row = next(x for x in (await c.get("/api/overview")).json()["institutes"] if x["id"] == iid)
    assert row["edition"] == "school"

    # the sign-in page and the menus show the product's name
    page = (await app_client.get("/")).text
    assert "&middot; VIST School" in page

    # renaming the product reaches its institutes at once
    r = (await c.put("/api/products", json={"university": "VIST LMS", "school": "ClassDesk"})).json()
    assert r["sent"] == 1 and (await c.get(f"/api/institutes/{iid}/edition")).json()["product"] == "ClassDesk"

    # the institute's admin can't change the type any more; Settings shows it as set by the provider
    await _login_admin(app_client)
    bad = await app_client.put("/api/v1/policy", json={"values": {"school_mode": 0}})
    assert bad.status_code == 422 and "Only your portal provider" in bad.text
    rows = (await app_client.get("/api/v1/policy")).json()
    sm = next(x for x in rows if x["key"] == "school_mode")
    assert "School & College edition" in sm["ui"]["locked"]
    assert (await app_client.put("/api/v1/policy", json={"values": {"school_mode": 1}})).status_code == 200      # the same value is fine

    # and back to the University edition
    assert (await c.put(f"/api/institutes/{iid}/edition", json={"kind": "university"})).json()["kind"] == "university"
    assert settings.school_mode == 0


async def test_without_an_edition_nothing_changes(app_client, admin_user):
    assert "&middot;" not in (await app_client.get("/")).text.split("signin-foot")[1][:80]          # no product name shown
    await _login_admin(app_client)
    assert (await app_client.put("/api/v1/policy", json={"values": {"school_mode": 1}})).status_code == 200      # admins still choose
    rows = (await app_client.get("/api/v1/policy")).json()
    assert "locked" not in next(x for x in rows if x["key"] == "school_mode")["ui"]
    assert (await app_client.put("/api/v1/policy", json={"values": {"school_mode": 0}})).status_code == 200
