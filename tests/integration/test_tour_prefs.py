"""Guided tours are remembered on the account (1.83): asked once, the same on every device, switchable any time."""
from __future__ import annotations

import pytest

from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio
T = "/api/v1/onboarding/tours"


async def test_tour_choice_and_seen_pages_are_kept_on_the_account(app_client, admin_user):
    await _login_admin(app_client)
    assert (await app_client.get(T)).json() == {"pref": None, "seen": []}                       # not asked yet
    assert (await app_client.post(T, json={"pref": "maybe"})).status_code == 422
    r = (await app_client.post(T, json={"pref": "on", "seen": "/dashboard/admin/fees"})).json()
    assert r == {"pref": "on", "seen": ["/dashboard/admin/fees"]}
    await app_client.post(T, json={"seen": "/dashboard/admin/fees"})                               # no duplicates
    await app_client.post(T, json={"seen": "not-a-page"})                                          # ignored
    await _login_admin(app_client)                                                                  # "another device": a new sign-in
    assert (await app_client.get(T)).json() == {"pref": "on", "seen": ["/dashboard/admin/fees"]}
    assert (await app_client.post(T, json={"pref": "off"})).json()["pref"] == "off"
    assert (await app_client.get(T)).json()["pref"] == "off"
