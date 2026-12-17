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


async def test_whatsapp_style_is_first_with_a_call_button_and_the_admin_can_choose_classic(app_client, db_session, admin_user):
    from tests.integration.test_fees import _login_admin

    await _live(db_session, show_on_signin=True, office_phone="0992-383838")
    page = (await app_client.get("/")).text
    assert 'data-view="whatsapp"' in page and "abc-view-whatsapp" in page
    assert 'href="tel:0992383838"' in page and 'class="abc-file"' in page and 'capture="environment"' in page
    assert 'aria-disabled="true"' in page and "abc-sheet" in page                      # attach and camera start locked
    cfg = (await app_client.get("/api/v1/admission-bot/config")).json()
    assert cfg["view"] == "whatsapp" and cfg["office_tel"] == "0992383838"
    await _login_admin(app_client)
    r = await app_client.put("/api/v1/admission-bot/admin/settings", json={"view": "classic"})
    assert r.status_code == 200 and r.json()["view"] == "classic"
    assert (await app_client.put("/api/v1/admission-bot/admin/settings", json={"view": "neon"})).status_code == 422
    app_client.cookies.clear()
    page = (await app_client.get("/")).text
    assert 'data-view="classic"' in page


async def test_no_office_phone_means_no_call_button(app_client, db_session):
    await _live(db_session, show_on_signin=True, office_phone="")
    assert "abc-call" not in (await app_client.get("/")).text


async def test_the_whole_form_sent_from_the_sheet_saves_an_application(app_client, db_session):
    from sqlalchemy import select

    from app.admission_bot import service
    from app.admission_bot.models import BotApplication, BotFormField

    await _live(db_session)
    await service.ensure_starters(db_session)
    for f in (await db_session.execute(select(BotFormField))).scalars():       # just the name and phone
        f.rule = "required" if f.key in ("name", "phone") else "off"
    await db_session.flush()
    sid = (await _say(app_client, None, forms=True))["session"]
    r = await _say(app_client, sid, text="apply", forms=True)
    form = r["messages"][-1]["form"]
    assert form and [f["key"] for f in form["fields"]] == ["name", "phone"] and form["fields"][1]["type"] == "phone"
    r = await _say(app_client, sid, form={"name": "Bilal", "phone": "123"}, forms=True)
    bad = {f["key"]: f["error"] for f in r["messages"][-1]["form"]["fields"]}
    assert bad["phone"] and not bad["name"]
    r = await _say(app_client, sid, form={"name": "bilal ahmed", "phone": "03001234567"}, forms=True)
    assert "Phone" in r["messages"][-1]["text"] and r["messages"][-1]["options"][0] == "Yes, submit my application"
    r = await _say(app_client, sid, choice=1, forms=True)
    a = (await db_session.execute(select(BotApplication))).scalar_one()
    assert (a.name, a.phone) == ("Bilal Ahmed", "0300-1234567") and a.ref in r["messages"][0]["text"]


async def test_a_form_too_big_is_refused(app_client, db_session):
    await _live(db_session)
    r = await app_client.post(CHAT, json={"form": {str(i): "x" for i in range(60)}})
    assert r.status_code == 422


async def test_the_chat_button_is_a_round_icon_with_a_greeting(app_client, db_session):
    await _live(db_session, show_on_signin=True)
    page = (await app_client.get("/")).text
    assert 'class="abc-launcher"' in page and 'class="abc-badge"' in page and 'class="abc-greet" hidden' in page
    assert "Open the admissions chat" in page                     # the round button still has a name for screen readers


async def test_easy_mode_can_be_the_first_style_and_the_menu_is_shorter(app_client, db_session, admin_user):
    from tests.integration.test_fees import _login_admin

    await _live(db_session, show_on_signin=True)
    page = (await app_client.get("/")).text
    assert 'data-view="easy"' in page and 'class="abc-pad"' in page and 'class="abc-lang"' in page   # Easy mode is in every window
    await _login_admin(app_client)
    assert (await app_client.put("/api/v1/admission-bot/admin/settings", json={"view": "easy"})).json()["view"] == "easy"
    app_client.cookies.clear()
    assert "abc-view-easy" in (await app_client.get("/")).text
    first = await _say(app_client, None)
    m = first["messages"][0]
    assert len(m["options"]) > 4 and m["more"] == 3                                   # first 3, the rest under "More options"
    last = await _say(app_client, first["session"], choice=len(m["options"]))            # a choice from the list still works
    assert last["messages"]


async def test_whatsapp_number_setting_tracker_and_button(app_client, db_session, admin_user):
    from sqlalchemy import select

    from app.admission_bot import service
    from app.admission_bot.models import BotFormField
    from tests.integration.test_fees import _login_admin

    await _live(db_session, show_on_signin=True)
    await _login_admin(app_client)
    API = "/api/v1/admission-bot/admin/settings"
    assert (await app_client.put(API, json={"whatsapp": "12345"})).status_code == 422
    r = await app_client.put(API, json={"whatsapp": "0300-1112233"})
    assert r.status_code == 200 and r.json()["whatsapp"] == "0300-1112233"
    app_client.cookies.clear()
    page = (await app_client.get("/")).text
    assert 'data-wa="923001112233"' in page and "abc-wa-item" in page
    assert (await app_client.get("/api/v1/admission-bot/config")).json()["whatsapp"] == "923001112233"
    # a submitted application comes with where it is up to, and the text for WhatsApp
    await service.ensure_starters(db_session)
    for f in (await db_session.execute(select(BotFormField))).scalars():
        f.rule = "required" if f.key in ("name", "phone") else "off"
    await db_session.flush()
    sid = (await _say(app_client, None, forms=True))["session"]
    await _say(app_client, sid, text="apply", forms=True)
    await _say(app_client, sid, form={"name": "Sara Khan", "phone": "03001234567"}, forms=True)
    r = await _say(app_client, sid, choice=1, forms=True)
    last = r["messages"][-1]
    assert last["track"][0] == {"label": "Application sent", "state": "done", "note": last["track"][0]["note"]}
    assert last["track"][-1]["label"] == "Admitted" and [s["state"] for s in last["track"]].count("now") == 1
    assert "Sara Khan" in last["wa_text"] and "ADM-" in last["wa_text"]


async def test_no_whatsapp_number_no_button(app_client, db_session):
    await _live(db_session, show_on_signin=True)
    page = (await app_client.get("/")).text
    assert 'data-wa=""' in page and "abc-wa-item" not in page


def test_whatsapp_numbers_are_turned_into_link_form():
    from app.admission_bot.service import whatsapp_digits, whatsapp_shown

    assert whatsapp_digits("0300-1112233") == whatsapp_digits("+92 300 1112233") == whatsapp_digits("0092 300 1112233") == "923001112233"
    assert whatsapp_digits("0992-383838") == "" and whatsapp_digits("") == ""
    assert whatsapp_shown("923001112233") == "0300-1112233"


async def test_the_tracker_follows_fee_and_decisions(db_session):
    from app.admission_bot import applicant
    from app.admission_bot.models import BotApplication

    await _live(db_session)
    a = BotApplication(ref="ADM-T-1", name="Ali", phone="0300-1234567", program="X", answers={}, channel="web", status="NEW", notes="",
                       fee_due=1500, payment_status="SUBMITTED")
    db_session.add(a)
    await db_session.flush()
    steps = {s["label"]: s for s in await applicant.tracker(db_session, a, {})}
    assert steps["Processing fee"]["state"] == "now" and steps["Processing fee"]["note"] == "being checked"
    a.payment_status = "REJECTED"
    steps = {s["label"]: s for s in await applicant.tracker(db_session, a, {})}
    assert steps["Processing fee"]["state"] == "fail"
    a.payment_status, a.status = "PAID", "NOT_ADMITTED"
    steps = await applicant.tracker(db_session, a, {})
    assert [s["state"] for s in steps] == ["done", "done", "todo", "fail"] and "not admitted" in steps[-1]["note"]
    a.status = "ADMITTED"
    assert (await applicant.tracker(db_session, a, {}))[-1]["state"] == "done"


async def test_drop_off_report_counts_each_step_and_where_the_form_stopped(app_client, db_session, admin_user):
    from datetime import datetime, timezone

    from app.admission_bot import service
    from app.admission_bot.models import BotApplication, BotConversation
    from tests.integration.test_fees import _login_admin

    await _live(db_session)
    await service.ensure_starters(db_session)
    now = datetime.now(timezone.utc)

    def conv(i, turns, state):
        return BotConversation(token=f"t{i}", channel="web", state=state, last_at=now, turns=turns)
    rows = [conv(1, 1, {}), conv(2, 3, {"mode": None}), conv(3, 4, {"mode": "apply", "step": 0, "draft": {}}),
            conv(4, 5, {"mode": "apply_form", "draft": {}}), conv(5, 9, {"mode": "confirm", "draft": {"name": "A"}}), conv(6, 12, {})]
    db_session.add_all(rows)
    await db_session.flush()
    db_session.add(BotApplication(ref="ADM-R-1", name="Done", phone="0300-1234567", program="X", answers={}, channel="web", status="NEW",
                                  notes="", conversation_id=rows[5].id))
    await db_session.flush()
    await _login_admin(app_client)
    r = await app_client.get("/api/v1/admission-bot/admin/report")
    assert r.status_code == 200
    d = r.json()
    counts = {s["label"]: s["count"] for s in d["steps"]}
    assert counts["Opened the chat"] == 6 and counts["Asked or tapped something"] == 5
    assert counts["Started the application form"] == 4 and counts["Answered every question"] == 2 and counts["Sent the application"] == 1
    assert d["steps"][d["biggest"]]["label"] == "Answered every question"         # 4 -> 2, the biggest loss
    stopped = {x["label"]: x["count"] for x in d["stopped_at"]}
    assert stopped["The form sheet (opened, not sent)"] == 1 and sum(stopped.values()) == 2
    x = await app_client.get("/api/v1/admission-bot/admin/report/export.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert (await app_client.get("/api/v1/admission-bot/admin/report?from=2026-12-20&to=2026-12-01")).status_code == 422
    assert (await app_client.get("/api/v1/admission-bot/admin/report?from=2024-01-01&to=2026-12-01")).status_code == 422


async def test_form_cards_style_can_be_chosen(app_client, db_session, admin_user):
    from tests.integration.test_fees import _login_admin

    await _live(db_session, show_on_signin=True)
    await _login_admin(app_client)
    assert (await app_client.put("/api/v1/admission-bot/admin/settings", json={"view": "cards"})).json()["view"] == "cards"
    app_client.cookies.clear()
    page = (await app_client.get("/")).text
    assert "abc-view-cards" in page and 'data-view="cards"' in page and 'class="abc-progress"' in page
