"""Security audit (Dec 2026): sessions end at once when a password changes, sign-in does not reveal which usernames
exist, password spraying from one address is stopped, stored files never resolve outside the storage folder, and the
public certificate check cannot be used to guess codes."""
from __future__ import annotations

import asyncio

import pytest

from app.core.config import settings
from tests.integration.test_fees import ADMIN

ADMIN_USERNAME, ADMIN_PASSWORD = ADMIN["username"], ADMIN["password"]

pytestmark = pytest.mark.asyncio


async def _login(client, username, password):
    r = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    return r


async def test_an_old_access_token_stops_working_when_the_password_changes(app_client, admin_user, monkeypatch):
    r = await _login(app_client, ADMIN_USERNAME, ADMIN_PASSWORD)
    assert r.status_code == 200, r.text
    old = r.json()["access_token"]
    app_client.cookies.clear()
    assert (await app_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old}"})).status_code == 200

    await asyncio.sleep(1.1)                                    # tokens carry whole seconds
    r = await _login(app_client, ADMIN_USERNAME, ADMIN_PASSWORD)
    ch = await app_client.post("/api/v1/auth/change-password", json={"current_password": ADMIN_PASSWORD, "new_password": "Brand-New-Pass-9876"})
    assert ch.status_code == 204, ch.text
    assert (await app_client.get("/api/v1/auth/me")).status_code == 200          # this browser got a fresh token and stays in
    app_client.cookies.clear()
    stolen = await app_client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old}"})
    assert stolen.status_code == 401 and "signed out" in stolen.text


async def test_sign_in_takes_the_same_work_for_unknown_usernames(app_client, admin_user, monkeypatch):
    from app.auth import service as auth_service

    calls = []
    real = auth_service.verify_password
    monkeypatch.setattr(auth_service, "verify_password", lambda p, h: calls.append(h) or real(p, h))
    r = await _login(app_client, "nobody-at-all-here", "whatever-1234")
    assert r.status_code == 401 and len(calls) == 1 and calls[0].startswith("$argon2")


async def test_many_usernames_from_one_address_are_stopped(app_client, admin_user, monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_failures_per_ip_per_hour", 3)
    for n in range(3):
        assert (await _login(app_client, f"guess-{n}", "wrong-password-1")).status_code == 401
    r = await _login(app_client, "guess-99", "wrong-password-1")
    assert r.status_code == 429 and "this network" in r.text


async def test_stored_files_never_resolve_outside_the_storage_folder(tmp_path, monkeypatch):
    from app.core.storage import get_file_path

    monkeypatch.setattr(settings, "storage_local_path", str(tmp_path / "store"))
    (tmp_path / "store" / "a").mkdir(parents=True)
    (tmp_path / "store" / "a" / "ok.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "secret.txt").write_text("x")
    assert get_file_path("a/ok.pdf") is not None
    assert get_file_path("../secret.txt") is None and get_file_path("a/../../secret.txt") is None
    assert get_file_path(str(tmp_path / "secret.txt")) is None                  # an absolute path is not a key either


async def test_the_public_certificate_check_stops_code_guessing(app_client, monkeypatch):
    from app.records import service as records_service

    monkeypatch.setattr(records_service, "VERIFY_MISSES_PER_HOUR", 2)
    for _ in range(2):
        assert (await app_client.get("/api/v1/records/verify/ZZZZZZZZZZ")).status_code == 404
    assert (await app_client.get("/api/v1/records/verify/ZZZZZZZZZZ")).status_code == 429
    assert (await app_client.get("/verify/ZZZZZZZZZZ")).status_code == 429
