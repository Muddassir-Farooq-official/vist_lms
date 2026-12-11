"""Store and purchases audit: every step that changes a purchase order (approve, order, receive, approve the price, pay,
reverse, cancel) locks it first, so two clicks or two people at once can never pay or receive the same order twice; putting a
purchase line into stock locks the order and the line (as the asset register does); a store return or reversal locks the
movement it undoes."""
from __future__ import annotations

import pytest
from sqlalchemy import event

from tests.integration.test_purchasing import P, _journey_to, _quiet, _team  # noqa: F401  (_quiet is autouse)

pytestmark = pytest.mark.asyncio


class _Sql:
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


async def test_paying_and_receiving_lock_the_order(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    with _Sql(db_session) as sql:
        po, _ = await _journey_to(app_client, team, "paid")
    assert sql.locked("purchase_orders"), "pay/receive/approve must lock the purchase order"
    # a second payment of the same order is refused (it is no longer waiting to be paid)
    again = await app_client.post(f"{P}/{po['id']}/pay", data={"payment_method": "CASH", "paid_date": "2026-12-01"})
    assert again.status_code in (409, 422)


async def test_putting_a_purchase_into_stock_locks_the_order_and_line(app_client, admin_user, db_session):
    team = await _team(app_client, db_session)
    po, _ = await _journey_to(app_client, team, "received")
    from tests.integration.test_fees import _login_admin

    await _login_admin(app_client)
    todo = (await app_client.get("/api/v1/inventory/purchases-to-stock")).json()
    line = next(o for o in todo if o["order_id"] == po["id"])["lines"][0]
    with _Sql(db_session) as sql:
        r = await app_client.post(f"/api/v1/inventory/purchases/{po['id']}/receive",
                                  json={"lines": [{"purchase_item_id": line["purchase_item_id"], "quantity": line["left_to_stock"],
                                                   "new_item": {"name": "Chairs", "unit": "pcs"}}]})
    assert r.status_code in (200, 201), r.text
    assert sql.locked("purchase_orders") and sql.locked("purchase_items")
    # nothing left: a second go is refused
    again = await app_client.post(f"/api/v1/inventory/purchases/{po['id']}/receive",
                                  json={"lines": [{"purchase_item_id": line["purchase_item_id"], "quantity": 1, "new_item": {"name": "Chairs 2"}}]})
    assert again.status_code in (409, 422)
