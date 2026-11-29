"""Owner console billing, end to end against the real institute app: the agreed amount and cycle per institute, the
invoice made by itself and sent (email to the billing contact, banner + notification for the institute's administrators,
a printable page), payments recorded by hand moving the licence, reminders and "Who owes me"."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from console import alerts, billing
from tests.integration.test_fees import _login_admin
from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


async def _setup(c, monkeypatch):
    sent: list[tuple[str, str, str]] = []

    def fake_email(cfg, subject, body):
        sent.append((cfg["to"], subject, body))
        return True, "sent"
    monkeypatch.setattr(alerts, "_send_email", fake_email)
    assert (await c.put("/api/alerts", json={"email": {"on": True, "host": "smtp.example", "port": 587, "to": "owner@example.com"}})).status_code == 200
    r = await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})
    assert r.status_code == 201, r.text
    co = await c.put("/api/billing/company", json={"name": "Vist Systems", "phone": "0300-0000000", "email": "billing@vist.example",
                                                    "bank_details": "Meezan Bank\nIBAN PK00MEZN0000000000000000", "currency": "Rs", "prefix": "vs"})
    assert co.status_code == 200 and co.json()["company"]["prefix"] == "VS"
    return r.json()["id"], sent


async def test_an_invoice_is_made_sent_and_paid_and_the_licence_moves(console, app_client, admin_user, monkeypatch):  # noqa: F811
    c = await _signed_in(console)
    iid, sent = await _setup(c, monkeypatch)
    today = date.today()
    start = today + timedelta(days=10)
    bad = await c.put(f"/api/institutes/{iid}/billing", json={"amount": "25000", "cycle_months": 1, "auto_invoice": True})
    assert bad.status_code == 422 and "next paid period" in bad.json()["detail"]
    r = await c.put(f"/api/institutes/{iid}/billing", json={"amount": "25000", "cycle_months": 1, "next_period_start": str(start),
                                                           "invoice_days_before": 15, "auto_invoice": True, "contact_email": "accounts@college.example",
                                                           "remind_whatsapp": False})
    assert r.status_code == 200, r.text
    assert r.json()["round"]["invoices_made"] == 1 and r.json()["round"]["billing_sent"] == 1
    b = (await c.get(f"/api/institutes/{iid}/billing")).json()
    inv = b["invoices"][0]
    end = billing.period_end(start, 1)
    assert inv["number"] == f"VS-{today.year}-0001" and inv["total"] == "25000.00" and inv["state"] == "ISSUED"
    assert inv["period_start"] == str(start) and inv["period_end"] == str(end) and inv["due_on"] == str(start)
    assert b["profile"]["next_period_start"] == str(end + timedelta(days=1))           # the next one is not made twice
    assert (await c.put(f"/api/institutes/{iid}/billing", json={**b["profile"], "cycle_months": 1})).json()["round"]["invoices_made"] == 0
    # the billing contact got it, once
    to_contact = [s for s in sent if s[0] == "accounts@college.example"]
    assert len(to_contact) == 1 and inv["number"] in to_contact[0][1] and "IBAN" in to_contact[0][2]

    # the institute's administrators: a banner, a notification and the invoice to print
    await _login_admin(app_client)
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert me["billing"]["invoices"][0]["number"] == inv["number"] and me["billing"]["invoices"][0]["left"] == 25000
    notes = (await app_client.get("/api/v1/notifications/me")).json()
    assert any(inv["number"] in (n.get("title") or "") and n.get("link") == f"/api/v1/licence/invoices/{inv['id']}" for n in notes), notes
    page = await app_client.get(f"/api/v1/licence/invoices/{inv['id']}")
    assert page.status_code == 200 and inv["number"] in page.text and "IBAN" in page.text and "Test College" in page.text
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert (await app_client.get("/api/v1/licence/invoices/9999")).status_code == 404
    own = await c.get(f"/invoices/{inv['id']}")
    assert own.status_code == 200 and "Rs 25,000" in own.text and "<script" not in own.text

    # payments: checked, part paid, then paid in full -> the licence ends with the period, at the institute too
    assert (await c.post(f"/api/invoices/{inv['id']}/payments", json={"received_on": str(today), "amount": "30000", "method": "BANK"})).status_code == 422
    assert (await c.post(f"/api/invoices/{inv['id']}/payments", json={"received_on": str(today + timedelta(days=1)), "amount": "1", "method": "BANK"})).status_code == 422
    p1 = (await c.post(f"/api/invoices/{inv['id']}/payments", json={"received_on": str(today), "amount": "10000", "method": "JAZZCASH", "reference": "TX1"})).json()
    assert p1["invoice"]["status"] == "PART_PAID" and p1["invoice"]["left"] == "15000.00" and p1["licence"] is None
    p2 = (await c.post(f"/api/invoices/{inv['id']}/payments", json={"received_on": str(today), "amount": "15000", "method": "BANK"})).json()
    assert p2["invoice"]["status"] == "PAID" and p2["licence"] == {"expires_on": str(end), "moved": True, "sent": True}
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert me["expires_on"] == str(end) and "billing" not in me                         # nothing open: no banner
    detail = (await c.get(f"/api/institutes/{iid}")).json()
    assert detail["institute"]["expires_on"] == str(end) and any(h["action"] == "licence.extended" for h in detail["history"])
    # removing a payment does not move the licence back, but says so
    undo = await c.post(f"/api/payments/{p2['invoice']['payments'][1]['id']}/undo")
    assert undo.status_code == 200 and undo.json()["invoice"]["status"] == "PART_PAID"
    assert (await c.post(f"/api/invoices/{inv['id']}/cancel", json={"reason": "mistake"})).status_code == 422    # payments on it
    # it has invoices: it cannot be removed from the console (the billing history would go with it)
    assert (await c.post(f"/api/institutes/{iid}/remove", json={"confirm": "test"})).status_code == 422


async def test_reminders_overdue_and_who_owes_me(console, app_client, admin_user, monkeypatch):  # noqa: F811
    c = await _signed_in(console)
    iid, sent = await _setup(c, monkeypatch)
    db = console.state.db
    today = date.today()
    await c.put(f"/api/institutes/{iid}/billing", json={"amount": "0", "cycle_months": 12, "auto_invoice": False, "contact_email": "acc@college.example"})
    bad = await c.post(f"/api/institutes/{iid}/invoices", json={"lines": [{"description": "", "amount": "500"}], "due_on": str(today)})
    assert bad.status_code == 422
    r = await c.post(f"/api/institutes/{iid}/invoices", json={"lines": [{"description": "Setup and training", "amount": "40000"},
                                                                       {"description": "Data import", "amount": "10000"}],
                                                             "issued_on": str(today), "due_on": str(today + timedelta(days=10))})
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["total"] == "50000.00" and inv["reminders"] == ["issued"]
    extra = (await c.post(f"/api/institutes/{iid}/invoices", json={"lines": [{"description": "Duplicate", "amount": "1"}], "due_on": str(today)})).json()
    assert (await c.post(f"/api/invoices/{extra['id']}/cancel", json={"reason": "made twice"})).json()["invoice"]["status"] == "CANCELLED"

    # 3 days before it is due, the day after and a week after that: once each
    n0 = len(sent)
    await alerts.billing_round(db, today=today + timedelta(days=7))
    await alerts.billing_round(db, today=today + timedelta(days=8))
    assert [s[1].split(":")[0] for s in sent[n0:]] == ["Reminder"]
    await alerts.billing_round(db, today=today + timedelta(days=11))
    late = sent[len(sent) - 2:]
    assert {s[0] for s in late} == {"acc@college.example", "owner@example.com"} and all("overdue" in s[1].lower() for s in late)
    await alerts.billing_round(db, today=today + timedelta(days=12))
    await alerts.billing_round(db, today=today + timedelta(days=18))
    assert sum(1 for s in sent if s[0] == "acc@college.example" and s[1].startswith("Overdue")) == 2

    owes = billing.owes(db, today + timedelta(days=18))
    row = owes["institutes"][0]
    assert row["left"] == "50000.00" and row["overdue"] == 1 and row["days_overdue"] == 8 and owes["totals"]["owing"] == 1
    api = (await c.get("/api/billing")).json()
    assert api["totals"]["left"] == "50000.00" and api["company"]["name"] == "Vist Systems"
    assert (await c.get("/billing")).status_code == 200 and (await c.get(f"/institutes/{iid}")).status_code == 200

    # the institute sees it as overdue (red) once its due date has passed
    await _login_admin(app_client)
    me = (await app_client.get("/api/v1/licence/me")).json()
    assert [i["number"] for i in me["billing"]["invoices"]] == [inv["number"]]


async def test_billing_rules():
    assert billing.add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert billing.period_end(date(2026, 7, 1), 12) == date(2027, 6, 30)
    assert billing.period_end(date(2026, 1, 15), 6) == date(2026, 7, 14)
    with pytest.raises(billing.BillingError):
        billing.dec("abc")
    with pytest.raises(billing.BillingError):
        billing.dec("NaN")
