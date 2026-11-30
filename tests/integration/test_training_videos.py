"""Training videos: the owner adds unlisted YouTube links in the console; they reach the institute; its administrators
see all and choose which roles see each one (those people are notified); a teacher then sees exactly theirs; the
institute's choices survive the console sending the list again; removed videos disappear."""
from __future__ import annotations

import pytest

from console import videos
from tests.integration.test_fees import _login_admin
from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio


def test_youtube_links():
    for u in ("https://youtu.be/dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10", "https://youtube.com/shorts/dQw4w9WgXcQ",
              "https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"):
        assert videos.youtube_id(u) == "dQw4w9WgXcQ"
    for bad in ("https://vimeo.com/123", "javascript:alert(1)", ""):
        with pytest.raises(videos.VideoError):
            videos.youtube_id(bad)


async def test_videos_from_console_to_the_right_people(console, app_client, admin_user, db_session, seeded_roles):  # noqa: F811
    from app.auth.models import User, UserRole
    from app.auth.permissions import Roles
    from app.core.security import hash_password

    c = await _signed_in(console)
    assert (await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})).status_code == 201
    assert (await c.post("/api/videos", json={"title": "Bad", "url": "https://vimeo.com/1"})).status_code == 422
    a = await c.post("/api/videos", json={"title": "How to collect a fee", "url": "https://youtu.be/dQw4w9WgXcQ", "description": "Accounts"})
    assert a.status_code == 201 and a.json()["sent_to"] == 1, a.text
    b = (await c.post("/api/videos", json={"title": "Marking attendance", "url": "https://youtu.be/aaaaaaaaaaa"})).json()
    assert (await c.get("/videos")).status_code == 200

    await _login_admin(app_client)
    m = (await app_client.get("/api/v1/videos/manage")).json()
    assert [v["title"] for v in m["items"]] == ["How to collect a fee", "Marking attendance"] and "ADMIN" not in [r["code"] for r in m["roles"]]
    assert len((await app_client.get("/api/v1/videos")).json()["items"]) == 2                       # admins see all
    vid = b["video"]["id"]
    teacher = User(username="teacher1", password_hash=hash_password("TeachPass123!"), must_change_password=False)
    db_session.add(teacher)
    await db_session.flush()
    db_session.add(UserRole(user_id=teacher.id, role_id=seeded_roles[Roles.TEACHER].id))
    await db_session.commit()
    s = await app_client.put(f"/api/v1/videos/{vid}/audience", json={"roles": ["TEACHER", "NOT_A_ROLE", "ADMIN"]})
    assert s.status_code == 200 and s.json()["roles"] == ["TEACHER"] and s.json()["told"] == 1
    assert (await app_client.get("/dashboard/admin/videos")).status_code == 200

    # the console sends the list again (a title changed): the institute's choice is kept
    await c.put(f"/api/videos/{vid}", json={"title": "Marking attendance (new)", "url": "https://youtu.be/aaaaaaaaaaa"})
    await app_client.post("/api/v1/auth/logout")
    await app_client.post("/api/v1/auth/login", json={"username": "teacher1", "password": "TeachPass123!"})
    mine = (await app_client.get("/api/v1/videos")).json()["items"]
    assert [v["title"] for v in mine] == ["Marking attendance (new)"]
    assert (await app_client.put(f"/api/v1/videos/{vid}/audience", json={"roles": []})).status_code == 403
    page = await app_client.get("/dashboard/videos")
    assert page.status_code == 200 and "youtube-nocookie.com" in page.headers["content-security-policy"]
    notes = (await app_client.get("/api/v1/notifications/me")).json()
    assert any(n["title"] == "New training video" for n in notes)
    # deleted in the console: gone at the institute
    assert (await c.delete(f"/api/videos/{vid}")).status_code == 200
    assert (await app_client.get("/api/v1/videos")).json()["items"] == []
