"""Admission bot end to end: off until the owner console allows it; the public chat; what it saves; nothing private."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.admission_bot import service
from app.admission_bot.models import BotApplication, BotCallback, BotMessage, BotSettings, BotUnanswered
from tests.integration.test_owner_console import TOKEN, _signed_in, console  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio
CHAT = "/api/v1/admission-bot/chat"


async def _live(db, **kw):
    s = await service.get_settings(db)
    s.owner_enabled = True
    for k, v in kw.items():
        setattr(s, k, v)
    await db.flush()
    return s


async def _say(client, session, **body):
    r = await client.post(CHAT, json={"session": session, **body})
    assert r.status_code == 200, r.text
    return r.json()


async def test_off_until_the_owner_console_allows_it(app_client, db_session):
    assert (await app_client.get("/api/v1/admission-bot/config")).json()["live"] is False
    r = await app_client.post(CHAT, json={"text": "hi"})
    assert r.status_code == 200 and r.json() == {"session": None, "live": False, "messages": []}
    await _live(db_session, enabled=False)                                   # owner yes, institute no
    assert (await app_client.post(CHAT, json={})).json()["live"] is False
    await _live(db_session, enabled=True)
    cfg = (await app_client.get("/api/v1/admission-bot/config")).json()
    assert cfg["live"] is True and cfg["show_on_signin"] is True and cfg["theme"] == "classic"


async def test_a_whole_conversation_saves_an_application_and_a_call_back(app_client, db_session):
    await _live(db_session)
    first = await _say(app_client, None)
    sid = first["session"]
    assert len(sid) >= 16 and "Apply for admission" in first["messages"][0]["options"]       # starter menu was made
    apply_no = first["messages"][0]["options"].index("Apply for admission") + 1

    r = await _say(app_client, sid, choice=apply_no)
    assert "quick questions" in r["messages"][0]["text"]
    for answer in ("Ahmed Khan", "Khan Sahib"):
        r = await _say(app_client, sid, text=answer)
    # the starter form's program question: no public programs yet, so any text is refused politely, then fix it
    assert "Which program" in r["messages"][0]["text"]
    s = await service.get_settings(db_session)
    assert s.public_program_ids == []
    r = await _say(app_client, sid, text="0")                                 # back to the menu at any time
    assert "Apply for admission" in r["messages"][0]["options"]

    cb_no = r["messages"][0]["options"].index("Ask the office to call me") + 1
    for body in ({"choice": cb_no}, {"text": "Sara Ali"}, {"text": "0300 9876543"}):
        r = await _say(app_client, sid, **body)
    r = await _say(app_client, sid, choice=len(r["messages"][0]["options"]))  # "Not sure yet"
    assert "Done, Sara!" in r["messages"][0]["text"]
    cb = (await db_session.execute(select(BotCallback))).scalar_one()
    assert (cb.name, cb.phone, cb.channel, cb.status) == ("Sara Ali", "0300 9876543", "web", "NEW")
    logged = (await db_session.execute(select(BotMessage))).scalars().all()
    assert any(m.text == "Sara Ali" and not m.from_bot for m in logged) and any(m.from_bot for m in logged)


async def test_application_gets_a_reference_number(app_client, db_session):
    from app.admission_bot.models import BotFormField

    await _live(db_session, after_submit="We call within 2 working days.")
    await service.ensure_starters(db_session)
    for f in (await db_session.execute(select(BotFormField))).scalars():       # keep just the name and phone
        f.rule = "required" if f.key in ("name", "phone") else "off"
    await db_session.flush()
    sid = (await _say(app_client, None))["session"]
    r = await _say(app_client, sid, text="apply")
    for answer in ("Bilal Ahmed", "03001234567"):
        r = await _say(app_client, sid, text=answer)
    assert "Please check your application" in r["messages"][0]["text"]
    r = await _say(app_client, sid, choice=1)
    text = r["messages"][0]["text"]
    app_row = (await db_session.execute(select(BotApplication))).scalar_one()
    assert app_row.ref.startswith("ADM-") and app_row.ref in text and "{ref}" not in text
    assert "We call within 2 working days." in text
    assert (app_row.name, app_row.phone, app_row.answers) == ("Bilal Ahmed", "03001234567", {"name": "Bilal Ahmed", "phone": "03001234567"})


async def test_programs_and_fees_come_from_the_portal(app_client, db_session):
    from datetime import date

    from app.fees.models import FeeStructure, FeeType
    from app.programs.models import Program

    p1 = Program(code="BPH", name="BS Public Health", duration_years=4, total_semesters=8)
    db_session.add_all([p1, Program(code="SPP", name="Secret Pilot Program", duration_years=2, total_semesters=4),
                        Program(code="OLD", name="Closed Program", duration_years=2, total_semesters=4, is_active=False)])
    ft = FeeType(code="TUI", name="Tuition")
    db_session.add(ft)
    await db_session.flush()
    for name, term, start in (("BSPH Tuition Fall 2026", "Fall 2026", date(2026, 9, 1)), ("BSPH Tuition Spring 2026", "Spring 2026", date(2026, 2, 1))):
        db_session.add(FeeStructure(fee_type_id=ft.id, name=name, term_label=term, total_amount=45000, installment_count=2, effective_from=start))
    await db_session.flush()
    s = await _live(db_session)
    sid = (await _say(app_client, None))["session"]
    text = (await _say(app_client, sid, text="which programs do you offer"))["messages"][0]["text"]
    assert "BS Public Health (4 years)" in text and "Secret Pilot Program" in text and "Closed Program" not in text   # all active, by default
    fees = (await _say(app_client, sid, text="fee kitni hai"))["messages"][0]["text"]
    assert "BSPH Tuition Fall 2026: Rs 45,000, in 2 instalments" in fees and "Spring 2026" not in fees              # the newest term

    s.look = {"programs_mode": "chosen", "fees_mode": "none"}
    s.public_program_ids = [str(p1.id)]
    await db_session.flush()
    text = (await _say(app_client, sid, text="which programs do you offer"))["messages"][0]["text"]
    assert "BS Public Health" in text and "Secret Pilot" not in text
    assert "please contact the admissions office" in (await _say(app_client, sid, text="fees?"))["messages"][0]["text"]


async def test_private_questions_and_unknown_ones(app_client, db_session):
    await _live(db_session)
    sid = (await _say(app_client, None))["session"]
    r = await _say(app_client, sid, text="what is 26021 attendance?")
    assert "keep every student's information private" in r["messages"][0]["text"]
    for _ in range(2):
        await _say(app_client, sid, text="Is there a cricket team?")
    row = (await db_session.execute(select(BotUnanswered))).scalar_one()
    assert row.question == "Is there a cricket team?" and row.times == 2


async def test_bad_input_is_refused(app_client, db_session):
    await _live(db_session)
    assert (await app_client.post(CHAT, json={"text": "x" * 501})).status_code == 422
    assert (await app_client.post(CHAT, json={"choice": 99})).status_code == 422
    assert (await app_client.post(CHAT, json={"channel": "whatsapp"})).status_code == 422   # not from the website
    r = await app_client.post(CHAT, json={"session": "../../etc", "text": "hi"})
    assert r.status_code == 422 or r.json()["session"] != "../../etc"


async def test_owner_console_switches_it_on_and_off(console, app_client, db_session):  # noqa: F811
    c = await _signed_in(console)
    r = await c.post("/api/institutes", json={"name": "Test College", "slug": "test", "url": "http://127.0.0.1:8001", "token": TOKEN})
    iid = r.json()["id"]
    r = await c.get(f"/api/institutes/{iid}/admission-bot")
    assert r.status_code == 200 and r.json()["enabled"] is False
    r = await c.put(f"/api/institutes/{iid}/admission-bot", json={"enabled": True})
    assert r.json()["enabled"] is True and r.json()["live"] is True
    assert (await app_client.get("/api/v1/admission-bot/config")).json()["live"] is True
    r = await c.put(f"/api/institutes/{iid}/admission-bot", json={"enabled": False})
    assert r.json()["live"] is False
    s = (await db_session.execute(select(BotSettings))).scalar_one()
    assert s.owner_enabled is False
    assert (await app_client.get("/internal/console/admission-bot")).status_code == 404      # needs the console's token
