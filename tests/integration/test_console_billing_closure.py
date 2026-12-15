"""Owner console: close a portal for non-payment from "Who owes me", and the reopen prompt after a payment."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import closure
from tests.integration.test_console_billing import _setup
from tests.integration.test_owner_console import _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _fresh():
    closure._cache = None
    yield
    closure._cache = None


async def test_who_owes_me_shows_the_portal_and_payment_offers_to_reopen(console, app_client, db_session, monkeypatch):  # noqa: F811
    c = await _signed_in(console)
    iid, _sent = await _setup(c, monkeypatch)
    today = date.today()
    await c.put(f"/api/institutes/{iid}/billing", json={"amount": "0", "cycle_months": 12, "auto_invoice": False})
    inv = (await c.post(f"/api/institutes/{iid}/invoices", json={"lines": [{"description": "December", "amount": "25000"}],
                                                                "issued_on": str(today - timedelta(days=20)), "due_on": str(today - timedelta(days=5))})).json()

    # known from the institute's status (read when it was added, then every round)
    row = (await c.get("/api/billing")).json()["institutes"][0]
    assert row["overdue"] == 1
    await c.post(f"/api/institutes/{iid}/refresh")
    assert (await c.get("/api/billing")).json()["institutes"][0]["portal_closed"] is False

    # closing (as the billing page's "Close for non-payment" does) shows at once, without waiting for the next round
    r = await c.put(f"/api/institutes/{iid}/closure", json={"closed": True, "title": "Portal paused", "admins_may_enter": True,
                                                            "message": f"Services are paused because invoice {inv['number']} is overdue."})
    assert r.status_code == 200 and (await closure._read(db_session)).closed is True
    assert (await c.get("/api/billing")).json()["institutes"][0]["portal_closed"] is True

    # paying tells the page the portal is still closed (so it can offer to reopen) and that nothing else is overdue
    p = await c.post(f"/api/invoices/{inv['id']}/payments", json={"received_on": str(today), "amount": "25000", "method": "BANK"})
    assert p.status_code == 200, p.text
    assert p.json()["portal_closed"] is True and p.json()["still_overdue"] == 0
    assert (await closure._read(db_session)).closed is True                       # never reopened without asking you

    await c.put(f"/api/institutes/{iid}/closure", json={"closed": False})
    assert (await c.get("/api/billing")).json()["institutes"][0]["portal_closed"] is False
    assert (await c.get("/billing")).status_code == 200


async def test_the_status_reports_closure_but_not_the_message(app_client, console, db_session):  # noqa: F811
    from tests.integration.test_owner_console import TOKEN

    await closure.set_state(db_session, closed=True, title="Portal paused", message="Private reason", admins_may_enter=False)
    r = await app_client.get("/internal/console/status", headers={"X-Console-Token": TOKEN})
    assert r.status_code == 200, r.text
    c = r.json()["closure"]
    assert c["closed"] is True and c["title"] == "Portal paused" and c["since"] and "Private reason" not in r.text
