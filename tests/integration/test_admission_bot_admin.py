"""Admission bot, the institute's side: needs the right; settings, menu, form, public programs, applications, try-it."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.admission_bot import service
from app.admission_bot.models import BotApplication
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio
API = "/api/v1/admission-bot/admin"


async def test_needs_the_admission_bot_right(app_client):
    for url in ("/settings", "/menu", "/form", "/applications", "/callbacks", "/unanswered", "/chats"):
        assert (await app_client.get(API + url)).status_code == 401, url
    assert (await app_client.post(API + "/try", json={})).status_code == 401


async def test_settings_look_and_public_programs(app_client, db_session, admin_user):
    from app.programs.models import Program

    p = Program(code="BPH", name="BS Public Health", duration_years=4, total_semesters=8)
    db_session.add(p)
    await db_session.flush()
    await _login_admin(app_client)
    s = (await app_client.get(API + "/settings")).json()
    assert s["owner_enabled"] is False and s["live"] is False and s["theme"] == "classic"
    assert any(x["name"] == "BS Public Health" and x["public"] is False for x in s["programs"])
    r = await app_client.put(API + "/settings", json={"theme": "whatsapp", "accent": "#0f766e", "bot_name": "Ayesha", "office_phone": "0992-1",
                                                       "public_program_ids": [str(p.id)], "launcher_text": "Need help?"})
    assert r.status_code == 200, r.text
    s = r.json()
    assert (s["theme"], s["accent"], s["bot_name"], s["launcher_text"]) == ("whatsapp", "#0f766e", "Ayesha", "Need help?")
    assert next(x for x in s["programs"] if x["name"] == "BS Public Health")["public"] is True
    assert (await app_client.put(API + "/settings", json={"theme": "neon"})).status_code == 422
    assert (await app_client.put(API + "/settings", json={"accent": "red"})).status_code == 422
    # the public chat follows: theme and look
    st = await service.get_settings(db_session)
    st.owner_enabled = True
    await db_session.flush()
    cfg = (await app_client.get("/api/v1/admission-bot/config")).json()
    assert cfg["theme"] == "whatsapp" and cfg["look"]["accent"] == "#0f766e"


async def test_menu_add_edit_order_delete_and_try_it_follows(app_client, db_session, admin_user):
    await _login_admin(app_client)
    items = (await app_client.get(API + "/menu")).json()["items"]
    assert [i["title"] for i in items][:2] == ["About the institute", "Programs we offer"]          # starter menu
    r = await app_client.post(API + "/menu", json={"kind": "text", "title": "Hostel", "answer": "Separate hostels for boys and girls."})
    assert r.status_code == 201
    hid = r.json()["id"]
    assert (await app_client.post(API + "/menu", json={"kind": "link", "title": "Prospectus", "url": "javascript:alert(1)"})).status_code == 422
    ids = [hid] + [i["id"] for i in items]
    assert (await app_client.put(API + "/menu/order", json={"ids": ids})).json()["items"][0]["title"] == "Hostel"
    t = (await app_client.post(API + "/try", json={})).json()
    assert t["messages"][0]["options"][0] == "Hostel"
    t = (await app_client.post(API + "/try", json={"state": t["state"], "text": "1"})).json()
    assert "Separate hostels" in t["messages"][0]["text"]
    assert (await app_client.put(API + f"/menu/{hid}", json={"kind": "text", "title": "Hostels", "answer": "Yes.", "is_active": False})).status_code == 200
    assert "Hostels" not in (await app_client.post(API + "/try", json={})).json()["messages"][0]["options"]
    assert (await app_client.delete(API + f"/menu/{hid}")).status_code == 204


async def test_form_rules_and_custom_questions(app_client, db_session, admin_user):
    await _login_admin(app_client)
    fields = (await app_client.get(API + "/form")).json()["fields"]
    name = next(f for f in fields if f["key"] == "name")
    city = next(f for f in fields if f["key"] == "city")
    r = await app_client.put(API + f"/form/{name['id']}", json={**name, "rule": "off"})
    assert r.status_code == 422 and "always asked" in r.json()["error"]["message"]
    assert (await app_client.delete(API + f"/form/{city['id']}")).status_code == 422                  # standard: set Off instead
    assert (await app_client.put(API + f"/form/{city['id']}", json={**city, "rule": "off"})).json()["rule"] == "off"
    r = await app_client.post(API + "/form", json={"label": "Hostel needed", "prompt": "Do you need a hostel?", "type": "choice",
                                                    "rule": "required", "choices": ["Yes", "No"]})
    assert r.status_code == 201 and r.json()["key"] == "hostel_needed" and r.json()["custom"] is True
    assert (await app_client.post(API + "/form", json={"label": "Odd", "prompt": "Pick?", "type": "choice", "choices": ["Only one"]})).status_code == 422
    assert (await app_client.delete(API + f"/form/{r.json()['id']}")).status_code == 204


async def test_try_it_saves_nothing_and_applications_list(app_client, db_session, admin_user):
    await _login_admin(app_client)
    t = (await app_client.post(API + "/try", json={})).json()
    t = (await app_client.post(API + "/try", json={"state": t["state"], "text": "Is there a swimming pool?"})).json()
    assert "Unanswered" in t["notes"][0]
    assert (await app_client.get(API + "/unanswered")).json()["questions"] == []                       # really nothing saved

    db_session.add(BotApplication(ref="ADM-2026-0001", name="Ahmed Khan", phone="03001234567", program="BS Nursing",
                                  answers={"name": "Ahmed Khan", "phone": "03001234567", "guardian": "Khan Sahib"}, channel="web", status="NEW", notes=""))
    await db_session.flush()
    r = (await app_client.get(API + "/applications?q=ahmed")).json()
    assert r["counts"] == {"NEW": 1} and r["applications"][0]["ref"] == "ADM-2026-0001"
    assert {"label": "Father or guardian", "value": "Khan Sahib"} in r["applications"][0]["answers"]
    aid = r["applications"][0]["id"]
    assert (await app_client.patch(API + f"/applications/{aid}", json={"status": "CALLED", "notes": "Called on Monday"})).json()["status"] == "CALLED"
    assert (await app_client.patch(API + f"/applications/{aid}", json={"status": "MAYBE"})).status_code == 422
    row = (await db_session.execute(select(BotApplication))).scalar_one()
    await db_session.refresh(row)
    assert row.notes == "Called on Monday"


async def test_admin_page_and_menu_entry(app_client):
    html = (await app_client.get("/dashboard/admin/admission-bot")).text
    assert 'id="ab-try-log"' in html and "/static/js/admission-bot-admin.js" in html
    assert (await app_client.get("/static/js/admission-bot-admin.js")).status_code == 200
