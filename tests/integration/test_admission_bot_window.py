"""The admission bot where visitors meet it: the sign-in page's chat button, the public link, and what they read."""
from __future__ import annotations

import pytest

from app.admission_bot.models import BotMenuItem
from tests.integration.test_admission_bot import CHAT, _live, _say

pytestmark = pytest.mark.asyncio


async def test_the_sign_in_page_shows_the_chat_button_only_when_the_bot_is_live_there(app_client, db_session):
    page = (await app_client.get("/")).text
    assert 'id="abc"' not in page and "admission-chat.js" not in page                # never set up: nothing extra
    s = await _live(db_session, show_on_signin=True, theme="whatsapp", look={"accent": "#aa3300", "launcher_text": "Admission 2027 open!"})
    page = (await app_client.get("/")).text
    assert 'id="abc"' in page and "abc-theme-whatsapp" in page and "Admission 2027 open!" in page
    assert 'data-accent="#aa3300"' in page and "/static/js/admission-chat.js" in page and 'data-channel="web"' in page
    s.show_on_signin = False
    await db_session.flush()
    assert 'id="abc"' not in (await app_client.get("/")).text
    s.show_on_signin, s.enabled = True, False                                           # the institute switched it off
    await db_session.flush()
    assert 'id="abc"' not in (await app_client.get("/")).text


async def test_the_public_link_is_a_full_page_chat_only_when_allowed(app_client, db_session):
    r = await app_client.get("/admissions-chat")
    assert r.status_code == 404 and "isn't open right now" in r.text
    s = await _live(db_session, public_link=True, theme="dark")
    r = await app_client.get("/admissions-chat")
    assert r.status_code == 200 and 'data-mode="page"' in r.text and 'data-channel="link"' in r.text and "abc-theme-dark" in r.text
    s.public_link = False
    await db_session.flush()
    assert (await app_client.get("/admissions-chat")).status_code == 404


async def test_many_visitors_can_start_a_chat_at_once(app_client, db_session, monkeypatch):
    """Signed-out visitors all send the same first message; the double-submit guard must not refuse the second one."""
    from app.core import duplicate_guard
    from app.core.config import settings

    seen: set[str] = set()

    async def fake_seen(key, window):                      # the guard's Redis memory, without needing Redis here
        hit = key in seen
        seen.add(key)
        return hit

    monkeypatch.setattr(settings, "duplicate_post_window_seconds", 5, raising=False)
    monkeypatch.setattr(duplicate_guard, "_already_seen", fake_seen)
    await _live(db_session)
    a = await app_client.post(CHAT, json={"session": None, "channel": "link"})
    b = await app_client.post(CHAT, json={"session": None, "channel": "link"})
    assert a.status_code == b.status_code == 200 and a.json()["session"] != b.json()["session"]


async def test_visitors_never_see_unfilled_blanks(app_client, db_session):
    await _live(db_session, office_phone="0992-383838")
    sid = (await _say(app_client, None))["session"]
    about = (await _say(app_client, sid, text="tell me about the institute"))["messages"][0]["text"]
    assert "[" not in about                       # "Principal: [name]" etc. are left out until the admin fills them in
    contact = (await _say(app_client, sid, text="contact number?"))["messages"][0]["text"]
    assert "Phone: 0992-383838" in contact and "Office hours" in contact and "[map link]" not in contact
    # a text answer that is nothing but blanks is not offered at all
    dates = next(i for i in (await db_session.execute(__import__("sqlalchemy").select(BotMenuItem))).scalars() if i.title.startswith("Admission dates"))
    dates.answer = "Admissions open: [date] to [date]."
    await db_session.flush()
    menu = (await _say(app_client, None))["messages"][0]["options"]
    assert "Admission dates and documents" not in menu and "Contact and location" in menu


async def test_the_admin_sees_where_the_bot_shows_and_which_answers_have_blanks(app_client, db_session, admin_user):
    from tests.integration.test_fees import _login_admin

    await _login_admin(app_client)
    body = (await app_client.get("/api/v1/admission-bot/admin/settings")).json()
    titles = {b["title"]: b["blanks"] for b in body["blanks"]}
    assert titles["About the institute"] == ["[address]", "[name]", "[year]"] and "[phone]" in titles["Contact and location"]
    await app_client.put("/api/v1/admission-bot/admin/settings", json={"office_phone": "0992-383838"})
    titles = {b["title"]: b["blanks"] for b in (await app_client.get("/api/v1/admission-bot/admin/settings")).json()["blanks"]}
    assert titles["Contact and location"] == ["[map link]"]                            # the phone fills [phone]
