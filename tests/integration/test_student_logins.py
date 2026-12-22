"""Students -> More -> Login details: usernames and one-time passwords in bulk (PDF slips / class list, private SMS).

A first password is handed over once and then forgotten; after that only a reset gives a new one (the old one stops
working). Login SMS hide the password in the SMS log once it has left the queue.
"""
import pytest
from sqlalchemy import select

from app.audit.models import AuditLog
from app.auth.models import User
from app.core.security import verify_password
from app.sms.models import SmsMessage, SmsStatus
from app.students.models import Student
from tests.integration.test_attendance_and_grading import _login_admin, _student_payload

pytestmark = pytest.mark.asyncio
S = "/api/v1/students"


_made = [0]


async def _students(app_client, n: int, *, db_session=None, mobile: bool = True) -> list[str]:
    await _login_admin(app_client)
    ids = []
    for _ in range(n):
        k = _made[0] = _made[0] + 1
        r = await app_client.post(S, json=_student_payload(first_name=f"Log{k}", cnic=f"35202-81{k:05d}-{k % 10}", contact_no=f"0300812{k:04d}"))
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    if not mobile:
        for s in (await db_session.execute(select(Student).where(Student.id.in_(ids)))).scalars():
            s.contact_no = "12345"                                   # an old record with no usable mobile number
        await db_session.commit()
    return ids


async def _users(db_session, ids) -> list[User]:
    db_session.expire_all()
    rows = (await db_session.execute(select(User).join(Student, Student.user_id == User.id).where(Student.id.in_(ids)))).scalars().all()
    return list(rows)


async def test_the_pdf_hands_each_first_password_over_once_then_only_a_reset_gives_a_new_one(app_client, admin_user, db_session):
    ids = await _students(app_client, 3)
    pick = {"student_ids": ids, "status": None}
    c = (await app_client.get(f"{S}/logins/check", params={"student_ids": ids})).json()
    assert (c["students"], c["ready"], c["given_out"], c["no_account"]) == (3, 3, 0, 0)
    firsts = {u.id: u.temp_password for u in await _users(db_session, ids)}
    assert all(firsts.values())

    r = await app_client.post(f"{S}/logins/pdf", json={**pick, "layout": "slips"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert r.headers.get("cache-control") == "no-store"
    users = await _users(db_session, ids)
    assert all(u.temp_password is None and u.must_change_password for u in users)          # handed over: forgotten
    assert all(verify_password(firsts[u.id], u.password_hash) for u in users)               # and it still works
    c = (await app_client.get(f"{S}/logins/check", params={"student_ids": ids})).json()
    assert (c["ready"], c["given_out"]) == (0, 3)

    # again without a reset: usernames only, nothing changes
    assert (await app_client.post(f"{S}/logins/pdf", json={**pick, "layout": "list"})).status_code == 200
    assert all(verify_password(firsts[u.id], u.password_hash) for u in await _users(db_session, ids))

    # with a reset: a new one-time password each (a new hash; tests pin every one-time password to one value, so the
    # hash is compared, not the words), handed over and forgotten again
    hashes = {u.id: u.password_hash for u in await _users(db_session, ids)}
    assert (await app_client.post(f"{S}/logins/pdf", json={**pick, "layout": "list", "reset_others": True})).status_code == 200
    users = await _users(db_session, ids)
    assert all(u.password_hash != hashes[u.id] and u.must_change_password and u.temp_password is None for u in users)
    resets = (await db_session.execute(select(AuditLog).where(AuditLog.action == "student.password_reset"))).scalars().all()
    assert len(resets) == 3

    n = (await db_session.execute(select(AuditLog).where(AuditLog.action == "student.temp_password_printed"))).scalars().all()
    assert len(n) == 6                                                                       # 3 first passwords + 3 new ones


async def test_filters_pick_the_students_like_the_students_page(app_client, admin_user, db_session):
    ids = await _students(app_client, 2)
    other = await _students(app_client, 1)
    db_session.expire_all()
    for s in (await db_session.execute(select(Student).where(Student.id.in_(ids)))).scalars():
        s.section_label = "Q"
    await db_session.commit()
    c = (await app_client.get(f"{S}/logins/check", params={"section": "q"})).json()
    assert c["students"] == 2
    assert other


async def test_sms_goes_to_each_student_only_and_the_password_is_hidden_in_the_log(app_client, admin_user, db_session):
    ids = await _students(app_client, 2)
    no_phone = await _students(app_client, 1, db_session=db_session, mobile=False)
    pick = {"student_ids": ids + no_phone, "status": None}
    r = await app_client.post(f"{S}/logins/sms", json=pick)
    assert r.status_code == 200, r.text
    assert (r.json()["queued"], r.json()["no_mobile"]) == (2, 1)
    db_session.expire_all()
    msgs = (await db_session.execute(select(SmsMessage).where(SmsMessage.event == "LOGIN_DETAILS"))).scalars().all()
    assert len(msgs) == 2 and all(m.recipient == "STUDENT" and "Password: " in m.body and "(hidden)" not in m.body for m in msgs)
    # the student with no mobile keeps their first password for a slip
    left = await _users(db_session, no_phone)
    assert left[0].temp_password

    # the SMS page never shows it, even while queued
    await _login_admin(app_client)
    ov = (await app_client.get("/api/v1/sms")).json()
    shown = [m for m in ov.get("messages", ov.get("latest", [])) if m.get("event") == "LOGIN_DETAILS"]
    assert shown and all("(hidden)" in m["body"] for m in shown)

    # once it leaves the queue (here: no SMS company set up, so only logged) the password is not kept
    from app.sms.service import SmsService
    await SmsService(db_session).send_pending()
    await db_session.commit()
    db_session.expire_all()
    msgs = (await db_session.execute(select(SmsMessage).where(SmsMessage.event == "LOGIN_DETAILS"))).scalars().all()
    assert all(m.status != SmsStatus.QUEUED and "Password: (hidden)" in m.body for m in msgs)
    assert await SmsService(db_session).retry_failed() == 0                     # not re-sent with a hidden password


async def test_only_people_who_edit_students_can_hand_logins_out(app_client, admin_user, db_session):
    ids = await _students(app_client, 1)
    temp = (await _users(db_session, ids))[0]
    username, pw = temp.username, temp.temp_password
    await app_client.post("/api/v1/auth/logout")
    r = await app_client.post("/api/v1/auth/login", json={"username": username, "password": pw})
    assert r.status_code == 200
    assert (await app_client.get(f"{S}/logins/check", params={"student_ids": ids})).status_code in (401, 403)
    for path in ("pdf", "sms"):
        assert (await app_client.post(f"{S}/logins/{path}", json={"student_ids": ids})).status_code in (401, 403)
