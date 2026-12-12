"""Home pages, new design C (owner console → Designs → Home pages): classic unless switched on; when on, the faculty
and office staff home pages get the tile area and its script, and keep every element their own scripts fill."""
from __future__ import annotations

import pytest

from app import designs

pytestmark = pytest.mark.asyncio
PAGES = {
    "/dashboard/faculty": ("faculty-dash", ("k-today", "k-unmarked", "k-review", "today-list", "attn-list", "course-cards")),
    "/dashboard/staff": ("staff-dash", ("k-today", "k-tasks", "k-req", "task-list", "attn-list", "req-list")),
}


async def test_classic_by_default(app_client, db_session):
    designs._cache.clear()
    for url, (root, ids) in PAGES.items():
        html = (await app_client.get(url)).text
        assert f'id="{root}"' in html and "home-tiles" not in html and "home-v2" not in html, url
        assert all(f'id="{i}"' in html for i in ids), url


async def test_tiles_when_the_owner_switches_home_pages_to_new(app_client, db_session):
    await designs.set_choice(db_session, "home", "new")
    for url, (root, ids) in PAGES.items():
        html = (await app_client.get(url)).text
        assert 'class="dash home-v2"' in html and 'id="home-tiles"' in html and "/static/js/home-tiles.js" in html, url
        assert all(f'id="{i}"' in html for i in ids), url               # the page's own data still has its places
        assert 'class="drawer-nav"' in html                                # the tiles are read from this menu
    await designs.set_choice(db_session, "home", "classic")
    assert "home-tiles" not in (await app_client.get("/dashboard/faculty")).text


async def test_the_tile_script_is_served(app_client):
    r = await app_client.get("/static/js/home-tiles.js")
    assert r.status_code == 200 and "home-tiles" in r.text and "Given to you" in r.text
