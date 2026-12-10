"""Applications / complaints / tasks / committees audit: every change of state reads its row with FOR UPDATE, so two
people acting at once (two admins approving a leave, "complete" racing "cancel", a withdraw racing a decision) cannot
both win; and a decided application cannot be approved again (which would grant the leave twice)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event

pytestmark = pytest.mark.asyncio


async def _locks(db_session, table: str, call) -> bool:
    seen: list[str] = []

    def _spy(_conn, _cur, statement, *_a):
        seen.append(statement)

    engine = db_session.bind.sync_engine if hasattr(db_session.bind, "sync_engine") else db_session.bind
    event.listen(engine, "before_cursor_execute", _spy)
    try:
        with pytest.raises(Exception):
            await call()
    finally:
        event.remove(engine, "before_cursor_execute", _spy)
    return any(table in s and "FOR UPDATE" in s for s in seen)


async def test_state_changes_lock_their_row(db_session):
    from app.applications.service import ApplicationService
    from app.committees.service import CommitteeService
    from app.complaints.models import ComplaintStatus
    from app.complaints.service import ComplaintService
    from app.tasks.service import TaskService

    x, u = uuid.uuid4(), uuid.uuid4()
    a, t = ApplicationService(db_session), TaskService(db_session)
    assert await _locks(db_session, "applications", lambda: a.review(x, admin_id=u, action="APPROVE", note=None))
    assert await _locks(db_session, "applications", lambda: a.withdraw(x, user_id=u))
    assert await _locks(db_session, "tasks", lambda: t.complete(x, user_id=u, note=None))
    assert await _locks(db_session, "tasks", lambda: t.cancel(x, user_id=u, manage=True, reason="r"))
    assert await _locks(db_session, "tasks", lambda: t.confirm(x, user_id=u, manage=True))
    assert await _locks(db_session, "complaints", lambda: ComplaintService(db_session).admin_update_status(
        x, new_status=ComplaintStatus.RESOLVED, actor_id=u, note=None))
    assert await _locks(db_session, "committee_meetings", lambda: CommitteeService(db_session).finalise(x, user=None, admin=True))
