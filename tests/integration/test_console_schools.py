"""School portals (school_vist) in the owner console: told apart by their status, their own Schools page, school plans
built from the school modules, licences with school modules and grace 0, and none of the LMS-only calls."""
from __future__ import annotations

import time

import httpx
import pytest
from fastapi import FastAPI, Header, HTTPException
from httpx import ASGITransport

from console import auth, broadcast, schools, service, support
from console.config import ConsoleSettings
from console.main import create_app

pytestmark = pytest.mark.asyncio
TOKEN = "s" * 48
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PW = "Owner#Console-2026"


def school_app(seen: dict) -> FastAPI:
    """A stand-in for a school_vist portal: only what school_vist 4.4 answers (anything else is 404, as there)."""
    app = FastAPI()

    def key(x_console_token: str | None) -> None:
        if x_console_token != TOKEN:
            raise HTTPException(404)

    @app.get("/internal/console/status")
    async def status(x_console_token: str | None = Header(default=None)):
        key(x_console_token)
        return {"kind": "school", "version": "4.8.0", "institute_name": "Green Valley School", "public_url": "https://gvs.example",
                "counts": {"students": 120, "staff": 9, "users": 140, "signed_in_last_7_days": 30},
                "backups": {"last": None, "last_ok": None, "verify": None, "failed_last_30_days": 0}, "helper_last_seen": None, "jobs": [],
                "licence": seen.get("licence") or {"set": False, "state": "ACTIVE"}, "closure": None, "server": None,
                "setup": {"done": 6, "total": 6, "steps": []}}

    @app.put("/internal/console/licence")
    async def licence(body: dict, x_console_token: str | None = Header(default=None)):
        key(x_console_token)
        seen["licence"] = {**body, "set": True, "state": "ACTIVE"}
        seen.setdefault("pushed", []).append(body)
        return seen["licence"]

    @app.get("/internal/console/admins")
    async def admins(x_console_token: str | None = Header(default=None)):
        key(x_console_token)
        return {"admins": [{"username": "ADMIN", "active": True, "last_login_at": None, "two_step": True, "must_change_password": False}]}

    @app.api_route("/internal/console/{rest:path}", methods=["GET", "POST", "PUT", "DELETE"])
    async def other(rest: str, x_console_token: str | None = Header(default=None)):
        seen.setdefault("other", []).append(rest)                  # e.g. billing, tickets, videos, usage: school_vist has none
        raise HTTPException(404)

    return app


@pytest.fixture
def console(tmp_path, monkeypatch):
    seen: dict = {}
    school = school_app(seen)
    cfg = ConsoleSettings(owner_username="owner", owner_password_hash=auth.hash_password(PW), totp_secret=SECRET, session_secret="s" * 48,
                          db_path=str(tmp_path / "console.db"), public_url="https://console.example", poll_seconds=300, secure_cookies=False, dev=True)
    monkeypatch.setattr(service, "client_for", lambda inst: httpx.AsyncClient(transport=ASGITransport(app=school), base_url="http://school",
                                                                             timeout=30, headers={"X-Console-Token": inst["token"]}))
    auth.reset_failures()
    app = create_app(cfg)
    app.state.seen = seen
    return app


async def _signed_in(app) -> httpx.AsyncClient:
    c = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://console")
    r = await c.post("/login", data={"username": "owner", "password": PW, "code": auth.code_now(SECRET, time.time() + 30)})
    assert r.status_code == 303, r.text
    c.headers["X-Console-Request"] = "1"
    return c


async def _add(c) -> dict:
    r = await c.post("/api/institutes", json={"name": "Green Valley School", "slug": "gvs", "url": "http://127.0.0.1:8300", "token": TOKEN})
    assert r.status_code == 201, r.text
    return r.json()


async def test_a_school_is_told_apart_and_has_its_own_page(console):
    c = await _signed_in(console)
    added = await _add(c)
    assert added["kind"] == "school" and added["page"] == f"/schools/{added['id']}"
    assert [i["slug"] for i in (await c.get("/api/overview?kind=school")).json()["institutes"]] == ["gvs"]
    assert (await c.get("/api/overview")).json()["institutes"] == []                         # not on the LMS list
    one = (await c.get(f"/api/institutes/{added['id']}")).json()
    assert one["institute"]["kind"] == "school" and one["institute"]["grace_days"] == 0 and one["summary"]["modules_total"] == len(schools.ALL)
    page = await c.get(f"/schools/{added['id']}")
    assert page.status_code == 200 and "Back up now" in page.text and "Administrator password" in page.text
    for lms_only in ("Close the portal with a message", "Admission bot", "Complete backup package", "Message to the institute"):
        assert lms_only not in page.text
    moved = await c.get(f"/institutes/{added['id']}", follow_redirects=False)
    assert moved.status_code == 303 and moved.headers["location"] == f"/schools/{added['id']}"
    lst = await c.get("/schools")
    assert lst.status_code == 200 and "Add a school" in lst.text and "Add from this server" not in lst.text


async def test_school_plans_and_licence(console):
    c = await _signed_in(console)
    sid = (await _add(c))["id"]
    lms_plans = (await c.get("/api/plans")).json()
    assert {p["code"] for p in lms_plans["plans"]} == {"basic", "standard", "full"} and lms_plans["kind"] == "lms"
    r = await c.put("/api/plans/school-basic", json={"code": "school-basic", "name": "School Basic", "kind": "school",
                                                     "modules": ["setup", "admissions", "students", "fees", "library"]})   # library: an LMS module
    assert r.status_code == 200
    sp = (await c.get("/api/plans?kind=school")).json()
    assert [p["code"] for p in sp["plans"]] == ["school-basic"] and sp["plans"][0]["modules"] == ["admissions", "fees", "setup", "students"]
    assert [m["key"] for m in sp["modules"]] == list(schools.ALL)
    assert (await c.put("/api/plans/basic", json={"code": "basic", "name": "x", "kind": "school", "modules": []})).status_code == 422
    assert (await c.put(f"/api/institutes/{sid}/licence", json={"plan_code": "basic"})).status_code == 422     # an LMS plan for a school
    r = await c.put(f"/api/institutes/{sid}/licence", json={"plan_code": "school-basic", "extra_modules": ["exams", "obe"], "expires_on": "2027-03-31",
                                                            "warn_days": 15, "grace_days": 0, "licence_contact": "0300-1234567"})
    assert r.status_code == 200, r.text
    sent = console.state.seen["pushed"][-1]
    assert sent["modules"] == ["admissions", "exams", "fees", "setup", "students"]              # school modules only (obe dropped)
    assert sent["grace_days"] == 0 and sent["plan_name"] == "School Basic"                       # 0 stays 0 (was sent as 14 before)
    # saving the school plan sends the new modules to the schools on it
    await c.put("/api/plans/school-basic", json={"code": "school-basic", "name": "School Basic", "kind": "school", "modules": ["setup", "students"]})
    assert console.state.seen["pushed"][-1]["modules"] == ["exams", "setup", "students"]


async def test_no_lms_only_calls_to_a_school(console):
    from console.db import DB

    c = await _signed_in(console)
    await _add(c)
    db: DB = console.state.db
    inst = db.one("SELECT * FROM institutes WHERE slug = 'gvs'")
    assert await service.push_billing(db, inst, force=True) is False
    assert broadcast.targets(db, "ALL", [], []) == []
    assert await support.sync_all(db) == []
    await c.post("/api/round")
    assert not [x for x in console.state.seen.get("other", []) if x.split("/")[0] in ("billing", "tickets", "videos", "usage", "notices", "messages")]
