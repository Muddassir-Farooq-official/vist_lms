"""Documents in the owner console: invoices, quotations and receipts with qty x price, discount, tax, paid / part paid,
numbering shared with the subscription invoices, customers remembered, quotation -> invoice, payment -> receipt,
the logo (checked), and the printable page (no scripts)."""
from __future__ import annotations

import base64
from datetime import date, timedelta

import pytest

from console import billing, documents
from console.db import DB
from tests.integration.test_owner_console import _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64).decode()


def _doc(kind="INVOICE", **kw):
    return {"kind": kind, "customer": {"name": "Ali Traders", "phone": "0300-1111111"},
            "lines": [{"description": "Website design", "qty": "1", "unit_price": "50000"},
                      {"description": "Hosting (months)", "qty": "12", "unit_price": "1500"}], **kw}


def test_the_arithmetic(tmp_path):
    t = documents.totals({"lines": [{"qty": "2", "unit_price": "100.50"}, {"qty": "3", "unit_price": "10"}],
                          "discount_type": "PERCENT", "discount_value": "10", "tax_percent": "16", "paid": "100"})
    assert t == {"subtotal": "231.00", "discount": "23.10", "tax": "33.26", "total": "241.16", "paid": "100.00", "due": "141.16"}
    t = documents.totals({"lines": [{"qty": "1", "unit_price": "100"}], "discount_type": "AMOUNT", "discount_value": "500", "tax_percent": "0"})
    assert t["discount"] == "100.00" and t["total"] == "0.00"                                   # never below zero
    r = documents.totals({"kind": "RECEIPT", "lines": [{"qty": "1", "unit_price": "700"}]})
    assert r["paid"] == r["total"] == "700.00" and r["due"] == "0.00"


async def test_invoices_quotations_receipts(console):  # noqa: F811
    c = await _signed_in(console)
    db = console.state.db
    year = date.today().year
    billing.save_company(db, {"name": "Xalvo Technologies", "bank_details": "Meezan IBAN PK00", "prefix": "INV"})
    assert (await c.post("/api/documents", json=_doc(lines=[{"description": "", "qty": "1", "unit_price": "0"}]))).status_code == 422
    assert (await c.post("/api/documents", json=_doc(customer={"name": ""}))).status_code == 422
    assert (await c.post("/api/documents", json=_doc(discount_type="PERCENT", discount_value="120"))).status_code == 422
    r = await c.post("/api/documents", json=_doc(discount_type="AMOUNT", discount_value="8000", tax_label="GST", tax_percent="16",
                                                  until_on=str(date.today() + timedelta(days=15)), paid="20000"))
    assert r.status_code == 201, r.text
    inv = r.json()
    assert inv["number"] == f"INV-{year}-0001" and inv["totals"] == {"subtotal": "68000.00", "discount": "8000.00", "tax": "9600.00",
                                                                     "total": "69600.00", "paid": "20000.00", "due": "49600.00"}
    assert inv["state"] == "PART_PAID"
    # the numbers never clash with the subscription invoices in Billing
    db.run("""INSERT INTO institutes (name, slug, url, token, extra_modules, created_at, updated_at) VALUES ('X', 'x', 'http://x', 't', '[]', 'n', 'n')""")
    sub = billing.create_invoice(db, db.one("SELECT * FROM institutes"), lines=[{"description": "Sub", "amount": "1"}], due_on=date.today())
    assert db.one("SELECT number FROM invoices WHERE id = ?", sub)["number"] == f"INV-{year}-0002"
    inv2 = (await c.post("/api/documents", json=_doc())).json()
    assert inv2["number"] == f"INV-{year}-0003" and inv2["state"] == "UNPAID"
    # the customer is remembered once
    cs = (await c.get("/api/customers")).json()["items"]
    assert [x["name"] for x in cs] == ["Ali Traders"]

    # a payment: too much is refused; the rest makes it Paid, with a receipt
    assert (await c.post(f"/api/documents/{inv['id']}/payment", json={"amount": "60000", "received_on": str(date.today()), "method": "BANK"})).status_code == 422
    p = await c.post(f"/api/documents/{inv['id']}/payment", json={"amount": "49600", "received_on": str(date.today()), "method": "JAZZCASH",
                                                                  "reference": "TX9", "make_receipt": True})
    assert p.status_code == 200, p.text
    assert p.json()["invoice"]["state"] == "PAID" and p.json()["receipt"]["number"] == f"RCT-{year}-0001"
    rc = p.json()["receipt"]
    assert rc["totals"]["total"] == "49600.00" and rc["state"] == "RECEIVED"

    # a quotation becomes an invoice once
    q = (await c.post("/api/documents", json=_doc("QUOTATION", until_on=str(date.today() + timedelta(days=30))))).json()
    assert q["number"] == f"QUO-{year}-0001" and q["state"] == "OPEN"
    i = await c.post(f"/api/documents/{q['id']}/invoice")
    assert i.status_code == 201 and i.json()["number"] == f"INV-{year}-0004" and i.json()["totals"]["total"] == q["totals"]["total"]
    assert (await c.get(f"/api/documents/{q['id']}")).json()["state"] == "ACCEPTED"
    assert (await c.post(f"/api/documents/{q['id']}/invoice")).status_code == 422
    assert (await c.put(f"/api/documents/{q['id']}", json=_doc("QUOTATION"))).status_code == 422      # accepted: not editable

    # edit, copy, cancel, list and search
    e = await c.put(f"/api/documents/{inv2['id']}", json=_doc(notes="Thank you"))
    assert e.status_code == 200 and e.json()["notes"] == "Thank you"
    cp = (await c.post(f"/api/documents/{inv2['id']}/duplicate")).json()
    assert cp["number"] == f"INV-{year}-0005"
    assert (await c.post(f"/api/documents/{cp['id']}/cancel", json={"reason": "made twice"})).json()["state"] == "CANCELLED"
    lst = (await c.get("/api/documents", params={"kind": "INVOICE"})).json()["items"]
    assert len(lst) == 4 and all(x["kind"] == "INVOICE" for x in lst)
    assert [x["number"] for x in (await c.get("/api/documents", params={"q": "QUO-"})).json()["items"]] == [q["number"]]

    # the printable page: logo, totals, how to pay, no scripts, strict policy
    assert (await c.put("/api/billing/logo", json={"data_url": "data:image/svg+xml;base64,PHN2Zz4="})).status_code == 422
    assert (await c.put("/api/billing/logo", json={"data_url": "data:image/png;base64," + base64.b64encode(b"GIF89a").decode()})).status_code == 422
    assert (await c.put("/api/billing/logo", json={"data_url": PNG})).status_code == 200
    page = await c.get(f"/documents/{inv2['id']}/print")
    assert page.status_code == 200 and "<script" not in page.text and "default-src 'none'" in page.headers["content-security-policy"]
    assert 'class="logo"' in page.text and "INVOICE" in page.text and "Rs 68,000" in page.text and "How to pay" in page.text
    rp = (await c.get(f"/documents/{rc['id']}/print")).text
    assert "Received with thanks from <b>Ali Traders</b>" in rp and "JazzCash" in rp
    assert (await c.get("/documents")).status_code == 200


def test_the_logo_is_checked(tmp_path):
    db = DB(str(tmp_path / "c.db"))
    with pytest.raises(billing.BillingError):
        documents.set_logo(db, "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 400_000).decode())
    with pytest.raises(billing.BillingError):
        documents.set_logo(db, "javascript:alert(1)")
    assert documents.set_logo(db, PNG) == PNG and documents.company_with_logo(db)["logo"] == PNG
    assert documents.set_logo(db, None) is None and documents.company_with_logo(db)["logo"] is None
