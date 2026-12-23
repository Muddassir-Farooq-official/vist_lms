"""Advance semester: pick the semester to move (always to the next one), untick students in the preview, and undo a
move the same day (students back, the move's unpaid new-semester fees cancelled; a student who already paid stays)."""
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.students.models import Student, StudentStatus
from tests.integration.test_academics import _create_and_activate_student, _create_program, _login_admin

pytestmark = pytest.mark.asyncio
A = "/api/v1/students/advance-semester"


def _bare(cnic: str, program_id, semester: int, roll: str) -> Student:
    return Student(first_name="Sem", last_name=roll, date_of_birth=date(2004, 1, 1), gender="Female", cnic=cnic,
                   contact_no="03000000000", marital_status="Single", religion="Islam", nationality="Pakistani",
                   status=StudentStatus.ACTIVE, roll_number=roll, program_id=program_id, current_semester=semester)


async def _semesters(db_session, ids) -> dict:
    db_session.expire_all()
    return {s.roll_number: s.current_semester for s in (await db_session.execute(select(Student).where(Student.id.in_(ids)))).scalars()}


async def test_only_the_chosen_semester_moves_and_unticked_students_stay(app_client, admin_user, db_session):
    await _login_admin(app_client)
    program_id = await _create_program(app_client, code="SEMC1", total_semesters=8)
    a, b, c = _bare("66001-0000001-1", program_id, 2, "S-A"), _bare("66002-0000001-1", program_id, 2, "S-B"), _bare("66003-0000001-1", program_id, 4, "S-C")
    db_session.add_all([a, b, c])
    await db_session.commit()
    ids = [a.id, b.id, c.id]

    pv = await app_client.post(A, json={"program_id": program_id, "from_semester": 2, "dry_run": True})
    assert pv.status_code == 200, pv.text
    body = pv.json()
    assert body["advanced_count"] == 2
    assert {(m["roll_number"], m["from_semester"], m["to_semester"]) for m in body["moving_students"]} == {("S-A", 2, 3), ("S-B", 2, 3)}
    assert await _semesters(db_session, ids) == {"S-A": 2, "S-B": 2, "S-C": 4}            # a preview changes nothing

    r = await app_client.post(A, json={"program_id": program_id, "from_semester": 2, "exclude_student_ids": [str(b.id)]})
    assert r.status_code == 200, r.text
    assert (r.json()["advanced_count"], r.json()["excluded_count"]) == (1, 1) and r.json()["batch_id"]
    assert await _semesters(db_session, ids) == {"S-A": 3, "S-B": 2, "S-C": 4}            # semester 4 not touched


async def test_undo_puts_students_back_and_cancels_the_moves_new_fee(app_client, admin_user, db_session):
    await _login_admin(app_client)
    program_id = await _create_program(app_client, code="SEMC2", total_semesters=4)
    student_id, _ = await _create_and_activate_student(app_client, cnic="66004-0000001-1", program_id=program_id, current_semester=1)
    payer_id, _ = await _create_and_activate_student(app_client, cnic="66005-0000001-1", program_id=program_id, current_semester=1)
    await _login_admin(app_client)
    t = await app_client.post("/api/v1/fees/types", json={"code": "SEMC2F", "name": "Semester 2 fee"})
    s = await app_client.post("/api/v1/fees/structures", json={
        "fee_type_id": t.json()["id"], "name": "Semester 2", "term_label": "Fall 2026", "total_amount": 3000,
        "effective_from": "2026-09-01", "program_ids": [program_id], "semester_numbers": [2]})
    assert s.status_code == 201, s.text
    await app_client.post(f"/api/v1/fees/structures/{s.json()['id']}/activate")

    moved = await app_client.post(A, json={"program_id": program_id, "from_semester": 1, "skip_open_enrollments": False})
    assert moved.status_code == 200 and moved.json()["advanced_count"] == 2, moved.text
    batch = moved.json()["batch_id"]

    def new_fees(rows, pid):
        return [x for x in rows if x["payer_id"] == pid and x["total_charged"] == 3000]

    fees = (await app_client.get("/api/v1/fees/assignments")).json()
    assert len(new_fees(fees, student_id)) == 1 and len(new_fees(fees, payer_id)) == 1

    # the second student pays part of the new fee: they must stay in semester 2
    from app.fees.models import FeeLedgerEntry, LedgerEntryType
    paid_fee = new_fees(fees, payer_id)[0]["id"]
    from datetime import datetime, timezone
    db_session.add(FeeLedgerEntry(fee_assignment_id=paid_fee, entry_type=LedgerEntryType.CREDIT, amount=500, created_at=datetime.now(timezone.utc)))
    await db_session.commit()

    last = await app_client.get(f"{A}/last")
    assert last.status_code == 200 and last.json()["batch_id"] == batch and last.json()["student_count"] == 2

    u = await app_client.post(f"{A}/undo", json={"batch_id": batch})
    assert u.status_code == 200, u.text
    assert (u.json()["restored"], u.json()["fees_cancelled"]) == (1, 1)
    assert "paid" in u.json()["kept"][0]["reason"]
    db_session.expire_all()
    back = {str(x.id): x.current_semester for x in (await db_session.execute(select(Student).where(Student.id.in_([student_id, payer_id])))).scalars()}
    assert back == {student_id: 1, payer_id: 2}
    fees = (await app_client.get("/api/v1/fees/assignments")).json()
    assert new_fees(fees, student_id)[0]["status"] == "CANCELLED" and new_fees(fees, payer_id)[0]["status"] == "ACTIVE"

    assert (await app_client.get(f"{A}/last")).json() is None
    again = await app_client.post(f"{A}/undo", json={"batch_id": batch})
    assert again.status_code == 422 and "already been undone" in again.text


async def test_a_move_from_an_earlier_day_cannot_be_undone(app_client, admin_user, db_session):
    await _login_admin(app_client)
    program_id = await _create_program(app_client, code="SEMC3", total_semesters=4)
    st = _bare("66006-0000001-1", program_id, 1, "S-D")
    db_session.add(st)
    await db_session.commit()
    r = await app_client.post(A, json={"program_id": program_id, "from_semester": 1})
    batch = r.json()["batch_id"]

    from app.audit.models import AuditLog
    row = (await db_session.execute(select(AuditLog).where(AuditLog.action == "student.semester_advanced_bulk",
                                                           AuditLog.entity_id == batch))).scalar_one()
    row.created_at = row.created_at - timedelta(days=1)
    await db_session.commit()

    assert (await app_client.get(f"{A}/last")).json() is None
    u = await app_client.post(f"{A}/undo", json={"batch_id": batch})
    assert u.status_code == 422 and "today" in u.text
    assert (await _semesters(db_session, [st.id])) == {"S-D": 2}
