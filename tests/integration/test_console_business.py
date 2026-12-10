"""Owner console: the Business page (money in, recurring revenue, renewals, at risk) and the day-by-day trends
(uptime, growth, disk forecast)."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from console import business, service, trends
from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401  (fixture)

pytestmark = pytest.mark.asyncio


async def _add(c, slug="biz"):
    r = await c.post("/api/institutes", json={"name": f"{slug.title()} College", "slug": slug, "url": "http://127.0.0.1:8001", "token": TOKEN})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_business_page_adds_up(console, app_client, admin_user):  # noqa: F811
    c = await _signed_in(console)
    db = console.state.db
    iid = await _add(c)
    today = date.today()
    # Rs 30,000 every 3 months = Rs 10,000 a month
    r = await c.put(f"/api/institutes/{iid}/billing", json={"amount": "30000", "cycle_months": 3, "next_period_start": (today + timedelta(days=40)).isoformat(),
                                                           "auto_invoice": False, "invoice_days_before": 15})
    assert r.status_code == 200, r.text
    inv = await c.post(f"/api/institutes/{iid}/invoices", json={"lines": [{"description": "Setup and training", "amount": "50000"}],
                                                                "issued_on": (today - timedelta(days=20)).isoformat(),
                                                                "due_on": (today - timedelta(days=3)).isoformat()})
    assert inv.status_code in (200, 201), inv.text
    inv_id = inv.json()["id"]
    pay = await c.post(f"/api/invoices/{inv_id}/payments", json={"amount": "20000", "received_on": today.isoformat(), "method": "BANK"})
    assert pay.status_code in (200, 201), pay.text
    # an invoice under Documents for someone else, paid in part, and a receipt on its own
    d = await c.post("/api/documents", json={"kind": "INVOICE", "customer": {"name": "City School"}, "issued_on": today.isoformat(),
                                             "lines": [{"description": "Website", "qty": "1", "unit_price": "15000"}]})
    assert d.status_code in (200, 201), d.text
    did = d.json()["id"]
    assert (await c.post(f"/api/documents/{did}/payment", json={"amount": "5000", "received_on": today.isoformat(), "method": "CASH",
                                                               "make_receipt": True})).status_code in (200, 201)
    assert (await c.post("/api/documents", json={"kind": "RECEIPT", "customer": {"name": "Walk-in"}, "issued_on": today.isoformat(), "method": "CASH",
                                                  "lines": [{"description": "Training day", "qty": "1", "unit_price": "3000"}]})).status_code in (200, 201)
    # its licence ends in 20 days
    db.run("UPDATE institutes SET expires_on = ? WHERE id = ?", (today + timedelta(days=20)).isoformat(), iid)

    page = await c.get("/business")
    assert page.status_code == 200 and "Money in, last 12 months" in page.text
    b = (await c.get("/api/business")).json()
    k = b["kpis"]
    assert float(k["mrr"]) == 10000 and float(k["arr"]) == 120000 and k["institutes"] == 1
    assert float(k["in_this_month"]) == 20000 + 5000 + 3000                  # the receipt made from the payment is not counted twice
    this = b["money_in"][-1]
    assert float(this["subscriptions"]) == 20000 and float(this["other"]) == 8000 and len(b["money_in"]) == 12
    assert float(k["to_collect"]) == 30000 and float(k["overdue"]) == 30000
    assert k["renew_30"] == 1 and b["renewals"][0]["window"] == "30 days" and b["renewals"][0]["days_left"] == 20
    assert k["at_risk"] == 1 and any("overdue" in x for x in b["at_risk"][0]["risk"])
    row = b["institutes"][0]
    assert float(row["paid_this_year"]) == 20000 and b["by_plan"][0]["institutes"] == 1


async def test_trends_count_only_the_round_and_give_uptime_growth_and_disk(console, app_client, admin_user, monkeypatch):  # noqa: F811
    c = await _signed_in(console)
    db = console.state.db
    iid = await _add(c, "trend")
    assert db.one("SELECT count(*) AS n FROM daily_stats")["n"] == 0             # adding it (a check by hand) is not counted

    await c.post("/api/round")
    await c.post("/api/round")

    async def unreachable(inst, method, path, body=None):
        raise service.InstituteError("Could not reach it")
    monkeypatch.setattr(service, "call", unreachable)
    await c.post("/api/round")
    monkeypatch.undo()

    row = db.one("SELECT * FROM daily_stats WHERE institute_id = ?", iid)
    assert row["checks"] == 3 and row["up_checks"] == 2 and row["students"] is not None
    t = (await c.get(f"/api/institutes/{iid}/trends")).json()
    assert t["this_month"]["pct"] == pytest.approx(66.67, abs=0.01) and t["this_month"]["down_minutes"] == 5
    assert len(t["days"]) == 1 and t["months"][0]["checks"] == 3

    # growth: last figures of each month
    today = date.today()
    last_month_end = today.replace(day=1) - timedelta(days=1)
    db.run("INSERT INTO daily_stats (institute_id, day, checks, up_checks, latency_sum, students, staff) VALUES (?, ?, 288, 288, 0, 40, 5)",
           iid, last_month_end.isoformat())
    g = trends.growth(db, 12, today)
    assert len(g) == 12 and g[-2]["students"] == 40 and g[-1]["students"] == row["students"] and g[0]["students"] is None

    # disk: 1% more each day for 20 days -> about 30% a month, full in (100 - now) days
    for n in range(20):
        dday = (today - timedelta(days=19 - n)).isoformat()
        db.run("""INSERT INTO daily_stats (institute_id, day, checks, up_checks, latency_sum, disk_used_pct) VALUES (?, ?, 1, 1, 0, ?)
                  ON CONFLICT(institute_id, day) DO UPDATE SET disk_used_pct = excluded.disk_used_pct""", iid, dday, 50.0 + n)
    dk = trends.disk(db, today)
    assert dk["growth_per_month_pct"] == pytest.approx(30.0, abs=0.1) and dk["full_in_days"] == 31 and dk["now_pct"] == 69.0
    assert (await c.get("/api/server")).json()["disk_trend"]["full_in_days"] == 31
    assert business.overview(db)["kpis"]["institutes"] == 1
