"""Library, hostel, transport and gate audit: ending a hostel stay (or moving a student) and ending a transport seat lock the
row first, so two clicks at once can't end it twice and credit the unused days twice. (Library issue, return and renew,
hostel check-in and transport seats already lock.)"""
from __future__ import annotations

import pytest
from sqlalchemy import event

from app.core.clock import institute_today
from tests.integration.test_fees import _create_and_activate_student, _login_admin
from tests.integration.test_hostel_transport import H, T, _ok, _quiet  # noqa: F401  (_quiet is autouse)

pytestmark = pytest.mark.asyncio


class _Sql:
    """Records the SQL sent while inside the block."""

    def __init__(self, session):
        self.engine = session.bind.sync_engine if hasattr(session.bind, "sync_engine") else session.get_bind()
        self.seen: list[str] = []

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._on)
        return self

    def __exit__(self, *a):
        event.remove(self.engine, "before_cursor_execute", self._on)

    def _on(self, conn, cursor, statement, params, context, executemany):
        self.seen.append(" ".join(statement.split()))

    def locked(self, table: str) -> bool:
        return any(s.startswith("SELECT") and f"FROM {table}" in s and "FOR UPDATE" in s for s in self.seen)


async def test_ending_a_stay_or_a_seat_locks_it_and_happens_once(app_client, admin_user, db_session):
    a, _ua = await _create_and_activate_student(app_client, cnic="76301-0000001-1")
    await _login_admin(app_client)
    month = institute_today().replace(day=1)
    room = await _ok(await app_client.post(f"{H}/rooms", json={"code": "AUD1", "capacity": 2, "monthly_fee": 9000}), 201)
    stay = await _ok(await app_client.post(f"{H}/stays", json={"room_id": room["id"], "student_id": a, "start_date": str(month)}), 201)
    with _Sql(db_session) as sql:
        await _ok(await app_client.post(f"{H}/stays/{stay['id']}/out", json={"reason": "Left the hostel"}))
    assert sql.locked("hostel_stays")
    assert (await app_client.post(f"{H}/stays/{stay['id']}/out", json={"reason": "Left the hostel"})).status_code == 422

    route = await _ok(await app_client.post(f"{T}/routes", json={"name": "Audit route", "seats": 5, "monthly_fee": 3000}), 201)
    seat = await _ok(await app_client.post(f"{T}/riders", json={"route_id": route["id"], "student_id": a, "start_date": str(month)}), 201)
    with _Sql(db_session) as sql:
        await _ok(await app_client.post(f"{T}/riders/{seat['id']}/end", json={}))
    assert sql.locked("transport_riders")
    assert (await app_client.post(f"{T}/riders/{seat['id']}/end", json={})).status_code == 422
