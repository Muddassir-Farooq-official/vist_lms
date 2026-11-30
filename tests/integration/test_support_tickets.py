"""Support tickets: an institute's administrator reports a problem (with a pasted screenshot); the owner console picks it
up, alerts the owner, the owner answers; the administrators are notified and see the answer; replies go back and forth;
only administrators can report; the screenshot is checked."""
from __future__ import annotations

import base64

import pytest

from console import alerts, support
from tests.integration.test_fees import _login_admin
from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 40).decode()


async def test_a_ticket_from_report_to_answer(console, app_client, admin_user, monkeypatch):  # noqa: F811
    sent = []

    async def fake_send_all(db, subject, body):
        sent.append(subject)
        return []
    monkeypatch.setattr(alerts, "send_all", fake_send_all)
    await _login_admin(app_client)
    assert (await app_client.get("/dashboard/admin/support")).status_code == 200
    bad = await app_client.post("/api/v1/support/tickets", json={"subject": "Fee receipt", "message": "It does not print",
                                                                 "screenshot": "data:image/png;base64," + base64.b64encode(b"GIF89a").decode()})
    assert bad.status_code == 422
    r = await app_client.post("/api/v1/support/tickets", json={"subject": "Fee receipt does not print", "message": "Pressing Print shows nothing.",
                                                               "page": "/dashboard/admin/fees", "browser": "Chrome", "screenshot": PNG})
    assert r.status_code == 201, r.text
    t = r.json()
    assert t["number"] == 1 and t["status"] == "OPEN" and t["has_screenshot"]

    c = await _signed_in(console)
    reg = await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})
    assert reg.status_code == 201
    db = console.state.db
    news = await support.sync_all(db)
    assert news == ["New ticket #1 from Test College: Fee receipt does not print"]
    assert await support.sync_all(db) == []                                    # nothing new the second time
    lst = (await c.get("/api/support")).json()
    assert lst["waiting"] == 1 and lst["items"][0]["has_screenshot"] and "screenshot" not in lst["items"][0]
    one = (await c.get(f"/api/support/{lst['items'][0]['id']}")).json()
    assert one["screenshot"] == PNG and one["page"] == "/dashboard/admin/fees"
    assert (await c.get("/support")).status_code == 200

    # the owner answers: the institute's admins are notified and see it
    a = await c.post(f"/api/support/{one['id']}/reply", json={"text": "Fixed: please reload the page."})
    assert a.status_code == 200 and a.json()["status"] == "ANSWERED"
    notes = (await app_client.get("/api/v1/notifications/me")).json()
    assert any(n["title"] == "Support ticket #1 answered" for n in notes)
    mine = (await app_client.get(f"/api/v1/support/tickets/{t['id']}")).json()
    assert mine["status"] == "ANSWERED" and mine["messages"][-1]["from"] == "provider"

    # the admin adds to it: the console alerts the owner again
    assert (await app_client.post(f"/api/v1/support/tickets/{t['id']}/reply", json={"text": "Still blank on Firefox."})).status_code == 200
    news = await support.sync_all(db)
    assert len(news) == 1 and "Still blank on Firefox" in news[0]
    # the round alerts the owner for it (send_all)
    assert (await app_client.post(f"/api/v1/support/tickets/{t['id']}/close", json={})).json()["status"] == "CLOSED"
    await alerts.round_once(db)
    assert (await c.get("/api/support", params={"refresh": True, "open_only": True})).json()["items"] == []


async def test_only_administrators_report(app_client, db_session, seeded_roles):
    from app.auth.models import User, UserRole
    from app.auth.permissions import Roles
    from app.core.security import hash_password

    assert (await app_client.get("/api/v1/support/tickets")).status_code == 401
    user = User(username="teacher1", password_hash=hash_password("TeachPass123!"), must_change_password=False)
    db_session.add(user)
    await db_session.flush()
    db_session.add(UserRole(user_id=user.id, role_id=seeded_roles[Roles.TEACHER].id))
    await db_session.commit()
    await app_client.post("/api/v1/auth/login", json={"username": "teacher1", "password": "TeachPass123!"})
    assert (await app_client.get("/api/v1/support/tickets")).status_code == 403
    assert (await app_client.post("/api/v1/support/tickets", json={"subject": "x y z", "message": "a b c"})).status_code == 403
