"""Owner console: payment notices on an institute's portal. A bar per group that nobody can close, a box once after each
sign-in, a "View invoice" button for administrators, and taken down by hand or by itself when the invoice is paid."""
from __future__ import annotations

import asyncio
from datetime import date, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.banners.models import TopBanner
from app.banners.service import BannerService
from app.core.config import settings
from tests.integration.test_console_business import _add
from tests.integration.test_fees import _login_admin
from tests.integration.test_owner_console import _signed_in, console  # noqa: F401  (fixture)

pytestmark = pytest.mark.asyncio


async def _mine(app_client):
    r = await app_client.get("/api/v1/banners/mine")
    assert r.status_code == 200, r.text
    return r.json()


async def test_payment_notice_by_group_with_popup_and_taken_down_when_paid(console, app_client, admin_user, db_session):  # noqa: F811
    c = await _signed_in(console)
    iid = await _add(c, "notice")
    today = date.today()
    inv = (await c.post(f"/api/institutes/{iid}/invoices", json={"lines": [{"description": "Subscription", "amount": "25000"}],
                                                                 "issued_on": (today - timedelta(days=20)).isoformat(),
                                                                 "due_on": (today - timedelta(days=2)).isoformat()})).json()
    st = (await c.get("/api/notices")).json()
    assert st["institutes"][0]["open_invoice"]["number"] == inv["number"] and len(st["templates"]) >= 4
    overdue = next(t for t in st["templates"] if t["key"] == "overdue")

    # preview fills in the invoice; a placeholder with no unpaid invoice is refused
    msgs = {"management": overdue["messages"]["management"], "staff": "", "students": "The portal subscription is pending; {institute} has been told.",
            "parents": ""}
    pv = (await c.post("/api/notices/preview", json={"institute_ids": [iid], "messages": msgs})).json()["previews"][0]
    assert inv["number"] in pv["messages"]["management"] and "25,000" in pv["messages"]["management"] and "{" not in pv["messages"]["management"]
    assert set(pv["messages"]) == {"management", "students"}
    assert (await c.post("/api/notices", json={"institute_ids": [iid], "messages": {}})).status_code == 422

    r = await c.post("/api/notices", json={"institute_ids": [iid], "messages": msgs, "invoice_id": inv["id"], "tone": "red"})
    assert r.status_code == 201 and r.json()["placed"] == ["Notice College"], r.text
    row = (await c.get("/api/notices")).json()["notices"][0]
    assert row["status"] == "SHOWING" and row["remove_when_paid"] == 1 and row["invoice_number"] == inv["number"]

    # at the institute: administrators get the management bar with the invoice button and a box at sign-in
    await _login_admin(app_client)
    bars = [b for b in await _mine(app_client) if inv["number"] in b["message"]]
    assert len(bars) == 1 and bars[0]["popup"] and not bars[0]["dismissible"] and bars[0]["button_url"] == f"/api/v1/licence/invoices/{inv['id']}"
    assert (await app_client.post(f"/api/v1/banners/{bars[0]['id']}/dismiss")).status_code in (204, 422)
    assert (await app_client.post(f"/api/v1/banners/{bars[0]['id']}/popup-closed")).status_code == 204
    again = [b for b in await _mine(app_client) if inv["number"] in b["message"]]
    assert len(again) == 1 and not again[0]["popup"]                              # the bar stays; the box waits for the next sign-in
    await asyncio.sleep(0.01)
    await _login_admin(app_client)
    assert [b for b in await _mine(app_client) if inv["number"] in b["message"]][0]["popup"]
    # the administration cannot see, change or delete it under Top bars
    listing = (await app_client.get("/api/v1/banners")).json()["bars"]
    assert not any(inv["number"] in (b.get("message") or "") for b in listing)
    assert (await app_client.delete(f"/api/v1/banners/{bars[0]['id']}")).status_code == 404

    # students see their own message; a teacher (staff, left empty) sees nothing
    svc = BannerService(db_session)
    stu = await svc.mine(admin_user.id, ["STUDENT"])
    assert any("has been told" in b["message"] and "Notice College" in b["message"] for b in stu)
    assert not any("pending" in b["message"] or inv["number"] in b["message"] for b in await svc.mine(admin_user.id, ["TEACHER"]))
    pr = await svc.mine(admin_user.id, ["PRINCIPAL", "ADMIN"])
    assert sum(inv["number"] in b["message"] for b in pr) == 1                   # one bar, not one per role
    assert not [b for b in await svc.mine(admin_user.id, ["PRINCIPAL"]) if inv["number"] in b["message"]][0]["button_url"]

    # paid in full: taken down by itself
    p = await c.post(f"/api/invoices/{inv['id']}/payments", json={"amount": "25000", "received_on": today.isoformat(), "method": "BANK"})
    assert p.status_code == 200 and p.json()["notices_removed"] == 1, p.text
    assert not any(inv["number"] in b["message"] for b in await _mine(app_client))
    row = (await c.get("/api/notices")).json()["notices"][0]
    assert row["status"] == "REMOVED" and "paid" in row["removed_why"]


async def test_notice_on_many_institutes_dates_and_take_down(console, app_client, admin_user, db_session):  # noqa: F811
    c = await _signed_in(console)
    a = await _add(c, "manya")
    b = await _add(c, "manyb")                     # both are the same test portal: two notices land on it
    later = (date.today() + timedelta(days=5)).isoformat()
    r = await c.post("/api/notices", json={"institute_ids": [a, b], "messages": {"staff": "Maintenance payment pending for {institute}."},
                                           "starts_on": later, "ends_on": (date.today() + timedelta(days=9)).isoformat(), "popup": False})
    assert r.status_code == 201 and len(r.json()["placed"]) == 2, r.text
    rows = (await c.get("/api/notices")).json()["notices"]
    assert {x["status"] for x in rows} == {"WAITING"}
    bars = (await db_session.execute(select(TopBanner).where(TopBanner.name.startswith("[owner-notice:")))).scalars().all()
    assert len(bars) == 2 and all(not x.popup and x.starts_at.astimezone(ZoneInfo(settings.institute_timezone)).date().isoformat() == later for x in bars)
    assert not any("Maintenance payment" in x["message"] for x in await BannerService(db_session).mine(admin_user.id, ["TEACHER"]))   # not yet
    # a placeholder for an invoice nobody has is refused
    bad = await c.post("/api/notices", json={"institute_ids": [a], "messages": {"management": "Pay {amount} by {due_date}."}})
    assert bad.status_code == 422 and "No unpaid invoice" in bad.json()["detail"]
    # take one down
    first = rows[0]["id"]
    assert (await c.post(f"/api/notices/{first}/remove")).status_code == 200
    rows = {x["id"]: x for x in (await c.get("/api/notices")).json()["notices"]}
    assert rows[first]["status"] == "REMOVED" and "by you" in rows[first]["removed_why"]
    assert (await c.get("/notices")).status_code == 200
