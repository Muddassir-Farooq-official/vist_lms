"""Owner console: one message to many institutes (all, by plan, chosen) and taken down everywhere; and the institute's
own "your portal was updated" notice to its administrators, once per version."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.banners.models import TopBanner
from app.core import releases as rel
from app.core.whats_new import whats_new_round
from app.notifications.models import Notification
from tests.integration.test_console_business import _add
from tests.integration.test_owner_console import _signed_in, console  # noqa: F401  (fixture)

pytestmark = pytest.mark.asyncio


async def _bars(db, text):
    return (await db.execute(select(TopBanner).where(TopBanner.message == text))).scalars().all()


async def test_message_to_many_institutes_and_taken_down_everywhere(console, app_client, admin_user, db_session):  # noqa: F811
    c = await _signed_in(console)
    a = await _add(c, "bca")
    b = await _add(c, "bcb")                     # both are the same test portal
    db = console.state.db
    db.run("UPDATE institutes SET plan_code = 'basic' WHERE id = ?", a)

    text = "The portal will be down for maintenance tonight from 11 PM to 11:30 PM."
    r = await c.post("/api/broadcasts", json={"who": "ALL", "message": text, "audience": "EVERYONE", "days": 2})
    assert r.status_code == 201, r.text
    assert [x["ok"] for x in r.json()["results"]] == [True, True]
    assert len(await _bars(db_session, text)) == 2
    assert (await db_session.execute(select(Notification).where(Notification.message == text))).scalars().first() is not None

    only = await c.post("/api/broadcasts", json={"who": "PLANS", "plans": ["basic"], "message": "Basic plan: new reports are ready.", "audience": "ADMINS"})
    assert [x["name"] for x in only.json()["results"]] == ["Bca College"]
    none = await c.post("/api/broadcasts", json={"who": "CHOSEN", "institute_ids": [], "message": "Nobody.", "audience": "ADMINS"})
    assert none.status_code == 422

    st = (await c.get("/api/broadcasts")).json()
    assert len(st["broadcasts"]) == 2 and any(p["code"] == "basic" and p["institutes"] == 1 for p in st["plans"])
    down = (await c.post(f"/api/broadcasts/{r.json()['id']}/remove")).json()
    assert down["removed_at"] and all(x["removed"] for x in down["results"])
    db_session.expire_all()
    assert all(not x.is_active for x in await _bars(db_session, text))
    assert (await c.get("/notices")).status_code == 200


async def test_admins_are_told_once_after_an_update(app_client, admin_user, db_session, monkeypatch):
    monkeypatch.setattr(rel, "current_version", lambda: "9.0.1")
    monkeypatch.setattr(rel, "releases", lambda: [
        {"version": "9.0.1", "title": "Faster fee screens", "summary": "Fees open twice as fast.", "changes": [{"kind": "improved", "text": "x"}]},
        {"version": "9.0.0", "title": "Hostel", "summary": "", "changes": [{"kind": "new", "text": "y"}, {"kind": "new", "text": "z"}]},
        {"version": "8.9.9", "title": "Old", "summary": "", "changes": []}])
    assert await whats_new_round(db_session) == 0                    # the first time only remembers the version
    assert await whats_new_round(db_session) == 0
    monkeypatch.setattr(rel, "current_version", lambda: "9.0.2")
    monkeypatch.setattr(rel, "releases", lambda: [
        {"version": "9.0.2", "title": "Hostel fees", "summary": "Hostel fees on the challan.", "changes": [{"kind": "new", "text": "a"}, {"kind": "fixed", "text": "b"}]},
        {"version": "9.0.1", "title": "Faster fee screens", "summary": "", "changes": []}])
    assert await whats_new_round(db_session) >= 1
    n = (await db_session.execute(select(Notification).where(Notification.user_id == admin_user.id,
                                                             Notification.title.like("Your portal was updated to v9.0.2%")))).scalars().all()
    assert len(n) == 1 and n[0].title.endswith("Hostel fees") and "2 changes" in n[0].message and n[0].link == "/health#whats-new"
    assert await whats_new_round(db_session) == 0                    # once per version
