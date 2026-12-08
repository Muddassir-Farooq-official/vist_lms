"""Speed: a class's attendance percentages, the fee account and the 'removed by mistake' check are worked out in a
few grouped queries however many students, fees or enrollments there are -- with exactly the same answers as before."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import event, select
from sqlalchemy.engine import Engine

from app.academics.models import ClassSession, ClassSessionStatus, Enrollment
from app.academics.service import EnrollmentService
from app.attendance.models import AttendanceRecord, AttendanceStatus
from app.attendance.service import AttendanceService
from tests.integration.test_attendance_and_grading import _create_n_sessions, _login_admin, _setup_offering_with_enrolled_students

pytestmark = pytest.mark.asyncio


class _Counter:
    def __init__(self):
        self.n = 0

    def __enter__(self):
        event.listen(Engine, "before_cursor_execute", self._hit)
        return self

    def _hit(self, *_a, **_k):
        self.n += 1

    def __exit__(self, *exc):
        event.remove(Engine, "before_cursor_execute", self._hit)


async def _class(client, db, code, n):
    off, studs = await _setup_offering_with_enrolled_students(client, code=code, n_students=n, cnic_base=int("6" + str(abs(hash(code)) % 900 + 100)))
    sessions = await _create_n_sessions(client, off, 4)
    now = datetime.now(timezone.utc)
    statuses = [AttendanceStatus.PRESENT, AttendanceStatus.ABSENT, AttendanceStatus.LEAVE, AttendanceStatus.PRESENT]
    for i, (sid, *_r) in enumerate(studs):
        for k, cs in enumerate(sessions):
            st = statuses[(i + k) % 4]
            db.add(AttendanceRecord(class_session_id=uuid.UUID(cs), student_id=uuid.UUID(sid), status=st, marked_at=now))
    (await db.get(ClassSession, uuid.UUID(sessions[3]))).status = ClassSessionStatus.CANCELLED          # never counts
    await db.commit()
    return uuid.UUID(off), [uuid.UUID(s[0]) for s in studs]


async def test_a_class_percentages_are_the_same_and_take_the_same_queries_for_3_or_8_students(app_client, admin_user, db_session):
    small, small_ids = await _class(app_client, db_session, "SPA", 3)
    big, big_ids = await _class(app_client, db_session, "SPB", 8)
    svc = AttendanceService(db_session)
    for off, ids in ((small, small_ids), (big, big_ids)):
        grouped = await svc.percentages_for(off, ids)
        for sid in ids:
            assert grouped[sid] == await svc.compute_percentage(sid, off)
    assert any(v["leave_count"] for v in grouped.values()) and all(v["total_sessions_taken"] <= 3 for v in grouped.values())

    await _login_admin(app_client)
    counts = []
    for off in (small, big):
        with _Counter() as c:
            assert (await app_client.get(f"/api/v1/attendance/offerings/{off}/percentages")).status_code == 200
        counts.append(c.n)
    assert counts[0] == counts[1], counts


async def test_the_bulk_removal_check_agrees_with_the_one_by_one_check(app_client, admin_user, db_session):
    off, ids = await _class(app_client, db_session, "SPC", 3)
    off2, _ = await _class(app_client, db_session, "SPD", 1)            # a course with nothing recorded for a fresh student
    extra = (await db_session.execute(select(Enrollment).where(Enrollment.course_offering_id == off2))).scalars().all()
    for r in extra:
        await db_session.execute(AttendanceRecord.__table__.delete().where(AttendanceRecord.student_id == r.student_id))
    await db_session.commit()
    es = EnrollmentService(db_session)
    rows = (await db_session.execute(select(Enrollment).where(Enrollment.course_offering_id.in_([off, off2])))).scalars().all()
    blocked = await es.blocked_ids(rows)
    for e in rows:
        assert (e.id in blocked) == bool(await es.removal_blockers(e))
    assert blocked and len(blocked) < len(rows)
