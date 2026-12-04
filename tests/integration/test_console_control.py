"""The owner console's control over an institute, end to end against the real institute app: administrators and a new
admin password (with a fresh code), sign-ins and activity, messages (top bar + notification), the complete backup
package (prepare, unlock with a code, download streamed through the console), server requests (restart / off / on /
errors), the Server page; and the institute's own panel no longer has Backups or Server health."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from console import auth, control
from tests.integration.test_fees import ADMIN, _login_admin
from tests.integration.test_owner_console import SECRET, TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


async def _linked(c):
    r = await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _code(app) -> str:
    app.state.db.put("totp_last_step", 0)            # the sign-in in _signed_in used the next step: allow a fresh one
    return auth.code_now(SECRET)


async def test_backups_and_server_health_are_gone_from_the_institute(app_client, admin_user):
    await _login_admin(app_client)
    for url in ("/dashboard/admin/backups", "/dashboard/admin/server-health"):
        r = await app_client.get(url, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/dashboard/admin"
    assert (await app_client.get("/api/v1/backups/status")).status_code == 404
    assert (await app_client.get("/api/v1/server-health")).status_code == 404
    page = (await app_client.get("/dashboard/admin")).text
    assert 'data-nav="backups"' not in page and 'data-nav="server-health"' not in page
    st = await app_client.get("/api/v1/system/status")
    assert st.status_code == 200 and "backup" not in st.json()                                # the status box no longer shows backups


async def test_a_new_admin_password_from_the_console(console, app_client, admin_user):  # noqa: F811
    c = await _signed_in(console)
    iid = await _linked(c)
    admins = (await c.get(f"/api/institutes/{iid}/admins")).json()["admins"]
    assert ADMIN["username"] in [a["username"] for a in admins]
    body = {"username": ADMIN["username"], "password": "NewOwnerSet#2026", "password2": "NewOwnerSet#2026", "end_sessions": True}
    assert (await c.put(f"/api/institutes/{iid}/admin-password", json={**body, "code": "000000"})).status_code == 422
    assert (await c.put(f"/api/institutes/{iid}/admin-password", json={**body, "password2": "other-pass-123", "code": _code(console)})).status_code == 422
    r = await c.put(f"/api/institutes/{iid}/admin-password", json={**body, "code": _code(console)})
    assert r.status_code == 200, r.text
    again = await c.put(f"/api/institutes/{iid}/admin-password", json={**body, "code": auth.code_now(SECRET)})
    assert again.status_code == 422 and "already used" in again.json()["detail"]               # a code works once
    bad = await c.put(f"/api/institutes/{iid}/admin-password", json={**body, "username": "nobody", "code": _code(console)})
    assert bad.status_code == 502 or bad.status_code == 422
    # the institute: the old password no longer works, the new one does; it is in the activity log
    assert (await app_client.post("/api/v1/auth/login", json={"username": ADMIN["username"], "password": ADMIN["password"]})).status_code == 401
    ok = await app_client.post("/api/v1/auth/login", json={"username": ADMIN["username"], "password": "NewOwnerSet#2026"})
    assert ok.status_code == 200 and ok.json()["must_change_password"] is False
    act = (await c.get(f"/api/institutes/{iid}/activity")).json()
    assert any(a["action"] == "auth.password_set_by_owner" and a["who"] == "owner console" for a in act["activity"])
    assert act["counts"]["failed_24h"] >= 1 and any(s["username"] == ADMIN["username"] and not s["ok"] for s in act["sign_ins"])
    hist = (await c.get(f"/api/institutes/{iid}")).json()["history"]
    assert any(h["action"] == "admin.password" for h in hist)


async def test_the_console_resets_an_administrators_code_app(console, app_client, admin_user, db_session, monkeypatch):  # noqa: F811
    """Lost phone / deleted the entry in Google Authenticator: the owner switches the code app off; the password stays,
    and the next sign-in shows the QR code set-up again."""
    from app.auth import two_factor as tf
    from app.core import secretbox

    admin_user.totp_secret_enc = secretbox.seal(tf.new_secret())
    from datetime import datetime as _dt, timezone as _tz

    admin_user.totp_enabled_at = _dt.now(_tz.utc)
    await db_session.commit()
    c = await _signed_in(console)
    iid = await _linked(c)
    assert next(a for a in (await c.get(f"/api/institutes/{iid}/admins")).json()["admins"] if a["username"] == ADMIN["username"])["two_step"] is True
    assert (await c.post(f"/api/institutes/{iid}/admin-two-step-reset", json={"username": ADMIN["username"], "code": "000000"})).status_code == 422
    r = await c.post(f"/api/institutes/{iid}/admin-two-step-reset", json={"username": ADMIN["username"], "code": _code(console)})
    assert r.status_code == 200 and r.json()["was_on"] is True, r.text
    assert next(a for a in (await c.get(f"/api/institutes/{iid}/admins")).json()["admins"] if a["username"] == ADMIN["username"])["two_step"] is False
    bad = await c.post(f"/api/institutes/{iid}/admin-two-step-reset", json={"username": "nobody", "code": _code(console)})
    assert bad.status_code in (422, 502)
    # the same password signs in, and two-step sign-in starts its set-up again (QR code)
    from app.core.config import settings

    monkeypatch.setattr(settings, "two_factor_required_for_admins", 1)
    first = await app_client.post("/api/v1/auth/login", json=ADMIN)
    assert first.status_code == 200 and first.json()["two_factor"] == "setup", first.text
    act = (await c.get(f"/api/institutes/{iid}/activity")).json()
    assert any(a["action"] == "auth.two_factor_reset_by_owner" and a["who"] == "owner console" for a in act["activity"])
    assert any(h["action"] == "admin.two_step_reset" for h in (await c.get(f"/api/institutes/{iid}")).json()["history"])


async def test_an_institute_on_an_older_version_is_not_reported_as_a_wrong_key(console, app_client, admin_user):  # noqa: F811
    """The institute answers 404 to a wrong key and to an address it does not have yet. With the right key (its status
    answers), the console says its server is on an older version and how to update it, not "refused the key"."""
    from console import service

    inst = {"url": "http://lms", "token": TOKEN}
    with pytest.raises(service.InstituteError, match="does not have this yet"):
        await service.call(inst, "POST", "/internal/console/no-such-feature", {})
    with pytest.raises(service.InstituteError, match="refused the key"):
        await service.call({**inst, "token": "wrong-key"}, "POST", "/internal/console/no-such-feature", {})


async def test_messages_reach_the_institute(console, app_client, admin_user):  # noqa: F811
    c = await _signed_in(console)
    iid = await _linked(c)
    r = await c.post(f"/api/institutes/{iid}/messages", json={"message": "Maintenance tonight 11 PM.", "audience": "ADMINS", "days": 1})
    assert r.status_code == 201 and r.json()["told"] >= 1, r.text
    await _login_admin(app_client)
    mine = (await app_client.get("/api/v1/banners/mine")).json()
    bars = mine if isinstance(mine, list) else mine.get("items", mine.get("banners", []))
    assert any("Maintenance tonight" in b["message"] for b in bars)
    notes = (await app_client.get("/api/v1/notifications/me")).json()
    assert any(n["title"] == "Message from your portal provider" for n in notes)
    msgs = (await c.get(f"/api/institutes/{iid}/messages")).json()["messages"]
    assert msgs[0]["showing"] and msgs[0]["audience"] == "ADMINS"
    assert (await c.delete(f"/api/institutes/{iid}/messages/{msgs[0]['id']}")).status_code == 200
    assert not (await c.get(f"/api/institutes/{iid}/messages")).json()["messages"][0]["showing"]
    assert (await c.delete(f"/api/institutes/{iid}/messages/{uuid.uuid4()}")).status_code == 502   # not the console's: refused


async def test_the_complete_package(console, app_client, admin_user, db_session, tmp_path, monkeypatch):  # noqa: F811
    from app.backups import router as backups_router
    from app.backups.models import ServerJob

    c = await _signed_in(console)
    iid = await _linked(c)
    assert (await c.get(f"/api/institutes/{iid}/package")).json()["package"] is None
    r = await c.post(f"/api/institutes/{iid}/package")
    assert r.status_code == 200 and not r.json()["already"], r.text
    assert (await c.post(f"/api/institutes/{iid}/package")).json()["already"]                    # once at a time
    p = (await c.get(f"/api/institutes/{iid}/package")).json()["package"]
    assert p["status"] == "PENDING" and not p["ready"]
    assert (await c.post(f"/api/institutes/{iid}/package/unlock", json={"code": _code(console)})).status_code == 422   # not ready
    # the server's helper (sites.sh jobs, EXPORT_FULL) made the ZIP
    monkeypatch.setattr(backups_router, "exports_dir", lambda: tmp_path)
    (tmp_path / "test-complete.zip").write_bytes(b"PK\x03\x04" + b"x" * 5000)
    job = await db_session.get(ServerJob, uuid.UUID(p["id"]))
    job.status, job.file_name, job.file_bytes = "DONE", "test-complete.zip", 5004
    job.expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    await db_session.commit()
    p = (await c.get(f"/api/institutes/{iid}/package")).json()["package"]
    assert p["ready"] and p["file_name"] == "test-complete.zip"
    assert (await c.post(f"/api/institutes/{iid}/package/unlock", json={"code": "123456"})).status_code == 422
    u = await c.post(f"/api/institutes/{iid}/package/unlock", json={"code": _code(console)})
    assert u.status_code == 200, u.text
    dl = await c.get(u.json()["url"])
    assert dl.status_code == 200 and dl.content.startswith(b"PK") and len(dl.content) == 5004
    assert "test-complete.zip" in dl.headers["content-disposition"]
    assert (await c.get(u.json()["url"])).status_code == 404                                      # a link works once
    assert (await c.get("/downloads/nonsense")).status_code == 404
    hist = (await c.get(f"/api/institutes/{iid}")).json()["history"]
    assert {"package.asked", "package.downloaded"} <= {h["action"] for h in hist}


async def test_server_requests_and_the_server_page(console, tmp_path, monkeypatch):  # noqa: F811
    d = tmp_path / "rollout"
    for sub in ("requests", "done", "logs"):
        (d / sub).mkdir(parents=True)
    monkeypatch.setenv("CONSOLE_ROLLOUT_DIR", str(d))
    c = await _signed_in(console)
    iid = await _linked(c)
    assert (await c.post(f"/api/institutes/{iid}/server-action", json={"action": "restart"})).status_code == 422     # not confirmed
    assert (await c.post(f"/api/institutes/{iid}/server-action", json={"action": "restart", "confirm": "test"})).status_code == 200
    assert (await c.post(f"/api/institutes/{iid}/server-action", json={"action": "logs"})).status_code == 200
    assert (await c.post(f"/api/institutes/{iid}/server-action", json={"action": "rm -rf"})).status_code == 422
    reqs = sorted(p.read_text() for p in (d / "requests").glob("*.req"))
    assert any("ACTION=restart\nNAME=test\n" in r for r in reqs) and any("ACTION=logs\nNAME=test\n" in r for r in reqs)
    assert (await c.get(f"/api/institutes/{iid}/logs")).json()["taken"] is False
    (d / "logs" / "test.txt").write_text("# test: warnings and errors\n2026-11-29 ERROR boom\n")
    lg = (await c.get(f"/api/institutes/{iid}/logs")).json()
    assert lg["taken"] and lg["lines"] == 1 and "boom" in lg["text"]
    # Vertex cannot be switched off from the console
    v = await c.post("/api/institutes", json={"name": "Vertex", "slug": "vertex", "url": "http://127.0.0.1:8000", "token": TOKEN})
    assert v.status_code == 201
    assert (await c.post(f"/api/institutes/{v.json()['id']}/server-action", json={"action": "off", "confirm": "vertex"})).status_code == 422
    # the Server page: from the institutes' last reports
    assert (await c.get("/server")).status_code == 200
    s = (await c.get("/api/server")).json()
    assert "ready" in s


def test_a_code_is_fresh_and_used_once(tmp_path):
    from console.db import DB

    db = DB(str(tmp_path / "c.db"))
    with pytest.raises(control.ControlError):
        control.check_code(db, SECRET, "000000")
    control.check_code(db, SECRET, auth.code_now(SECRET))
    with pytest.raises(control.ControlError):
        control.check_code(db, SECRET, auth.code_now(SECRET))
    t = control.new_ticket(1, "job")
    assert control.use_ticket(t) == {"inst": 1, "job": "job", "exp": pytest.approx(time.time() + control.TICKET_SECONDS, abs=5)}
    assert control.use_ticket(t) is None

