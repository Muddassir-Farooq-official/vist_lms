"""New menu, design B (owner console → Designs → Menu): classic unless switched on; when on, every portal's menu is
marked for the icon rail and loads its script; the menu's links and the phone bar are the same either way."""
from __future__ import annotations

import time

import pytest

from app import designs

pytestmark = pytest.mark.asyncio
PAGES = ("/dashboard/faculty", "/dashboard/staff", "/dashboard/student", "/dashboard/parent", "/dashboard/admin",
         "/dashboard/accounts", "/dashboard/library")


def _set(menu: str) -> None:            # what this worker read last (the page middleware refreshes it)
    designs._cache["all"] = (time.monotonic() + 600, {"signin": "classic", "home": "classic", "menu": menu})


async def test_classic_by_default(app_client):
    _set("classic")
    for url in PAGES:
        html = (await app_client.get(url)).text
        assert 'class="drawer-nav"' in html and 'data-menu="v2"' not in html and "menu-v2.js" not in html, url
    designs._cache.clear()


async def test_rail_everywhere_when_the_owner_switches_the_menu_to_new(app_client):
    _set("new")
    try:
        for url in PAGES:
            r = await app_client.get(url)
            assert r.status_code == 200, url
            html = r.text
            assert 'data-menu="v2"' in html and "/static/js/menu-v2.js" in html, url
            assert 'class="bottom-nav"' in html and 'id="bottom-more"' in html, url      # the phone bar it builds on
    finally:
        designs._cache.clear()


async def test_known_is_classic_until_read_and_a_page_refreshes_it(app_client, db_session):
    designs._cache.clear()
    assert designs.known("menu") is False
    await designs.refresh_if_stale()                     # what the page middleware does
    assert designs.known("menu") is False                # nothing saved: classic


async def test_the_script_is_served(app_client):
    r = await app_client.get("/static/js/menu-v2.js")
    assert r.status_code == 200 and 'data-menu="v2"' in r.text and "bottom-plus" in r.text
