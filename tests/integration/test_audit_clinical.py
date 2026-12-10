"""Clinical / internship / OBE / alumni audit: a teacher cannot read or write another class's question-part marks
through their own class's address, and confirming a graduation list locks it (two clicks at once cannot graduate twice)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import event

from app.core.config import settings
from tests.integration.test_result_sheets import _as_teacher, _class

pytestmark = pytest.mark.asyncio
O = "/api/v1/obe"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(settings, "rate_limit_login_per_minute", 1000)
    monkeypatch.setattr(settings, "rate_limit_login_per_username_per_hour", 1000)


async def test_part_marks_only_for_this_classes_assessments(app_client, admin_user, db_session):
    mine, _s1, (quiz1, _f1), teacher = await _class(app_client, db_session, code="OA1", n=1, cnic_base=7100)
    _theirs, _s2, (quiz2, _f2), _t2 = await _class(app_client, db_session, code="OA2", n=1, cnic_base=7200)
    await _as_teacher(app_client, teacher)
    assert (await app_client.get(f"{O}/offerings/{mine}/assessments/{quiz1}/marks")).status_code == 200
    assert (await app_client.get(f"{O}/offerings/{mine}/assessments/{quiz2}/marks")).status_code == 404
    assert (await app_client.put(f"{O}/offerings/{mine}/assessments/{quiz2}/marks", json={"entries": []})).status_code == 404


async def test_graduation_confirm_locks_the_list(db_session):
    from app.alumni.service import AlumniService

    seen: list[str] = []

    def _spy(_conn, _cur, statement, *_a):
        seen.append(statement)

    engine = db_session.bind.sync_engine if hasattr(db_session.bind, "sync_engine") else db_session.bind
    event.listen(engine, "before_cursor_execute", _spy)
    try:
        with pytest.raises(Exception):
            await AlumniService(db_session)._draft(uuid.uuid4())
    finally:
        event.remove(engine, "before_cursor_execute", _spy)
    assert any("graduation_lists" in s and "FOR UPDATE" in s for s in seen)
