"""Committees 1.89: regular meetings made from a rule, "I will come", photos kept with a meeting, reminders on the three
days before (9 AM / 1 PM / 5 PM to those who have not confirmed) and one on the day, and finding staff by name or code."""
from __future__ import annotations

import io
from datetime import date, datetime, time, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.committees.models import CommitteeMeeting
from app.committees.regular import _dates_in_month, remind_meetings
from app.core.clock import institute_today
from app.employees.models import Employee
from app.notifications.models import Notification
from tests.integration.test_announcements import _first_login, _staff
from tests.integration.test_attendance_and_grading import _login, _login_admin
from tests.integration.test_committees import C, _ok, _quiet  # noqa: F401

pytestmark = pytest.mark.asyncio
PK = timezone(timedelta(hours=5))


def _jpeg() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 80, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def test_the_rule_gives_the_right_days():
    s = {"weeks": [1, 3], "weekday": "THURSDAY"}
    assert _dates_in_month(2027, 1, s) == [date(2027, 1, 7), date(2027, 1, 21)]
    assert _dates_in_month(2027, 1, {"weeks": [-1], "weekday": "FRIDAY"}) == [date(2027, 1, 29)]


async def test_regular_meetings_confirmations_photos_and_reminders(app_client, admin_user, db_session):
    await _login_admin(app_client)
    people = {}
    for i, code in enumerate(("RCH", "RSE", "RMB")):
        people[code] = await _staff(app_client, db_session, code, "TEACHER", f"35202-94200{i:02d}-1")
    emps = {e.first_name: e for e in (await db_session.execute(select(Employee).where(Employee.first_name.in_(list(people))))).scalars()}

    # find by name or by employee code
    by_code = (await app_client.get(f"{C}/people", params={"q": emps["RMB"].employee_code})).json()
    assert [p["name"] for p in by_code] == [f"{emps['RMB'].first_name} {emps['RMB'].last_name}"]
    assert any(p["employee_code"] == emps["RCH"].employee_code for p in (await app_client.get(f"{C}/people", params={"q": "rch"})).json())

    members = [{"user_id": str(emps["RCH"].user_id), "role": "CHAIR"}, {"user_id": str(emps["RSE"].user_id), "role": "SECRETARY"},
               {"user_id": str(emps["RMB"].user_id)}]
    com = (await _ok(await app_client.post(C, json={"name": "Discipline Committee", "members": members}), 201))["id"]

    # twice a month: the 1st and 3rd Thursday at 11:00 -- meetings for the next 3 months appear
    s = await _ok(await app_client.put(f"{C}/{com}/schedule", json={"weeks": [1, 3], "weekday": "thursday", "time": "11:00", "place": "Board room"}))
    assert s["schedule_text"] == "1st & 3rd Thursday of every month, 11:00 AM, Board room"
    assert 5 <= len(s["meetings"]) <= 8
    assert all(m["held_on"] >= str(institute_today()) for m in s["meetings"])
    again = await _ok(await app_client.put(f"{C}/{com}/schedule", json={"weeks": [3, 1], "weekday": "THURSDAY", "time": "11:00", "place": "Board room"}))
    assert len(again["meetings"]) == len(s["meetings"])                                                 # never twice
    first = s["meetings"][0]["id"]

    # a member sees them, ticks "I will come"
    pw = {k: await _first_login(app_client, u, p) for k, (u, p) in people.items()}
    await _login(app_client, people["RMB"][0], pw["RMB"])
    up = (await app_client.get(f"{C}/meetings/upcoming")).json()
    assert up and up[0]["committee"] == "Discipline Committee" and up[0]["regular"] and up[0]["start_time"] == "11:00 AM"
    await _ok(await app_client.post(f"{C}/meetings/{first}/confirm", json={"coming": True}))
    detail = (await app_client.get(f"{C}/meetings/{first}")).json()
    assert detail["i_am_coming"] and len(detail["coming"]) == 1 and len(detail["not_confirmed"]) == 2
    assert (await app_client.post(f"{C}/meetings/{first}/photos", files={"file": ("p.jpg", _jpeg(), "image/jpeg")})).status_code == 403   # members cannot

    # the secretary keeps a photo; members can see it
    await _login(app_client, people["RSE"][0], pw["RSE"])
    ph = await _ok(await app_client.post(f"{C}/meetings/{first}/photos", files={"file": ("p.jpg", _jpeg(), "image/jpeg")}, data={"caption": "Members present"}), 201)
    await _login(app_client, people["RMB"][0], pw["RMB"])
    pic = await app_client.get(f"{C}/photos/{ph['id']}")
    assert pic.status_code == 200 and pic.headers["content-type"] == "image/jpeg"

    # reminders: move the first meeting 2 days ahead; 9 AM -> the two who did not confirm; again at 9 AM -> nothing new;
    # 1 PM -> again; on the day -> everyone, once
    m = await db_session.get(CommitteeMeeting, first)
    m.held_on = institute_today() + timedelta(days=2)
    await db_session.commit()
    day = datetime.combine(institute_today(), time(9, 5), tzinfo=PK)
    assert await remind_meetings(db_session, now=day) == 2
    assert await remind_meetings(db_session, now=day + timedelta(minutes=30)) == 0
    assert await remind_meetings(db_session, now=day.replace(hour=13)) == 2
    on_day = datetime.combine(m.held_on, time(8, 10), tzinfo=PK)
    assert await remind_meetings(db_session, now=on_day) == 3
    assert await remind_meetings(db_session, now=on_day.replace(hour=13)) == 0
    await db_session.commit()
    n = (await db_session.execute(select(func.count()).select_from(Notification).where(
        Notification.user_id == emps["RMB"].user_id, Notification.title.like("Discipline Committee: meeting%")))).scalar_one()
    assert n == 1                                                                               # the one who confirmed: only on the day

    # stop: future regular meetings nobody started on go (the one with a confirmation and a photo stays)
    await _login_admin(app_client)
    await _ok(await app_client.delete(f"{C}/{com}/schedule"))
    left = (await db_session.execute(select(CommitteeMeeting).where(CommitteeMeeting.committee_id == com))).scalars().all()
    assert [str(x.id) for x in left] == [first]
