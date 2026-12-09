"""The accounts office reports: collections by fee type, bank book, receipt register, receivables ageing and
concessions register (Report centre)."""
from __future__ import annotations

import pytest

from tests.integration.test_combined_payment import FE, _fee
from tests.integration.test_fees import _create_and_activate_student, _login_admin

pytestmark = pytest.mark.asyncio
RC = "/api/v1/report-center/run"


async def _run(client, key, **params):
    r = await client.get(f"{RC}/{key}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_accounts_reports_add_up(app_client, admin_user, db_session, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "fee_payment_max_backdate_days", 3650)     # the fixed dates below grow older every day
    a, _ = await _create_and_activate_student(app_client, cnic="78301-0000001-1")
    b, _ = await _create_and_activate_student(app_client, cnic="78301-0000002-2")
    await _login_admin(app_client)
    for code, name, amount in (("TUI", "Tuition Fee", 50000), ("CLN", "Clinical Fee", 8000), ("RET", "Retention Fee", 2000)):
        await _fee(app_client, code, name, amount)
    fa = {f["fee_name"].split(" —")[0]: f["id"] for f in (await app_client.get(f"{FE}/accounts/students/{a}")).json()["assignments"]}
    fb = {f["fee_name"].split(" —")[0]: f["id"] for f in (await app_client.get(f"{FE}/accounts/students/{b}")).json()["assignments"]}
    r = await app_client.post(f"{FE}/accounts/students/{a}/combined-payment", json={
        "parts": [{"assignment_id": fa["Tuition Fee"], "amount": 50000}, {"assignment_id": fa["Clinical Fee"], "amount": 8000},
                  {"assignment_id": fa["Retention Fee"], "amount": 2000}], "method": "BANK_DEPOSIT", "reference": "SLIP-9001", "paid_on": "2026-09-10"})
    assert r.status_code == 201, r.text
    cash = await app_client.post(f"{FE}/assignments/{fb['Tuition Fee']}/payments", json={"amount": 10000, "method": "CASH", "paid_on": "2026-10-03"})
    assert cash.status_code == 201, cash.text
    period = {"from_date": "2026-07-01", "to_date": "2026-12-31"}

    by_month = await _run(app_client, "accounts.collections_by_fee_type", **period)
    labels = {c["key"]: c["label"] for c in by_month["columns"]}
    rows = {r["label"]: {labels[k]: v for k, v in r.items() if k in labels} for r in by_month["rows"]}
    assert rows["September 2026"]["Tuition Fee"] == 50000 and rows["September 2026"]["Clinical Fee"] == 8000 and rows["September 2026"]["Total received"] == 60000
    assert rows["October 2026"]["Tuition Fee"] == 10000 and by_month["totals"]["total"] == 70000
    by_method = await _run(app_client, "accounts.collections_by_fee_type", rows="method", **period)
    assert {r["label"]: r["total"] for r in by_method["rows"]} == {"Bank deposit": 60000, "Cash": 10000}
    only_cash = await _run(app_client, "accounts.collections_by_fee_type", method="CASH", **period)
    assert only_cash["totals"]["total"] == 10000

    bank = await _run(app_client, "accounts.bank_book", **period)
    assert [r["received"] for r in bank["rows"]] == [50000, 8000, 2000] or sorted(r["received"] for r in bank["rows"]) == [2000, 8000, 50000]
    assert bank["rows"][-1]["balance"] == 60000 and all("SLIP-9001" in r["reference"] for r in bank["rows"])

    reg = await _run(app_client, "accounts.receipt_register", **period)
    assert [r["receipt"] for r in reg["rows"]] == [f"RCPT-2026-{n:06d}" for n in range(1, 5)]
    assert reg["notes"][0].startswith("No gaps") and reg["totals"]["valid_amount"] == 70000
    # a reversed payment keeps its receipt, shown as cancelled
    entry = next(p for p in (await app_client.get(f"{FE}/accounts/students/{b}")).json()["payments"])
    rev = await app_client.post(f"{FE}/assignments/payments/{entry['id']}/reverse", json={"reason": "Cheque bounced, recorded as cash"})
    assert rev.status_code == 200, rev.text
    reg = await _run(app_client, "accounts.receipt_register", **period)
    assert len(reg["rows"]) == 4 and reg["totals"]["valid_amount"] == 60000
    assert next(r for r in reg["rows"] if r["receipt"] == "RCPT-2026-000004")["status"].startswith("Cancelled")
    after = await _run(app_client, "accounts.collections_by_fee_type", **period)
    assert after["totals"]["total"] == 60000

    ageing = await _run(app_client, "fees.receivables_ageing")
    assert "columns" in ageing
    conc = await _run(app_client, "fees.concessions_register", **period)
    assert conc["rows"] == []
