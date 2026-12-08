"""Budget vs actual: a yearly budget per expense category (financial year July-June), spread evenly by month.
Recording an expense that would take its category over the year's budget sends it for approval (as above the
approval limit), marked over budget."""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.models import AccountCategory, EntryKind, Expense, ExpenseBudget, ExpenseStatus
from app.core.clock import institute_today
from app.core.config import settings
from app.core.exceptions import BusinessRuleViolationError


def fy_start_for(day: date) -> date:
    m = int(settings.financial_year_start_month or 7)
    return date(day.year if day.month >= m else day.year - 1, m, 1)


def fy_end(start: date) -> date:
    from datetime import timedelta

    return date(start.year + 1, start.month, 1) - timedelta(days=1)


async def spent(session: AsyncSession, category_id: uuid.UUID, start: date, end: date, *, with_pending: bool = False) -> Decimal:
    statuses = [ExpenseStatus.APPROVED] + ([ExpenseStatus.PENDING_APPROVAL] if with_pending else [])
    v = (await session.execute(select(func.coalesce(func.sum(Expense.amount), 0)).where(
        Expense.category_id == category_id, Expense.status.in_(statuses), Expense.voided_at.is_(None),
        Expense.expense_date >= start, Expense.expense_date <= end))).scalar_one()
    return Decimal(str(v))


async def over_budget(session: AsyncSession, category_id: uuid.UUID, day: date, amount: Decimal) -> dict | None:
    """{budget, used, after} when this expense would take the category over its budget for the year; else None (no budget set = no limit)."""
    start = fy_start_for(day)
    b = (await session.execute(select(ExpenseBudget).where(ExpenseBudget.category_id == category_id, ExpenseBudget.fy_start == start))).scalar_one_or_none()
    if b is None:
        return None
    used = await spent(session, category_id, start, fy_end(start), with_pending=True)
    budget = Decimal(str(b.amount))
    return {"budget": float(budget), "used": float(used), "after": float(used + amount)} if used + amount > budget else None


async def listing(session: AsyncSession, fy: int | None) -> dict:
    start = date(fy, int(settings.financial_year_start_month or 7), 1) if fy else fy_start_for(institute_today())
    end = fy_end(start)
    cats = (await session.execute(select(AccountCategory).where(AccountCategory.kind == EntryKind.EXPENSE).order_by(AccountCategory.name))).scalars().all()
    budgets = {b.category_id: b for b in (await session.execute(select(ExpenseBudget).where(ExpenseBudget.fy_start == start))).scalars()}
    today = institute_today()
    months_gone = 12 if today > end else max(0, (today.year - start.year) * 12 + today.month - start.month + 1) if today >= start else 0
    rows = []
    for c in cats:
        b = budgets.get(c.id)
        used = float(await spent(session, c.id, start, end))
        if b is None and not used and not c.is_active:
            continue
        amt = float(b.amount) if b else None
        to_date = round(amt * months_gone / 12, 2) if amt is not None else None
        rows.append({"category_id": c.id, "category": c.name, "is_system": c.is_system, "budget": amt, "note": b.note if b else None,
                     "monthly": round(amt / 12, 2) if amt is not None else None, "budget_to_date": to_date, "spent": round(used, 2),
                     "remaining": round(amt - used, 2) if amt is not None else None,
                     "used_percent": round(used * 100 / amt, 1) if amt else None, "over": amt is not None and used > amt,
                     "ahead_of_plan": to_date is not None and used > to_date})
    return {"fy_start": start, "fy_end": end, "months_gone": months_gone, "rows": rows}


async def set_budget(session: AsyncSession, *, fy: int, category_id: uuid.UUID, amount: float | None, note: str | None, actor_id: uuid.UUID) -> dict:
    from app.audit.service import AuditService

    start = date(fy, int(settings.financial_year_start_month or 7), 1)
    c = await session.get(AccountCategory, category_id)
    if c is None or c.kind != EntryKind.EXPENSE:
        raise BusinessRuleViolationError("Choose an expense category.")
    b = (await session.execute(select(ExpenseBudget).where(ExpenseBudget.category_id == category_id, ExpenseBudget.fy_start == start))).scalar_one_or_none()
    before = float(b.amount) if b else None
    if amount is None:
        if b is not None:
            await session.delete(b)
    else:
        if amount < 0:
            raise BusinessRuleViolationError("A budget cannot be less than nothing.")
        if b is None:
            b = ExpenseBudget(category_id=category_id, fy_start=start, amount=amount, note=(note or "").strip() or None, set_by=actor_id)
            session.add(b)
        else:
            b.amount, b.note, b.set_by = amount, (note or "").strip() or None, actor_id
    await session.flush()
    await AuditService(session).log(actor_user_id=actor_id, action="accounts.budget_set", entity_type="account_category", entity_id=category_id,
                                    before={"amount": before}, after={"amount": amount, "year_from": str(start)})
    return {"category_id": category_id, "fy_start": start, "amount": amount}
