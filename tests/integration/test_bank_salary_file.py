"""The bank salary file for a payroll month (Finance reports and the payroll month itself): a line per person with a
valid IBAN / account (No., code, name, title, bank, account, amount, reference); people with no account or an invalid
one are listed instead, never put in the file."""
from __future__ import annotations

import csv
import io
import uuid

import pytest
from sqlalchemy import update

from app.employees.models import Employee
from app.employees.schemas import iban_problem
from tests.integration.test_payroll import _approve, _as, _login_admin, _prepare, _team

pytestmark = pytest.mark.asyncio


def _iban(bank: str, account: str) -> str:
    body = bank + account
    rearranged = body + "PK00"
    check = 98 - int("".join(str(int(c, 36)) for c in rearranged)) % 97
    return f"PK{check:02d}{body}"


def test_iban_check():
    good = _iban("MEZN", "0001234567890123")
    assert iban_problem(good) is None and iban_problem("12345678") is None
    assert "check digits" in iban_problem(good[:-1] + str((int(good[-1]) + 1) % 10))
    assert iban_problem("") == "No IBAN or account number."


async def test_bank_salary_file(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    good = _iban("MEZN", "0001234567890123")
    await db_session.execute(update(Employee).where(Employee.id == uuid.UUID(team["a"]["id"])).values(bank_name="Meezan Bank", bank_account_title="AAA Account", bank_iban=good))
    # B's account was typed wrong (saved before the check existed): left out of the file and named
    await db_session.execute(update(Employee).where(Employee.id == uuid.UUID(team["b"]["id"])).values(bank_name="HBL", bank_iban=good[:-1] + str((int(good[-1]) + 1) % 10)))
    await db_session.commit()
    await _as(app_client, team, "officer")
    run = await _prepare(app_client)
    await _login_admin(app_client)
    await _approve(app_client, run["id"])

    r = (await app_client.get(f"/api/v1/finance-reports/salary-bank-sheet/{run['id']}")).json()
    assert r["to_bank"] == 1 and [l["iban"] for l in r["lines"]] == [good]
    line = r["lines"][0]
    assert line["no"] == 1 and line["account_title"] == "AAA Account" and line["reference"].startswith("Salary ") and line["reference"].endswith(line["employee_code"])
    assert [b["name"] for b in r["bad_account"]] and "check digits" in r["bad_account"][0]["problem"]
    f = await app_client.get(f"/api/v1/finance-reports/salary-bank-sheet/{run['id']}.csv")
    assert f.status_code == 200 and "attachment" in f.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(f.content.decode("utf-8-sig"))))
    assert rows[0] == ["No.", "Employee code", "Name", "Account title", "Bank", "IBAN / account", "Amount", "Reference"]
    assert len(rows) == 2 and rows[1][5] == good and float(rows[1][6]) == line["amount"]
