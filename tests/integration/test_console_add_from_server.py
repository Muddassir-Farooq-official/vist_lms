"""Add from this server: the console lists the server's portals, asks the server to link one, and adds it from the key
the server hands over (checked against the real institute app), deleting the hand-over file. The key is never shown."""
from __future__ import annotations

import pytest

from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


@pytest.fixture
def rollout(tmp_path, monkeypatch):
    d = tmp_path / "rollout"
    for sub in ("requests", "done", "links"):
        (d / sub).mkdir(parents=True)
    (d / "portals.txt").write_text("vertex\tVIST Abbottabad\t187-127-220-153.sslip.io\t8000\t1\t0\n"
                                   "fims\tFIMS Haripur\tfims-haripur.sslip.io\t8001\t1\t0\n"
                                   "demovist\tAMS College (Demo)\tdemo-vist.sslip.io\t8002\t0\t1\n"
                                   "../bad\tx\tx\t1\t1\t0\n")
    monkeypatch.setenv("CONSOLE_ROLLOUT_DIR", str(d))
    return d


async def test_link_a_portal_on_this_server(console, rollout):  # noqa: F811
    c = await _signed_in(console)
    r = (await c.get("/api/server-portals")).json()
    assert r["ready"] and [p["name"] for p in r["portals"]] == ["vertex", "fims", "demovist"]      # a bad name is ignored
    assert not any(p["linked"] for p in r["portals"]) and r["portals"][2]["demo"] and not r["portals"][2]["enabled"]
    assert (await c.post("/api/server-portals/nothere/link")).status_code == 422
    assert (await c.post("/api/server-portals/fims/link")).status_code == 200
    req = list((rollout / "requests").glob("*.req"))
    assert len(req) == 1 and "ACTION=link\nNAME=fims\n" in req[0].read_text()
    assert (await c.get("/api/server-portals")).json()["portals"][1]["linking"]
    assert (await c.post("/api/server-portals/fims/link")).status_code == 422                       # already asked
    # the server made the key and handed it over (sites.sh console-link-auto); a broken hand-over is dropped
    (rollout / "links" / "fims.env").write_text(f"NAME=fims\nTITLE=FIMS Haripur\nPORT=8001\nDOMAIN=fims-haripur.sslip.io\nTOKEN={TOKEN}\n")
    (rollout / "links" / "junk.env").write_text("NAME=junk\nTOKEN=short\nPORT=x\n")
    r = (await c.get("/api/server-portals")).json()
    assert r["added"] == ["fims"] and not list((rollout / "links").glob("*.env"))                   # hand-over files deleted
    fims = next(p for p in r["portals"] if p["name"] == "fims")
    assert fims["linked"] and fims["institute_id"]
    inst = (await c.get(f"/api/institutes/{fims['institute_id']}")).json()
    assert inst["institute"]["name"] == "FIMS Haripur" and inst["institute"]["url"] == "http://127.0.0.1:8001"
    assert TOKEN not in str(inst)                                                                   # the key is never sent to the page
    # linked again later (a new key): the same institute, updated
    (rollout / "links" / "fims.env").write_text(f"NAME=fims\nTITLE=FIMS Haripur\nPORT=8001\nTOKEN={TOKEN}\n")
    assert (await c.get("/api/server-portals")).json()["added"] == ["fims"]
    assert len((await c.get("/api/overview")).json()["institutes"]) == 1
    assert any(h["action"] == "institute.relinked" for h in (await c.get(f"/api/institutes/{fims['institute_id']}")).json()["history"])
