"""The institute's licence from the owner console: modules off by the plan, warnings, read-only after expiry, and the
console's private API (secret key, 404 to anyone else)."""
from __future__ import annotations

from datetime import timedelta

import pytest

from app.core.clock import institute_today
from app.core.config import settings
from app.licence import state
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio
TOKEN = "t" * 48
H = {"X-Console-Token": TOKEN}
TODAY = institute_today()


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(settings, "console_token", TOKEN)
    state.forget()
    yield
    state.forget()


async def _set(client, **lic):
    r = await client.put("/internal/console/licence", json=lic, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_private_api_is_invisible_without_the_right_key(app_client, admin_user, monkeypatch):
    for headers in ({}, {"X-Console-Token": "wrong"}, {"X-Console-Token": TOKEN[:-1] + "x"}):
        assert (await app_client.get("/internal/console/status", headers=headers)).status_code == 404
    monkeypatch.setattr(settings, "console_token", "")              # not linked to a console: switched off entirely
    assert (await app_client.get("/internal/console/status", headers={"X-Console-Token": ""})).status_code == 404
    monkeypatch.setattr(settings, "console_token", "short")           # a weak key is refused too
    assert (await app_client.get("/internal/console/status", headers={"X-Console-Token": "short"})).status_code == 404


async def test_status_reports_health_size_backups_and_licence(app_client, admin_user):
    r = await app_client.get("/internal/console/status", headers=H)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["version"] and set(s["counts"]) == {"students", "staff", "users", "signed_in_last_7_days"} and s["counts"]["users"] >= 1
    assert s["licence"]["set"] is False and s["licence"]["state"] == "ACTIVE" and "backups" in s
    assert {m["key"] for m in (await app_client.get("/internal/console/catalog", headers=H)).json()["modules"]} >= {"fees", "payroll", "library"}


async def test_no_licence_changes_nothing(app_client, admin_user):
    await _login_admin(app_client)
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert me["set"] is False and me["state"] == "ACTIVE" and me["off_pages"] == []
    assert (await app_client.get("/api/v1/payroll/runs")).status_code == 200
    assert (await app_client.post("/api/v1/announcements", json={})).status_code != 423


async def test_a_module_off_by_the_plan_leaves_menus_and_is_refused(app_client, admin_user):
    out = await _set(app_client, plan_code="basic", plan_name="Basic", modules=["fees", "exams"], customer_name="Test College")
    assert out["state"] == "ACTIVE" and out["modules"] == ["exams", "fees"]
    bad = await app_client.put("/internal/console/licence", json={"modules": ["nonsense"]}, headers=H)
    assert bad.status_code == 422
    await _login_admin(app_client)
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert "payroll" in me["off_pages"] and "library" in me["off_portals"] and "fees" not in me["off_pages"]
    assert {m["key"]: m["on"] for m in me["modules"]}["payroll"] is False
    r = await app_client.get("/api/v1/payroll/runs")
    assert r.status_code == 403 and r.json()["error"]["code"] == "NOT_IN_PLAN" and "HR & payroll" in r.json()["error"]["message"]
    page = await app_client.get("/dashboard/admin/payroll")
    assert page.status_code == 403 and "Not part of your plan" in page.text
    assert (await app_client.get("/dashboard/library")).status_code == 403
    assert (await app_client.get("/api/v1/fees/plans")).status_code != 403            # fees is in the plan
    assert (await app_client.get("/dashboard/admin/students")).status_code == 200    # the core is always on


async def test_warning_grace_then_read_only_and_nothing_is_lost(app_client, admin_user):
    await _set(app_client, expires_on=str(TODAY + timedelta(days=5)), contact="Call 0300-0000000 to renew")
    await _login_admin(app_client)
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert me["state"] == "EXPIRING" and me["days_left"] == 5 and me["contact"].startswith("Call")

    await _set(app_client, expires_on=str(TODAY - timedelta(days=3)), grace_days=14)
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert me["state"] == "GRACE" and me["days_left"] == 12
    assert (await app_client.post("/api/v1/announcements", json={})).status_code != 423          # still working in the grace days

    await _set(app_client, expires_on=str(TODAY - timedelta(days=20)), grace_days=14, contact="Call 0300-0000000 to renew")
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert me["state"] == "READ_ONLY"
    r = await app_client.post("/api/v1/announcements", json={"title": "x"})
    assert r.status_code == 423 and r.json()["error"]["code"] == "READ_ONLY" and "Call 0300" in r.json()["error"]["message"]
    assert (await app_client.get("/api/v1/students")).status_code == 200                         # reading still works
    assert (await app_client.post("/api/v1/auth/logout")).status_code in (200, 204)               # signing out works
    await _login_admin(app_client)                                                                 # and signing in

    # renewed: everything works again at once
    await _set(app_client, expires_on=str(TODAY + timedelta(days=365)))
    assert (await app_client.post("/api/v1/announcements", json={})).status_code != 423


async def test_the_owner_can_switch_read_only_on_with_a_reason(app_client, admin_user):
    await _set(app_client, read_only=True, read_only_reason="Payment for 2026-27 is pending.")
    await _login_admin(app_client)
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert me["state"] == "READ_ONLY" and me["reason"].startswith("Payment")
    r = await app_client.post("/api/v1/announcements", json={})
    assert r.status_code == 423 and "Payment for 2026-27 is pending" in r.json()["error"]["message"]
    # the console's own API still works while read-only
    await _set(app_client, read_only=False)
    assert (await app_client.post("/api/v1/announcements", json={})).status_code != 423


async def test_backup_and_restore_test_requests_for_the_server(app_client, admin_user):
    a = (await app_client.post("/internal/console/jobs", json={"kind": "BACKUP_NOW"}, headers=H)).json()
    again = (await app_client.post("/internal/console/jobs", json={"kind": "BACKUP_NOW"}, headers=H)).json()
    assert a["already"] is False and again["already"] is True and again["id"] == a["id"]
    v = await app_client.post("/internal/console/jobs", json={"kind": "VERIFY"}, headers=H)
    assert v.status_code == 200 and v.json()["status"] == "PENDING"
    assert (await app_client.post("/internal/console/jobs", json={"kind": "EXPORT_DB"}, headers=H)).status_code == 422
    jobs = (await app_client.get("/internal/console/status", headers=H)).json()["jobs"]
    assert {j["kind"] for j in jobs} == {"BACKUP_NOW", "VERIFY"}


async def test_messages_are_not_sent_when_sms_and_whatsapp_is_not_in_the_plan(app_client, admin_user, db_session):
    from app.sms.models import SmsMessage, SmsStatus
    from app.sms.service import SmsService

    await _set(app_client, plan_code="tiny", modules=["fees"])
    m = SmsMessage(to_number="03001234567", recipient="TEST", body="Hello", event="TEST", status=SmsStatus.QUEUED)
    db_session.add(m)
    await db_session.commit()
    out = await SmsService(db_session).send_pending()
    await db_session.commit()
    await db_session.refresh(m)
    assert out["logged"] == 1 and m.status == SmsStatus.LOGGED and "plan" in m.last_error
