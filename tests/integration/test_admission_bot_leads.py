"""Admission bot leads: the team is alerted, can keep notes and statuses, and can download everything to Excel."""
from __future__ import annotations

import io

import pytest
from sqlalchemy import select

from app.admission_bot import service
from app.admission_bot.models import BotApplication, BotCallback, BotFormField
from app.notifications.models import Notification
from tests.integration.test_admission_bot import _live, _say
from tests.integration.test_fees import _login_admin

pytestmark = pytest.mark.asyncio
API = "/api/v1/admission-bot/admin"


async def _apply(client, db, name: str, phone: str) -> str:
    sid = (await _say(client, None))["session"]
    await _say(client, sid, text="apply")
    for answer in (name, phone):
        r = await _say(client, sid, text=answer)
    r = await _say(client, sid, choice=1)                                             # "Send it"
    return (await db.execute(select(BotApplication.ref).where(BotApplication.name == name))).scalar_one()


async def _keep_name_and_phone(db):
    await service.ensure_starters(db)
    for f in (await db.execute(select(BotFormField))).scalars():
        f.rule = "required" if f.key in ("name", "phone") else "off"
    await db.flush()


async def test_the_team_is_alerted_once_and_not_flooded(app_client, db_session, admin_user):
    await _live(db_session)
    await _keep_name_and_phone(db_session)
    ref = await _apply(app_client, db_session, "Bilal Ahmed", "03001234567")
    mine = lambda: db_session.execute(select(Notification).where(Notification.user_id == admin_user.id).order_by(Notification.created_at))  # noqa: E731
    alerts = (await mine()).scalars().all()
    assert len(alerts) == 1
    a = alerts[0]
    assert a.title == f"New admission application {ref}" and "Bilal Ahmed applied" in a.message and "0300-1234567" in a.message
    assert a.link == "/dashboard/admin/admission-bot#apps"

    await _apply(app_client, db_session, "Second Person", "03007654321")             # the first alert is still unread
    assert len((await mine()).scalars().all()) == 1
    a.is_read = True
    await db_session.flush()
    await _apply(app_client, db_session, "Third Person", "03111111111")
    assert len((await mine()).scalars().all()) == 2

    sid = (await _say(app_client, None))["session"]                                   # a call-back is its own alert
    r = await _say(app_client, sid, text="call me")
    for body in ({"text": "Sara Ali"}, {"text": "0300 9876543"}):
        r = await _say(app_client, sid, **body)
    await _say(app_client, sid, choice=len(r["messages"][0]["options"]))
    calls = [n for n in (await mine()).scalars() if n.link.endswith("#calls")]
    assert len(calls) == 1 and "Sara Ali asked to be called" in calls[0].message


async def test_try_it_never_alerts_anyone(app_client, db_session, admin_user):
    await _live(db_session)
    await _keep_name_and_phone(db_session)
    await _login_admin(app_client)
    t = (await app_client.post(API + "/try", json={})).json()
    for body in ({"text": "apply"}, {"text": "Test Person"}, {"text": "03001234567"}, {"choice": 1}):
        t = (await app_client.post(API + "/try", json={"state": t["state"], **body})).json()
    assert (await db_session.execute(select(Notification))).first() is None


async def test_call_back_notes_and_the_excel_downloads(app_client, db_session, admin_user):
    from openpyxl import load_workbook

    db_session.add_all([BotApplication(ref="ADM-2026-0001", name="=HYPERLINK(\"http://x\")", phone="03001234567", program="BS Nursing",
                                       answers={"guardian": "Khan Sahib", "city": "Abbottabad"}, channel="link", status="CALLED", notes="Visits Monday"),
                        BotApplication(ref="ADM-2026-0002", name="Ali", phone="03110000000", program="BBA", answers={}, channel="web", status="NEW", notes=""),
                        BotCallback(name="Sara Ali", phone="03009876543", program="", channel="web", status="NEW", notes="")])
    await db_session.flush()
    await service.ensure_starters(db_session)
    await _login_admin(app_client)

    cb = (await app_client.get(API + "/callbacks")).json()["callbacks"][0]
    r = await app_client.patch(f"{API}/callbacks/{cb['id']}", json={"notes": "  Called, will visit Thursday  "})
    assert r.status_code == 200 and r.json()["notes"] == "Called, will visit Thursday" and r.json()["status"] == "NEW"
    r = await app_client.patch(f"{API}/callbacks/{cb['id']}", json={"status": "CONTACTED"})
    assert r.json()["status"] == "CONTACTED" and r.json()["notes"] == "Called, will visit Thursday"     # the note stays

    r = await app_client.get(API + "/applications/export.xlsx")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    ws = load_workbook(io.BytesIO(r.content)).active
    rows = list(ws.iter_rows(values_only=True))
    head = list(rows[0])
    assert head[:7] == ["Reference", "Received", "Name", "Phone", "Email", "CNIC / B-form", "Program"]
    assert head[-6:] == ["Status", "Processing fee", "Payment", "Notes", "From", "Campaign"]
    assert "Father or guardian" in head and "City" in head
    first = dict(zip(head, rows[2]))                                                  # newest first: ADM-0002, then ADM-0001
    assert first["Reference"] == "ADM-2026-0001" and first["Phone"] == "03001234567" and first["Status"] == "Called"
    assert first["Father or guardian"] == "Khan Sahib" and first["Notes"] == "Visits Monday" and first["From"] == "Public link"
    assert first["Name"].startswith("'=")                                             # never a live formula

    only_new = list(load_workbook(io.BytesIO((await app_client.get(API + "/applications/export.xlsx?status=NEW")).content)).active.iter_rows(values_only=True))
    assert len(only_new) == 2 and only_new[1][0] == "ADM-2026-0002"

    calls = list(load_workbook(io.BytesIO((await app_client.get(API + "/callbacks/export.xlsx")).content)).active.iter_rows(values_only=True))
    assert calls[0] == ("Received", "Name", "Phone", "Program", "Status", "Notes", "From")
    assert calls[1][1:6] == ("Sara Ali", "03009876543", None, "Contacted", "Called, will visit Thursday")


async def test_only_the_admissions_team_can_download(app_client, db_session):
    assert (await app_client.get(API + "/applications/export.xlsx")).status_code in (401, 403)
    assert (await app_client.get(API + "/callbacks/export.xlsx")).status_code in (401, 403)
