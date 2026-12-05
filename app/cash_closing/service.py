"""Cashier day-close: expected cash (from the cash book, this cashier, this day) against cash counted."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.cash_closing.models import CashClosing
from app.core.clock import institute_today
from app.core.exceptions import AuthorizationError, BusinessRuleViolationError, ResourceNotFoundError


class CashClosingService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def expected(self, cashier_id: uuid.UUID, day: date) -> dict:
        """Cash this cashier recorded in, less cash they paid out, on the day (the cash book's own lines)."""
        from app.reports.center import ReportCenter

        rows = [r for r in await ReportCenter(self.session)._cash_rows(day, day) if r.get("by") == cashier_id]
        cash_in = sum(float(r["amount"]) for r in rows if r["_in"])
        cash_out = sum(float(r["amount"]) for r in rows if not r["_in"])
        return {"day": day, "cash_in": round(cash_in, 2), "cash_out": round(cash_out, 2), "expected": round(cash_in - cash_out, 2), "entries": len(rows)}

    async def mine(self, cashier_id: uuid.UUID, day: date | None) -> dict:
        day = day or institute_today()
        out = await self.expected(cashier_id, day)
        done = (await self.session.execute(select(CashClosing).where(CashClosing.cashier_id == cashier_id, CashClosing.day == day))).scalar_one_or_none()
        out["closing"] = await self._out(done) if done else None
        return out

    async def submit(self, cashier_id: uuid.UUID, *, day: date | None, counted: float, note: str | None) -> dict:
        day = day or institute_today()
        if day > institute_today():
            raise BusinessRuleViolationError("You can only close a day that has started.")
        if counted < 0:
            raise BusinessRuleViolationError("The cash counted cannot be less than nothing.")
        if (await self.session.execute(select(CashClosing.id).where(CashClosing.cashier_id == cashier_id, CashClosing.day == day))).first():
            raise BusinessRuleViolationError(f"You have already closed {day:%d %b %Y}. Ask an administrator if it needs correcting.")
        exp = (await self.expected(cashier_id, day))["expected"]
        diff = round(Decimal(str(counted)) - Decimal(str(exp)), 2)
        note = (note or "").strip() or None
        if diff != 0 and (note is None or len(note) < 5):
            raise BusinessRuleViolationError(f"The cash is {'short' if diff < 0 else 'over'} by Rs. {abs(float(diff)):,.2f}. Write what you know about it (at least a few words).")
        c = CashClosing(cashier_id=cashier_id, day=day, expected=exp, counted=counted, difference=diff, note=note, status="SUBMITTED")
        self.session.add(c)
        await self.session.flush()
        await AuditService(self.session).log(actor_user_id=cashier_id, action="cash.day_closed", entity_type="cash_closing", entity_id=c.id,
                                             after={"day": str(day), "expected": exp, "counted": counted, "difference": float(diff)})
        await self._tell_admins(c)
        return await self._out(c)

    async def _tell_admins(self, c: CashClosing) -> None:
        from app.access.resolve import users_with_permission
        from app.auth.permissions import Permissions
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification

        diff = float(c.difference)
        what = "matches" if diff == 0 else (f"is short by Rs. {-diff:,.2f}" if diff < 0 else f"is over by Rs. {diff:,.2f}")
        who = (await self._names({c.cashier_id})).get(c.cashier_id, "A cashier")
        category = getattr(NotificationCategory, "TASK", None) or list(NotificationCategory)[0]
        for uid in await users_with_permission(self.session, Permissions.ACCOUNT_APPROVE, exclude=c.cashier_id):
            await create_notification(self.session, user_id=uid, category=category, title=f"Cash closed for {c.day:%d %b}: {who}",
                                      message=f"Counted Rs. {float(c.counted):,.2f}; it {what}." + (f" Note: {c.note}" if c.note else ""), link="/dashboard/admin/finance#cash-close")

    async def decide(self, closing_id: uuid.UUID, *, admin_id: uuid.UUID, note: str | None) -> dict:
        c = await self.session.get(CashClosing, closing_id)
        if c is None:
            raise ResourceNotFoundError("Day-close not found.")
        if c.status != "SUBMITTED":
            raise BusinessRuleViolationError("This day-close has already been signed off.")
        if c.cashier_id == admin_id:
            raise AuthorizationError("You closed this cash yourself; another administrator must sign it off.")
        note = (note or "").strip() or None
        if float(c.difference) != 0 and (note is None or len(note) < 5):
            raise BusinessRuleViolationError("Say how the short or excess is settled (for example: deposited, recovered from the cashier, written off).")
        c.status, c.decided_by, c.decided_at, c.decision_note = "ACCEPTED", admin_id, datetime.now(timezone.utc), note
        await self.session.flush()
        await AuditService(self.session).log(actor_user_id=admin_id, action="cash.day_close_accepted", entity_type="cash_closing", entity_id=c.id,
                                             after={"note": note, "difference": float(c.difference)})
        return await self._out(c)

    async def listing(self, *, from_date: date | None, to_date: date | None, status: str | None, cashier_id: uuid.UUID | None) -> list[dict]:
        q = select(CashClosing)
        if from_date:
            q = q.where(CashClosing.day >= from_date)
        if to_date:
            q = q.where(CashClosing.day <= to_date)
        if status:
            q = q.where(CashClosing.status == status)
        if cashier_id:
            q = q.where(CashClosing.cashier_id == cashier_id)
        rows = (await self.session.execute(q.order_by(CashClosing.day.desc(), CashClosing.created_at.desc()).limit(500))).scalars().all()
        return [await self._out(c, live=True) for c in rows]

    async def _names(self, ids: set) -> dict:
        from app.accounts.service import AccountsService

        return await AccountsService(self.session)._names({i for i in ids if i})

    async def _out(self, c: CashClosing, live: bool = False) -> dict:
        names = await self._names({c.cashier_id, c.decided_by})
        out = {"id": c.id, "day": c.day, "cashier_id": c.cashier_id, "cashier": names.get(c.cashier_id, ""), "expected": float(c.expected), "counted": float(c.counted),
               "difference": float(c.difference), "note": c.note, "status": c.status, "decided_by": names.get(c.decided_by) if c.decided_by else None,
               "decided_at": c.decided_at, "decision_note": c.decision_note, "closed_at": c.created_at}
        if live:      # cash recorded (or reversed) for that day after it was closed
            now = (await self.expected(c.cashier_id, c.day))["expected"]
            out["expected_now"] = now
            out["changed_since"] = abs(now - float(c.expected)) > 0.005
        return out
