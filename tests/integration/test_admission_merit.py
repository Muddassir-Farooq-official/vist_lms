"""After applying: booking the entry test and interview in the chat (roll number slip), results, merit lists with
quotas, accepting a seat, reminder emails, and offers that run out."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.admission_bot import reminders, service
from app.admission_bot.models import BotApplication, BotConversation, BotOffer
from app.notifications.email_models import EmailOutbox
from tests.integration.test_admission_bot import _live
from tests.integration.test_admission_portal import CODES, _mail, _programs, pick, say  # noqa: F401 - the fixture

pytestmark = pytest.mark.asyncio
API = "/api/v1/admission-bot/admin"
SOON = (date.today() + timedelta(days=5)).isoformat()


async def _setup(db, bsn, **extra):
    s = await _live(db)
    s.admission = {"on": True, "fee": 1000, "deadline": (date.today() + timedelta(days=30)).isoformat(),
                   "accounts": {"jazzcash": {"number": "0300-1112223", "title": "Vertex"}},
                   "programs": {str(bsn.id): {"min_matric": 50, "min_inter": 50, "w_matric": 10, "w_inter": 40, "w_test": 50, "seats": 3,
                                              "quotas": [{"key": "sports", "name": "Sports", "seats": 1}]}},
                   "documents": [{"key": "photo", "label": "Passport-size photo", "required": True}],
                   "tests": {"on": True, "roll_prefix": "BSN27-", "slots": [
                       {"id": "t1", "kind": "test", "day": SOON, "time": "09:00", "venue": "Main hall", "capacity": 1, "programs": []},
                       {"id": "t2", "kind": "test", "day": SOON, "time": "14:00", "venue": "Main hall", "capacity": 10, "programs": []},
                       {"id": "i1", "kind": "interview", "day": SOON, "time": "11:00", "venue": "Principal's office", "capacity": 10, "programs": []}]},
                   "offer_days": 3, **extra}
    await service.ensure_starters(db)
    await service.ensure_portal_items(db)
    await db.flush()
    return s


def _app(n, name, inter, matric, *, quota="", paid=True, email=None, **kw):
    return BotApplication(ref=f"ADM-2026-{n:04d}", name=name, phone="0300-1234567", program="BS Nursing (4 years)", answers={"guardian": "Father"},
                          channel="link", status="NEW", notes="", email=email or f"a{n}@example.com", email_verified=True, fee_due=1000,
                          payment_status="PAID" if paid else "DUE", matric_pct=matric, inter_pct=inter, quota=quota, **kw)


async def _open_status(client, ref):
    r = await say(client, None)
    sid = r["session"]
    r = await say(client, sid, choice=pick(r, "Check my application"))
    r = await say(client, sid, text=ref)
    r = await say(client, sid, text=CODES[-1][1])
    return sid, r


async def test_book_test_and_interview_in_the_chat_with_a_roll_number_slip(app_client, db_session, admin_user):
    from tests.integration.test_fees import _login_admin

    bsn, _ = await _programs(db_session)
    await _setup(db_session, bsn)
    first, unpaid = _app(1, "Ali Raza", 80, 85), _app(2, "Bilal", 70, 75, paid=False)
    db_session.add_all([first, unpaid])
    await db_session.flush()

    sid, r = await _open_status(app_client, unpaid.ref)
    assert "Entry test: you can book it once your fee is confirmed" in r["messages"][0]["text"]
    assert "Book my entry test" not in r["messages"][0]["options"]

    sid, r = await _open_status(app_client, first.ref)
    assert "Entry test: choose your time below" in r["messages"][0]["text"]
    r = await say(app_client, sid, choice=pick(r, "Book my entry test"))
    assert any("9:00 AM, Main hall (1 left)" in o for o in r["messages"][0]["options"])
    r = await say(app_client, sid, choice=pick(r, "9:00 AM"))
    m = r["messages"][0]
    assert m["text"].startswith("Booked ✓ Your entry test:") and "Roll number: BSN27-0001" in m["text"]
    slip = next(u for u in m["urls"] if u)
    pdf = await app_client.get(slip)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    await db_session.refresh(first)
    assert first.test_slot == "t1" and first.roll_no == "BSN27-0001"
    subjects = [e.subject for e in (await db_session.execute(select(EmailOutbox).where(EmailOutbox.to_email == first.email))).scalars()]
    assert any(s.startswith("Your entry test:") for s in subjects)

    # the 9 AM slot (capacity 1) is now full for everyone else
    unpaid.payment_status = "PAID"
    await db_session.flush()
    sid2, r = await _open_status(app_client, unpaid.ref)
    r = await say(app_client, sid2, choice=pick(r, "Book my entry test"))
    assert not any("9:00 AM" in o for o in r["messages"][0]["options"]) and any("2:00 PM" in o for o in r["messages"][0]["options"])

    # results by the office; then the interview can be booked
    await _login_admin(app_client)
    ex = (await app_client.get(API + "/exams")).json()
    assert ex["slots"][0]["booked"] == 1 and ex["slots"][0]["people"][0]["roll_no"] == "BSN27-0001"
    bad = await app_client.put(API + "/exams/results", json={"results": [{"id": str(first.id), "kind": "test", "score": "abc"}]})
    assert bad.status_code == 422
    r = await app_client.put(API + "/exams/results", json={"results": [{"id": str(first.id), "kind": "test", "score": "72/100"}]})
    assert r.json()["changed"] == 1
    await db_session.refresh(first)
    assert first.test_score == 72.0
    sid, r = await _open_status(app_client, first.ref)
    assert "(result 72%)" in r["messages"][0]["text"]
    r = await say(app_client, sid, choice=pick(r, "Book my interview"))
    r = await say(app_client, sid, choice=pick(r, "11:00 AM"))
    assert "Your interview:" in r["messages"][0]["text"] and "Roll number: BSN27-0001" in r["messages"][0]["text"]     # same roll number


async def test_merit_list_with_quota_accepting_and_expiry(app_client, db_session, admin_user):
    from tests.integration.test_fees import _login_admin

    bsn, _ = await _programs(db_session)
    await _setup(db_session, bsn)
    # 3 seats: 2 open merit + 1 sports
    people = [_app(1, "Top", 90, 90, test_score=90, test_slot="t2", interview_slot="i1", interview_result="PASS"),
              _app(2, "Second", 85, 85, test_score=80, test_slot="t2", interview_slot="i1", interview_result="PASS"),
              _app(3, "Third", 80, 80, test_score=78, test_slot="t2", interview_slot="i1", interview_result="PASS"),
              _app(4, "Sportsman", 70, 70, quota="sports", test_score=60, test_slot="t2", interview_slot="i1", interview_result="PASS"),
              _app(5, "Failed interview", 95, 95, test_score=95, test_slot="t2", interview_slot="i1", interview_result="FAIL"),
              _app(6, "No test yet", 95, 95),
              _app(7, "Below minimum", 45, 90, test_score=90, test_slot="t2", interview_slot="i1", interview_result="PASS")]
    db_session.add_all(people)
    await db_session.flush()
    await _login_admin(app_client)
    v = (await app_client.get(API + "/merit", params={"program": "BS Nursing (4 years)"})).json()
    assert v["plan"] == {"": 2, "sports": 1} and v["candidates"] == 4
    assert [(x["name"], x["quota"]) for x in v["next"]] == [("Top", ""), ("Second", ""), ("Sportsman", "sports")]
    assert v["waiting"] == {"did not pass the interview": 1, "no test result yet": 1, "below the minimum marks": 1}
    assert (await app_client.post(API + "/merit", json={"program": "BS Nursing (4 years)", "accept_by": "2000-01-01"})).status_code == 422
    accept_by = (date.today() + timedelta(days=3)).isoformat()
    r = await app_client.post(API + "/merit", json={"program": "BS Nursing (4 years)", "accept_by": accept_by})
    assert r.json() == {**r.json(), "number": 1, "offers": 3}
    mails = [e.subject for e in (await db_session.execute(select(EmailOutbox).where(EmailOutbox.to_email == "a1@example.com"))).scalars()]
    assert any(s.startswith("Congratulations! You're on the merit list") for s in mails)

    # Top accepts in the chat; Second declines
    sid, r = await _open_status(app_client, "ADM-2026-0001")
    assert "You're on merit list 1 (open merit, position 1)" in r["messages"][0]["text"]
    r = await say(app_client, sid, choice=pick(r, "Accept my seat"))
    r = await say(app_client, sid, choice=pick(r, "Yes, accept my seat"))
    assert "Congratulations" in r["messages"][0]["text"]
    await db_session.refresh(people[0])
    assert people[0].status == "ADMITTED"
    sid, r = await _open_status(app_client, "ADM-2026-0002")
    r = await say(app_client, sid, choice=pick(r, "Decline the seat"))
    r = await say(app_client, sid, choice=pick(r, "Yes, decline"))
    assert "declined" in r["messages"][0]["text"]

    # the 2nd list fills only the seat Second gave back, with the next in merit; nobody is offered twice
    v = (await app_client.get(API + "/merit", params={"program": "BS Nursing (4 years)"})).json()
    assert v["taken"] == {"": 1, "sports": 1} and [x["name"] for x in v["next"]] == ["Third"]
    assert v["lists"][0]["counts"] == {"OFFERED": 1, "ACCEPTED": 1, "DECLINED": 1, "EXPIRED": 0}

    # Sportsman never answers: after the date the offer runs out, and the sports seat is free again
    await reminders.run(db_session, now=datetime.now(timezone.utc) + timedelta(days=5), force=True)
    o = (await db_session.execute(select(BotOffer).where(BotOffer.application_id == people[3].id))).scalar_one()
    assert o.status == "EXPIRED"
    v = (await app_client.get(API + "/merit", params={"program": "BS Nursing (4 years)"})).json()
    assert v["taken"] == {"": 1} and [x["name"] for x in v["next"]] == ["Third"]       # no one else claims sports: that seat goes to open merit
    assert (await app_client.post(API + "/merit", json={"program": "BS Nursing (4 years)", "accept_by": accept_by})).json()["number"] == 2


async def test_reminder_emails_go_once(app_client, db_session):
    bsn, _ = await _programs(db_session)
    s = await _setup(db_session, bsn)
    import app.notifications.email_service as es

    class Cfg:
        ready = True

    async def fake(db, fresh=False):
        return Cfg()
    es_load = es.load_config
    es.load_config = fake
    try:
        old = datetime.now(timezone.utc) - timedelta(days=2)
        a = _app(9, "Late Payer", 80, 80, paid=False)
        db_session.add(a)
        await db_session.flush()
        a.created_at = old
        conv = BotConversation(token="web:x" * 3, channel="web", last_at=old, turns=3, source="", live="",
                               state={"mode": "apply", "draft": {"name": "Half Done"}, "verified_email": "half@example.com"})
        db_session.add(conv)
        await db_session.flush()
        now = datetime.now(timezone.utc)
        out = await reminders.run(db_session, now=now, force=True)
        assert out["sent"] == 2
        assert (await reminders.run(db_session, now=now, force=True))["sent"] == 0          # never twice
        subj = {e.to_email: e.subject for e in (await db_session.execute(select(EmailOutbox))).scalars()}
        assert subj["a9@example.com"].startswith("Reminder: complete your application ADM-2026-0009")
        assert subj["half@example.com"] == "You haven't sent your application yet — " + subj["half@example.com"].split(" — ")[1]
        body = (await db_session.execute(select(EmailOutbox).where(EmailOutbox.to_email == "a9@example.com"))).scalar_one().body_text
        assert "pay the processing fee of Rs 1,000" in body and "upload: Passport-size photo" in body
        # 3 days before the last date: one more
        s.admission = {**s.admission, "deadline": (now.date() + timedelta(days=3)).isoformat()}   # a forced round goes by the date of `now`
        await db_session.flush()
        assert (await reminders.run(db_session, now=now, force=True))["sent"] == 2
    finally:
        es.load_config = es_load


async def test_continue_an_application_after_a_break(app_client, db_session):
    bsn, _ = await _programs(db_session)
    await _setup(db_session, bsn)
    r = await say(app_client, None)
    sid = r["session"]
    r = await say(app_client, sid, text="apply")
    r = await say(app_client, sid, text="Hina Khan")
    conv = (await db_session.execute(select(BotConversation))).scalar_one()
    conv.last_at = datetime.now(timezone.utc) - timedelta(days=2)                     # a long break: the chat starts again
    await db_session.flush()
    r = await say(app_client, sid)
    assert r["messages"][0]["options"][0] == "Continue my application"
    r = await say(app_client, sid, choice=1)
    assert r["messages"][0]["text"].startswith("Welcome back! Let's carry on.") and "Father" in r["messages"][0]["text"]
