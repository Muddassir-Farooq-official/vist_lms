"""The owner console end to end, against the real institute app: owner sign-in (password + code), adding an institute with
its key, plans and licences applied at the institute, server requests, and alerts sent once."""
from __future__ import annotations

import time
from datetime import timedelta

import httpx
import pytest
from httpx import ASGITransport

from app.core.clock import institute_today
from app.core.config import settings
from app.licence import state
from console import alerts, auth, service
from console.config import ConsoleSettings
from console.main import create_app
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio
TOKEN = "k" * 48
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
PW = "Owner#Console-2026"


@pytest.fixture
def console(tmp_path, monkeypatch, app_client):
    from app.main import app as lms

    monkeypatch.setattr(settings, "console_token", TOKEN)
    state.forget()
    cfg = ConsoleSettings(owner_username="owner", owner_password_hash=auth.hash_password(PW), totp_secret=SECRET,
                          session_secret="s" * 48, db_path=str(tmp_path / "console.db"), public_url="https://console.example",
                          poll_seconds=300, secure_cookies=False, dev=True)

    def to_lms(inst):
        return httpx.AsyncClient(transport=ASGITransport(app=lms), base_url="http://lms", timeout=30,
                                 headers={"X-Console-Token": inst["token"]})
    monkeypatch.setattr(service, "client_for", to_lms)
    auth.reset_failures()
    app = create_app(cfg)
    yield app
    state.forget()


async def _signed_in(app) -> httpx.AsyncClient:
    c = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://console")
    code = auth.code_now(SECRET, time.time() + 30)          # the next step: never the one a previous test used
    r = await c.post("/login", data={"username": "owner", "password": PW, "code": code})
    assert r.status_code == 303, r.text
    c.headers["X-Console-Request"] = "1"
    return c


async def test_only_the_owner_with_password_and_code_gets_in(console):
    c = httpx.AsyncClient(transport=ASGITransport(app=console), base_url="http://console")
    assert (await c.get("/")).status_code == 303 and (await c.get("/api/overview")).status_code == 401
    bad = await c.post("/login", data={"username": "owner", "password": PW, "code": "000000"})
    assert bad.status_code == 401
    bad = await c.post("/login", data={"username": "owner", "password": "wrong", "code": auth.code_now(SECRET)})
    assert bad.status_code == 401
    code = auth.code_now(SECRET)
    ok = await c.post("/login", data={"username": "owner", "password": PW, "code": code})
    assert ok.status_code == 303 and "httponly" in ok.headers["set-cookie"].lower() and "samesite=strict" in ok.headers["set-cookie"].lower()
    c2 = httpx.AsyncClient(transport=ASGITransport(app=console), base_url="http://console")
    replay = await c2.post("/login", data={"username": "owner", "password": PW, "code": code})
    assert replay.status_code == 401                                                        # a code works once
    page = await c.get("/")
    assert page.status_code == 200 and "Content-Security-Policy" in page.headers
    assert (await c.post("/api/round")).status_code == 403                                  # changes need the console's own header
    for _ in range(5):
        await c2.post("/login", data={"username": "owner", "password": "nope", "code": "123456"})
    assert (await c2.post("/login", data={"username": "owner", "password": PW, "code": auth.code_now(SECRET, time.time() + 30)})).status_code == 429
    auth.reset_failures()


async def test_add_an_institute_set_its_plan_and_licence_and_ask_its_server(console, app_client, admin_user):
    c = await _signed_in(console)
    wrong = await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": "x" * 40})
    assert wrong.status_code == 422 and "refused the key" in wrong.json()["detail"]
    r = await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    ov = (await c.get("/api/overview")).json()
    row = ov["institutes"][0]
    assert row["up"] and row["counts"]["users"] >= 1 and row["plan"] == "Every module" and ov["totals"]["institutes"] == 1
    assert any(p["kind"] == "BACKUP" for p in row["problems"])                              # never backed up in the tests

    # Basic plan + ended long ago: the institute refuses payroll (not in plan) and every change (read-only)
    end = institute_today() - timedelta(days=30)
    lic = await c.put(f"/api/institutes/{iid}/licence", json={"plan_code": "basic", "extra_modules": ["library"], "expires_on": str(end),
                                                             "grace_days": 14, "licence_contact": "Call 0300-1111111"})
    assert lic.status_code == 200, lic.text
    assert lic.json()["applied"]["state"] == "READ_ONLY" and "library" in lic.json()["applied"]["modules"]
    await _login_admin(app_client)
    assert (await app_client.get("/api/v1/payroll/runs")).json()["error"]["code"] == "NOT_IN_PLAN"
    assert (await app_client.get("/api/v1/library/books")).status_code != 403                  # the extra module
    assert (await app_client.post("/api/v1/announcements", json={})).status_code == 423
    detail = (await c.get(f"/api/institutes/{iid}")).json()
    assert detail["summary"]["licence_synced"] is True and "token" not in detail["institute"]
    assert any(h["action"] == "licence.set" for h in detail["history"])
    assert (await c.put(f"/api/institutes/{iid}/licence", json={"read_only": True})).status_code == 422     # needs a reason

    # renewing brings it back at once
    assert (await c.put(f"/api/institutes/{iid}/licence", json={"plan_code": "full", "expires_on": str(institute_today() + timedelta(days=365))})).status_code == 200
    assert (await app_client.post("/api/v1/announcements", json={})).status_code != 423
    assert (await app_client.get("/api/v1/payroll/runs")).status_code == 200

    # changing a plan applies to every institute on it
    pl = (await c.get("/api/plans")).json()
    full = next(p for p in pl["plans"] if p["code"] == "full")
    assert full["institutes"] == 1
    saved = (await c.put("/api/plans/full", json={"code": "full", "name": "Full", "modules": [m for m in full["modules"] if m != "payroll"]})).json()
    assert saved["institutes_updated"] == 1
    assert (await app_client.get("/api/v1/payroll/runs")).status_code == 403
    assert (await c.delete("/api/plans/full")).status_code == 422                                # in use

    # the server is asked for a backup and a restore test
    j = (await c.post(f"/api/institutes/{iid}/jobs", json={"kind": "BACKUP_NOW"})).json()
    assert j["status"] == "PENDING" and (await c.post(f"/api/institutes/{iid}/jobs", json={"kind": "VERIFY"})).status_code == 200
    assert {x["kind"] for x in (await c.get(f"/api/institutes/{iid}")).json()["status"]["jobs"]} == {"BACKUP_NOW", "VERIFY"}

    # removing it from the console never touches the institute
    assert (await c.post(f"/api/institutes/{iid}/remove", json={"confirm": "nope"})).status_code == 422
    assert (await c.post(f"/api/institutes/{iid}/remove", json={"confirm": "test"})).status_code == 200
    assert (await app_client.get("/api/v1/payroll/runs")).status_code == 403                     # its licence stays as it was

    # added again (e.g. the console's file was lost): its licence is taken over from the institute
    again = (await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})).json()
    d = (await c.get(f"/api/institutes/{again['id']}")).json()["institute"]
    assert d["plan_code"] == "full" and d["expires_on"] == str(institute_today() + timedelta(days=365))


async def test_alerts_are_sent_once_and_when_resolved(console, app_client, admin_user, monkeypatch):
    c = await _signed_in(console)
    iid = (await c.post("/api/institutes", json={"name": "Alert College", "slug": "alert", "url": "http://127.0.0.1:8001", "token": TOKEN})).json()["id"]
    sent = []

    async def capture(db, subject, body):
        sent.append(subject)
        return ["captured"]
    monkeypatch.setattr(alerts, "send_all", capture)
    r1 = (await c.post("/api/round")).json()
    assert r1["sent"] >= 2 and any("never been backed up" in s for s in sent) and any("restore test" in s for s in sent)
    n = len(sent)
    await c.post("/api/round")
    assert len(sent) == n                                                                      # nothing twice

    # it stops answering: told only on the second check, and told again when it is back
    real = service.client_for

    async def unreachable(inst, method, path, body=None):
        raise service.InstituteError("Could not reach it: ConnectError")
    monkeypatch.setattr(service, "call", unreachable)
    await c.post("/api/round")
    assert not any("not answering" in s for s in sent)
    await c.post("/api/round")
    assert sum("not answering" in s for s in sent) == 1
    monkeypatch.undo()
    monkeypatch.setattr(service, "client_for", real)
    monkeypatch.setattr(settings, "console_token", TOKEN)
    monkeypatch.setattr(alerts, "send_all", capture)
    await c.post("/api/round")
    assert any("resolved" in s for s in sent)
    issues = (await c.get("/api/alerts")).json()["issues"]
    assert any(i["kind"] == "DOWN" and i["resolved_at"] for i in issues)

    # the settings never send a saved secret back
    await c.put("/api/alerts", json={"email": {"on": True, "host": "smtp.example", "password": "secret-pw", "to": "me@example"}})
    s = (await c.get("/api/alerts")).json()["settings"]["email"]
    assert s["password"] == "" and s["password_set"] is True and s["host"] == "smtp.example"
    await c.put("/api/alerts", json={"email": {"password": ""}})                                  # empty keeps it
    assert (await c.get("/api/alerts")).json()["settings"]["email"]["password_set"] is True
    assert iid
