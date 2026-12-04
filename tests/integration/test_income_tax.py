"""Income tax on salary (optional, Settings -> Payroll): off by default; by the slabs on basic + taxable allowances less
absence / late cuts, a twelfth of the year's tax, one-off pay at what it adds; a person can be not taxed or pay a fixed
amount; allowances can be tax-free; a manual tax deduction is flagged; a yearly certificate from paid payrolls."""
from __future__ import annotations

from datetime import date

import pytest

from app.core.config import settings
from app.payroll import rules
from tests.integration.test_payroll import PR, THIS, TODAY, _approve, _as, _login_admin, _prepare, _slip, _team

pytestmark = pytest.mark.asyncio


def _tax_line(detail):
    return [l for l in detail["deduction_lines"] if l["source"] == "TAX"]


def test_the_slabs():
    s = rules.DEFAULT_TAX_SLABS
    assert rules.yearly_tax(600_000, s) == 0 and rules.yearly_tax(1_200_000, s) == 6_000 and rules.yearly_tax(2_200_000, s) == 116_000
    assert rules.yearly_tax(8_000_000, s) == 1_424_000 + 350_000
    assert rules.monthly_tax(100_000, 0, s) == 500 and rules.monthly_tax(50_000, 0, s) == 0
    assert rules.monthly_tax(100_000, 50_000, s) == 500 + 5_500                              # the bonus at 11%, not x12
    assert rules.tax_year(date(2026, 12, 3)) == (date(2026, 7, 1), date(2027, 6, 30))


async def test_income_tax_on_payslips(app_client, admin_user, db_session, monkeypatch):
    team = await _team(app_client, db_session)                                              # a: basic 60,000; b: 30,000
    a, b = team["a"]["id"], team["b"]["id"]
    await _login_admin(app_client)
    assert (await app_client.post(f"{PR}/items", json={"employee_id": a, "kind": "ALLOWANCE", "name": "House rent", "value": 40000})).status_code == 201
    assert (await app_client.post(f"{PR}/items", json={"employee_id": a, "kind": "ALLOWANCE", "name": "Conveyance", "value": 10000, "tax_free": True})).status_code == 201
    over = (await app_client.get(f"{PR}/tax")).json()
    assert over["enabled"] is False and over["slabs"][1] == {"from_amount": 600000.0, "fixed_tax": 0.0, "rate": 1.0}

    # off: nothing deducted
    await _as(app_client, team, "officer")
    run = await _prepare(app_client)
    assert _tax_line((await app_client.get(f"{PR}/payslips/{_slip(run, team, 'a')['id']}")).json()) == []

    # on: a = 60,000 + 40,000 taxable (+ 10,000 tax-free) = 100,000 a month -> 500
    monkeypatch.setattr(settings, "payroll_income_tax", 1)
    run = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    lines = _tax_line((await app_client.get(f"{PR}/payslips/{_slip(run, team, 'a')['id']}")).json())
    assert [l["amount"] for l in lines] == [500.0] and "100,000 taxable" in lines[0]["label"]
    assert _tax_line((await app_client.get(f"{PR}/payslips/{_slip(run, team, 'b')['id']}")).json()) == []   # 30,000: below the tax-free band

    # a person set to a fixed amount, another not taxed; a manual tax deduction is flagged
    await _login_admin(app_client)
    assert (await app_client.put(f"{PR}/tax/employees/{b}", json={"mode": "FIXED"})).status_code == 422
    assert (await app_client.put(f"{PR}/tax/employees/{b}", json={"mode": "FIXED", "fixed": 750})).status_code == 200
    assert (await app_client.put(f"{PR}/tax/employees/{a}", json={"mode": "EXEMPT"})).status_code == 200
    assert {p["mode"] for p in (await app_client.get(f"{PR}/tax")).json()["people"]} == {"FIXED", "EXEMPT"}
    assert (await app_client.post(f"{PR}/items", json={"employee_id": a, "kind": "DEDUCTION", "name": "Income tax", "value": 1000})).status_code == 201
    await _as(app_client, team, "officer")
    run = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    assert _tax_line((await app_client.get(f"{PR}/payslips/{_slip(run, team, 'a')['id']}")).json()) == []
    assert [l["amount"] for l in _tax_line((await app_client.get(f"{PR}/payslips/{_slip(run, team, 'b')['id']}")).json())] == [750.0]
    assert run["double_tax"] == [_slip(run, team, "a")["employee_name"]]

    # slabs: edited, and checked
    await _login_admin(app_client)
    assert (await app_client.put(f"{PR}/tax/slabs", json={"slabs": [{"from_amount": 100, "fixed_tax": 0, "rate": 0}]})).status_code == 422
    saved = await app_client.put(f"{PR}/tax/slabs", json={"slabs": [{"from_amount": 0, "fixed_tax": 0, "rate": 0}, {"from_amount": 600000, "fixed_tax": 0, "rate": 5}]})
    assert saved.status_code == 200 and saved.json()["slabs"][1]["rate"] == 5.0
    assert (await app_client.put(f"{PR}/tax/employees/{b}", json={"mode": "AUTO"})).status_code == 200
    await _as(app_client, team, "officer")
    run = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    assert _tax_line((await app_client.get(f"{PR}/payslips/{_slip(run, team, 'b')['id']}")).json()) == []   # 360,000 a year: below 600,000

    # the certificate: from paid payrolls only
    await _login_admin(app_client)
    assert (await app_client.put(f"{PR}/tax/employees/{b}", json={"mode": "FIXED", "fixed": 750})).status_code == 200
    await _as(app_client, team, "officer")
    run = (await app_client.post(f"{PR}/runs/{run['id']}/recalculate")).json()
    await _login_admin(app_client)
    assert (await _approve(app_client, run["id"])).status_code == 200
    await _as(app_client, team, "officer")
    paid = await app_client.post(f"{PR}/runs/{run['id']}/pay", json={"payment_method": "CASH", "paid_date": str(TODAY)})
    assert paid.status_code == 200, paid.text
    year = rules.tax_year(THIS)[1].year
    cert = (await app_client.get(f"{PR}/tax/certificate/{b}", params={"year": year})).json()
    assert cert["total_tax"] == 750.0 and [m["tax"] for m in cert["months"]] == [750.0] and cert["total_gross"] > 0
    pdf = await app_client.get(f"{PR}/tax/certificate/{b}.pdf", params={"year": year})
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    await _as(app_client, team, "b")
    mine = await app_client.get(f"{PR}/me/tax-certificate.pdf", params={"year": year})
    assert mine.status_code == 200 and mine.content[:4] == b"%PDF"
