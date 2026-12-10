"""Activity records for an inspection: the daily reminders, the year summary (and CSV), the inspection PDF and ZIP."""
from __future__ import annotations

import io
import uuid
import zipfile
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.activities.models import Activity
from app.activities.reminders import daily_round
from app.core.clock import institute_now, institute_today
from app.core.config import settings
from app.notifications.models import Notification
from tests.integration.test_activities import API, _pdf, _png, _recorder, _type
from tests.integration.test_fees import _login, _login_admin
from tests.integration.test_purchasing import _quiet  # noqa: F401  (autouse)

pytestmark = pytest.mark.asyncio


def _ten_am():
    n = institute_now()
    return n.replace(hour=10, minute=0) if isinstance(n, datetime) else n


async def _titles(db, like):
    return [n.title for n in (await db.execute(select(Notification).where(Notification.title.like(like)))).scalars()]


async def test_reminders_go_once_to_coordinators_verifiers_and_approvers(app_client, admin_user, db_session, monkeypatch):
    monkeypatch.setattr(settings, "activity_remind_after_days", 3, raising=False)
    monkeypatch.setattr(settings, "activity_escalate_after_days", 7, raising=False)
    monkeypatch.setattr(settings, "activity_approval_reminder_days", 2, raising=False)
    await _login_admin(app_client)
    co = await _recorder(app_client, db_session, "ARM", "35202-8400411-1")
    seminar = await _type(app_client, "Seminar")
    today = institute_today()

    await _login(app_client, co["username"], co["pw"])
    # held 8 days ago with nothing attached -> coordinators and verifiers; held 4 days ago -> coordinators only; yesterday -> nobody yet
    ids = {}
    for name, ago in (("Old seminar", 8), ("Recent seminar", 4), ("Fresh seminar", 1)):
        r = await app_client.post(API, json={"title": name, "type_id": seminar["id"], "start_date": str(today - timedelta(days=ago)), "submit": True})
        assert r.status_code == 201 and r.json()["status"] == "HELD", r.text
        ids[name] = r.json()["id"]
    # proposed for tomorrow, nobody decided -> approvers
    r = await app_client.post(API, json={"title": "Career talk", "type_id": seminar["id"], "start_date": str(today + timedelta(days=1)), "submit": True})
    assert r.json()["status"] == "PROPOSED"

    early = _ten_am().replace(hour=7)
    assert await daily_round(db_session, now=early) == {"coordinators": 0, "verifiers": 0, "approvers": 0}     # not before 9
    sent = await daily_round(db_session, now=_ten_am())
    assert sent == {"coordinators": 2, "verifiers": 1, "approvers": 1}, sent
    missing = await _titles(db_session, "Evidence missing:%")
    assert set(missing) == {"Evidence missing: Old seminar", "Evidence missing: Recent seminar"}
    assert await _titles(db_session, "1 activity still missing evidence")
    assert await _titles(db_session, "Still waiting for approval: Career talk")
    before = len(await _titles(db_session, "%"))

    # a second run the same day (or the next) sends nothing again
    assert await daily_round(db_session, now=_ten_am()) == {"coordinators": 0, "verifiers": 0, "approvers": 0}
    assert len(await _titles(db_session, "%")) == before
    # switched off: nothing
    monkeypatch.setattr(settings, "activity_remind_after_days", 0, raising=False)
    a = await db_session.get(Activity, uuid.UUID(ids["Fresh seminar"]))
    a.end_date = a.start_date = today - timedelta(days=5)
    await db_session.flush()
    assert (await daily_round(db_session, now=_ten_am()))["coordinators"] == 0


async def test_year_summary_csv_and_the_inspection_pdf_and_zip(app_client, admin_user, db_session):
    await _login_admin(app_client)
    seminar = await _type(app_client, "Seminar")
    workshop = await _type(app_client, "Workshop")
    today = institute_today()
    year = today.year if today.month >= 7 else today.year - 1
    when = str(today - timedelta(days=1))

    r = await app_client.post(API, json={"title": "Hand hygiene seminar", "type_id": seminar["id"], "start_date": when, "department": "Nursing",
                                         "students_count": 120, "report": "Went well.", "about": "PPE and hand hygiene.", "submit": True})
    sid = r.json()["id"]
    for i in range(3):
        assert (await app_client.post(f"{API}/{sid}/photos", files={"file": (f"p{i}.png", _png((10 * i, 90, 200)), "image/png")},
                                      data={"caption": f"Session {i + 1}"})).status_code == 201
    assert (await app_client.post(f"{API}/{sid}/files", data={"kind": "NOTIFICATION"},
                                  files={"file": ("notice.pdf", _pdf(), "application/pdf")})).status_code == 201
    r = await app_client.post(API, json={"title": "First aid workshop", "type_id": workshop["id"], "start_date": when, "students_count": 40, "submit": True})
    assert r.json()["status"] == "HELD"
    await app_client.post(API, json={"title": "Still a draft", "type_id": seminar["id"], "start_date": when})        # not counted

    s = (await app_client.get(f"{API}/summary")).json()
    assert s["year"] == year and s["totals"]["activities"] == 2 and s["totals"]["held"] == 2 and s["totals"]["students"] == 160
    assert {r["type"]: r["activities"] for r in s["by_type"]} == {"Seminar": 1, "Workshop": 1}
    assert sum(m["activities"] for m in s["by_month"]) == 2 and len(s["by_month"]) == 12
    assert {d["department"] for d in s["by_department"]} == {"Nursing", "Whole institute"}
    csv = await app_client.get(f"{API}/summary", params={"year": year, "format": "csv"})
    assert csv.status_code == 200 and "text/csv" in csv.headers["content-type"] and "Hand" not in csv.text and "Seminar,1,1" in csv.text
    assert (await app_client.get(f"{API}/summary", params={"year": "20x6"})).status_code == 422

    pdf = await app_client.get(f"{API}/inspection.pdf", params={"year": year})
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF" and "attachment" in pdf.headers["content-disposition"]
    only = await app_client.get(f"{API}/inspection.pdf", params={"year": year, "type_id": seminar["id"], "photos": 0})
    assert only.status_code == 200 and len(only.content) < len(pdf.content)

    z = await app_client.get(f"{API}/inspection.zip", params={"year": year})
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert "activity-records.pdf" in names
    sem = [n for n in names if "Hand-hygiene-seminar" in n]
    assert len([n for n in sem if "/photo-" in n]) == 3 and any(n.endswith("notice.pdf") for n in sem), names
    assert "MISSING.txt" not in names

    # chosen activities only
    one = await app_client.get(f"{API}/inspection.zip", params={"ids": sid})
    assert {n.split("/")[0] for n in zipfile.ZipFile(io.BytesIO(one.content)).namelist() if "/" in n} == {n.split("/")[0] for n in sem}

    # someone without an activity right cannot have it
    await _login(app_client, *(await _plain(app_client, db_session)))
    assert (await app_client.get(f"{API}/inspection.pdf")).status_code == 403
    assert (await app_client.get(f"{API}/summary")).status_code == 403


async def _plain(client, db):
    from tests.integration.test_access_control import _person

    await _login_admin(client)
    p = await _person(client, db, "APL", "STAFF", "35202-8400511-1")
    return p["username"], p["pw"]
