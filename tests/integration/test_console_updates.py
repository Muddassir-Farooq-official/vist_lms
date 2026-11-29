"""The owner console's Updates page: it reads what scripts/server/rollout.sh keeps, and only ever leaves requests for
the server (which checks them again, tests/unit/test_safe_updates.py)."""
from __future__ import annotations

import pytest

from console import updates
from tests.integration.test_owner_console import _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


@pytest.fixture
def rollout(tmp_path, monkeypatch):
    d = tmp_path / "rollout"
    for sub in ("sites", "holds", "releases", "requests", "done"):
        (d / sub).mkdir(parents=True)
    (d / "pending.env").write_text("IMAGE=vist-lms:v1.78.0-abc1234\nSTAGE=WAITING\nAT=2026-11-29T09:00:00Z\nDETAIL=early: demoabc\nVERSION=1.78.0\nCOMMIT=abc1234\n")
    (d / "sites" / "demoabc.env").write_text("NAME=demoabc\nSTATUS=UPDATED\nAT=2026-11-29T09:00:00Z\nIMAGE=vist-lms:v1.78.0-abc1234\nPREV_IMAGE=vist-lms:v1.76.0-0000000\nDETAIL=OK\n")
    (d / "sites" / "vertex.env").write_text("NAME=vertex\nSTATUS=UPDATED\nAT=2026-11-20T09:00:00Z\nIMAGE=vist-lms:v1.76.0-0000000\nPREV_IMAGE=\nDETAIL=OK\n")
    (d / "holds" / "fims.env").write_text("NAME=fims\nREASON=Exams until 15 Dec\nAT=2026-11-28T09:00:00Z\n")
    (d / "log").write_text("2026-11-29T09:00:00Z\tdemoabc\tUPDATED\tvist-lms:v1.78.0-abc1234\tOK\n")
    monkeypatch.setenv("CONSOLE_ROLLOUT_DIR", str(d))
    return d


async def test_the_updates_page_shows_versions_and_what_changes(console, rollout):  # noqa: F811
    c = await _signed_in(console)
    assert (await c.get("/updates")).status_code == 200
    st = (await c.get("/api/updates")).json()
    assert st["ready"] and st["pending"]["version"] == "1.78.0" and st["pending"]["stage_text"] == "Waiting for your approval"
    rows = {r["name"]: r for r in st["institutes"]}
    assert [r["name"] for r in st["institutes"]][0] == "vertex"
    assert rows["demoabc"]["on_pending"] and rows["demoabc"]["prev_version"] == "1.76.0"
    assert rows["vertex"]["version"] == "1.76.0" and not rows["vertex"]["on_pending"]
    assert rows["fims"]["hold"]["reason"] == "Exams until 15 Dec"
    assert st["notes_from"] == "1.76.0" and all(n["version"] != "1.76.0" for n in st["notes"])
    assert {"1.77.0"} <= {n["version"] for n in st["notes"]}                         # what Vertex would get


async def test_requests_are_only_left_for_the_server(console, rollout):  # noqa: F811
    c = await _signed_in(console)
    old = await c.post("/api/updates/approve", json={"image": "vist-lms:v1.77.0-1111111"})
    assert old.status_code == 422                                                    # not the one waiting
    ok = await c.post("/api/updates/approve", json={"image": "vist-lms:v1.78.0-abc1234"})
    assert ok.status_code == 200, ok.text
    reqs = list((rollout / "requests").glob("*.req"))
    assert len(reqs) == 1 and "ACTION=approve" in reqs[0].read_text() and "IMAGE=vist-lms:v1.78.0-abc1234" in reqs[0].read_text()
    assert (await c.post("/api/updates/approve", json={"image": "vist-lms:v1.78.0-abc1234"})).status_code == 422   # already asked

    assert (await c.post("/api/updates/demoabc/rollback", json={"confirm": "x"})).status_code == 422
    assert (await c.post("/api/updates/demoabc/rollback", json={"confirm": "demoabc"})).status_code == 200
    assert (await c.post("/api/updates/vertex/hold", json={"reason": ""})).status_code == 422
    r = await c.post("/api/updates/vertex/hold", json={"reason": "Exams\nACTION=approve"})
    assert r.status_code == 200
    held = [p.read_text() for p in (rollout / "requests").glob("*.req") if "ACTION=hold" in p.read_text()][0]
    assert held.count("ACTION=") == 1                                                # no way to smuggle a second line in
    assert (await c.post("/api/updates/../x/update", json={})).status_code in (404, 422)
    assert (await c.post("/api/updates/BAD/update", json={})).status_code == 422
    assert (await c.post("/api/updates/vertex/delete", json={})).status_code == 404
    st = (await c.get("/api/updates")).json()
    assert {q["result"] for q in st["requests"]} == {"QUEUED"} and len(st["requests"]) == 3


async def test_the_owner_is_told_what_happened(console, rollout):  # noqa: F811
    db = console.state.db
    assert updates.new_events(db) == []                                              # the first look starts from now
    with (rollout / "log").open("a") as f:
        f.write("2026-11-29T10:00:00Z\t-\tWAITING\tvist-lms:v1.79.0-def5678\tearly: demoabc\n")
        f.write("2026-11-29T10:05:00Z\tfims\tROLLED_BACK\tvist-lms:v1.79.0-def5678\tfailed its checks; put back by itself\n")
        f.write("2026-11-29T10:06:00Z\tfims\tROLLED_BACK\t\tput back by hand from x\n")
        f.write("2026-11-29T10:07:00Z\tvertex\tUPDATED\tvist-lms:v1.79.0-def5678\tOK\n")
    ev = updates.new_events(db)
    assert [e[0] for e in ev] == ["\U0001F7E1 Update 1.79.0 is waiting for your approval", "\U0001F7E0 fims: put back on its previous version"]
    assert updates.new_events(db) == []


async def test_not_set_up_yet(console, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("CONSOLE_ROLLOUT_DIR", str(tmp_path / "nothing"))
    c = await _signed_in(console)
    assert (await c.get("/api/updates")).json() == {"ready": False, "folder": str(tmp_path / "nothing")}
    assert (await c.post("/api/updates/vertex/release", json={})).status_code == 422
