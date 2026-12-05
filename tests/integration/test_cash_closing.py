"""Cashier day-close: the system's expected cash (what the cashier took in cash less what they paid out that day)
against what they counted; a short or excess needs a note and another person's sign-off."""
from __future__ import annotations

import pytest

from tests.integration.test_access_control import _person
from tests.integration.test_combined_payment import FE, _fee
from tests.integration.test_fees import _create_and_activate_student, _login, _login_admin
from tests.integration.test_refunds import _quiet as _quiet  # noqa: F401

pytestmark = pytest.mark.asyncio
CC = "/api/v1/cash-closings"


async def test_a_cashier_closes_the_day_and_an_administrator_signs_off(app_client, admin_user, db_session):
    a, _ = await _create_and_activate_student(app_client, cnic="78401-0000001-1")
    await _login_admin(app_client)
    await _fee(app_client, "TUI", "Tuition Fee", 20000)
    fid = (await app_client.get(f"{FE}/accounts/students/{a}")).json()["assignments"][0]["id"]
    acc = await _person(app_client, db_session, "CSH", "ACCOUNTS_OFFICER", "35202-8700001-1")
    await _login(app_client, acc["username"], acc["pw"])
    assert (await app_client.post(f"{FE}/assignments/{fid}/payments", json={"amount": 7000, "method": "CASH"})).status_code == 201
    assert (await app_client.post(f"{FE}/assignments/{fid}/payments", json={"amount": 3000, "method": "BANK_DEPOSIT", "reference": "DS-11"})).status_code == 201

    mine = (await app_client.get(f"{CC}/mine")).json()
    assert (mine["expected"], mine["cash_in"], mine["closing"]) == (7000, 7000, None)          # the bank deposit is not in the drawer
    short = await app_client.post(CC, json={"counted": 6500})
    assert short.status_code == 422 and "short by Rs. 500.00" in short.text
    done = await app_client.post(CC, json={"counted": 6500, "note": "Gave change twice, checking"})
    assert done.status_code == 201, done.text
    assert done.json()["difference"] == -500 and done.json()["status"] == "SUBMITTED"
    assert (await app_client.post(CC, json={"counted": 7000})).status_code == 422                     # once a day
    assert (await app_client.post(f"{CC}/{done.json()['id']}/accept", json={"note": "ok"})).status_code == 403   # not their own

    await _login_admin(app_client)
    listed = (await app_client.get(CC)).json()
    assert [(c["cashier"], c["difference"], c["changed_since"]) for c in listed] == [(listed[0]["cashier"], -500.0, False)]
    vague = await app_client.post(f"{CC}/{done.json()['id']}/accept", json={"note": ""})
    assert vague.status_code == 422
    ok = await app_client.post(f"{CC}/{done.json()['id']}/accept", json={"note": "Recovered from the cashier"})
    assert ok.status_code == 200 and ok.json()["status"] == "ACCEPTED"
