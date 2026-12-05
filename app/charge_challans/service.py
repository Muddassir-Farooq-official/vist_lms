"""Hostel / mess / transport challans (app/charge_challans/models.py).

  * Made when a month's hostel or transport charges are approved (app/monthly_charges): one challan per student per month,
    holding that month's charges. Transport approved after hostel (or the other way round) is added to the same challan
    while it is unpaid; once it is paid, a new challan is made for what was added.
  * Due on the 10th of the month charged (a week from the day it is made, if that is later). No late fee.
  * Paid at the bank through 1Bill (consumer number), or at the accounts counter (the challan, or each charge as before).
    Paying the challan pays each charge on it, with its own receipt. What is still due is always worked out from the
    charges: one paid or waived on its own comes off the challan, and a challan with nothing left is closed.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.charge_challans.models import ChargeChallan, ChargeChallanItem
from app.core.clock import institute_today
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError

DUE_DAY = 10


def due_date_for(month: date, today: date) -> date:
    """The 10th of the month charged; a month charged after its 10th is due a week from the day it is charged."""
    due = month.replace(day=DUE_DAY)
    return due if today <= due else today + timedelta(days=7)


class ChargeChallanService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------ making
    async def _consumer_number(self, student_id: uuid.UUID, amount: Decimal, due: date) -> str:
        from app.fees.payment_gateway import get_payment_gateway
        from app.fees.payment_models import PaymentChallan

        gateway = get_payment_gateway()
        for n in range(5):
            c = await gateway.generate_consumer_number(reference=f"CHG-{student_id.hex[:8]}-{due:%y%m}-{n}", amount=float(amount), due_date=due)
            taken = (await self.session.execute(select(PaymentChallan.id).where(PaymentChallan.consumer_number == c))).first() or \
                (await self.session.execute(select(ChargeChallan.id).where(ChargeChallan.consumer_number == c))).first()
            if not taken:
                return c
        raise BusinessRuleViolationError("Could not make a unique consumer number after several attempts. Try again.")

    async def add_charges(self, student_id: uuid.UUID, month: date, fines: list) -> ChargeChallan | None:
        """Put these charges (fines) on the student's challan for the month: the unpaid one, or a new one."""
        from app.fines.models import FineStatus

        fines = [f for f in fines if f.status == FineStatus.PENDING]
        if not fines:
            return None
        month = month.replace(day=1)
        ch = (await self.session.execute(select(ChargeChallan).where(ChargeChallan.student_id == student_id, ChargeChallan.month == month,
                                                                     ChargeChallan.status == "PENDING").with_for_update())).scalars().first()
        add = sum((Decimal(str(f.amount)) for f in fines), Decimal(0))
        new = ch is None
        if new:
            due = due_date_for(month, institute_today())
            ch = ChargeChallan(student_id=student_id, month=month, consumer_number=await self._consumer_number(student_id, add, due),
                               amount=add, due_date=due, status="PENDING")
            self.session.add(ch)
            await self.session.flush()
        else:
            ch.amount = Decimal(str(ch.amount)) + add
        for f in fines:
            self.session.add(ChargeChallanItem(challan_id=ch.id, fine_id=f.id))
        await self.session.flush()
        await self._tell(ch, new)
        return ch

    async def issue_for_run(self, run_id: uuid.UUID) -> int:
        """After a hostel / transport month is approved: each student's charges on their challan for the month."""
        from app.fines.models import Fine
        from app.monthly_charges.models import ChargeLine, ChargeRun

        run = await self.session.get(ChargeRun, run_id)
        rows = (await self.session.execute(select(ChargeLine.student_id, Fine).join(Fine, Fine.id == ChargeLine.fine_id)
                                           .where(ChargeLine.run_id == run_id, ChargeLine.skipped.is_(None)))).all()
        by_student: dict = {}
        for sid, fine in rows:
            by_student.setdefault(sid, []).append(fine)
        made = 0
        for sid, fines in by_student.items():
            if await self.add_charges(sid, run.month, fines) is not None:
                made += 1
        return made

    async def _tell(self, ch: ChargeChallan, new: bool) -> None:
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification
        from app.students.models import Student

        st = await self.session.get(Student, ch.student_id)
        if st is None or st.user_id is None:
            return
        title = f"Your {ch.month:%B %Y} hostel / transport challan is ready" if new else f"Your {ch.month:%B %Y} hostel / transport challan was updated"
        await create_notification(self.session, user_id=st.user_id, category=NotificationCategory.FINE, title=title,
                                  message=f"Rs. {float(await self.due(ch)):,.0f}, due {ch.due_date:%d %b %Y}. Pay at any bank through 1Bill (consumer number "
                                          f"{ch.consumer_number}) or at the accounts counter.", link="/dashboard/student/fees#charge-challans")

    # ------------------------------------------------------------------ what is due
    async def charges(self, ch: ChargeChallan) -> list:
        from app.fines.models import Fine

        return list((await self.session.execute(select(Fine).join(ChargeChallanItem, ChargeChallanItem.fine_id == Fine.id)
                                                .where(ChargeChallanItem.challan_id == ch.id).order_by(Fine.issued_at))).scalars())

    async def due(self, ch: ChargeChallan) -> Decimal:
        from app.fines.models import FineStatus

        return sum((Decimal(str(f.amount)) for f in await self.charges(ch) if f.status == FineStatus.PENDING), Decimal(0))

    async def sync(self, ch: ChargeChallan) -> None:
        """A challan whose charges were all paid or waived on their own is closed (nothing is left to pay on it)."""
        if ch.status == "PENDING" and await self.due(ch) <= 0:
            ch.status, ch.paid_at = "CLOSED", datetime.now(timezone.utc)

    async def out(self, ch: ChargeChallan) -> dict:
        from app.fines.models import FineStatus

        items = await self.charges(ch)
        due = sum((Decimal(str(f.amount)) for f in items if f.status == FineStatus.PENDING), Decimal(0))
        return {"id": ch.id, "student_id": ch.student_id, "month": ch.month, "label": f"{ch.month:%B %Y}", "consumer_number": ch.consumer_number,
                "amount": float(ch.amount), "due": float(due), "due_date": ch.due_date, "status": ch.status, "paid_at": ch.paid_at,
                "overdue": ch.status == "PENDING" and due > 0 and institute_today() > ch.due_date,
                "charges": [{"id": f.id, "reason": f.reason, "amount": float(f.amount), "status": f.status.value, "receipt_number": f.receipt_number} for f in items]}

    async def for_student(self, student_id: uuid.UUID) -> list[dict]:
        rows = (await self.session.execute(select(ChargeChallan).where(ChargeChallan.student_id == student_id)
                                           .order_by(ChargeChallan.month.desc(), ChargeChallan.created_at.desc()).limit(36))).scalars().all()
        out = []
        for ch in rows:
            await self.sync(ch)
            out.append(await self.out(ch))
        return out

    async def listing(self, month: date | None, status: str | None) -> list[dict]:
        from app.students.models import Student

        q = select(ChargeChallan, Student).join(Student, Student.id == ChargeChallan.student_id)
        if month:
            q = q.where(ChargeChallan.month == month.replace(day=1))
        if status:
            q = q.where(ChargeChallan.status == status)
        out = []
        for ch, st in (await self.session.execute(q.order_by(ChargeChallan.month.desc(), Student.first_name).limit(1000))).all():
            await self.sync(ch)
            d = await self.out(ch)
            d.update(student_name=f"{st.first_name} {st.last_name}".strip(), roll_number=st.roll_number)
            out.append(d)
        return out

    async def get(self, challan_id: uuid.UUID) -> ChargeChallan:
        ch = await self.session.get(ChargeChallan, challan_id)
        if ch is None:
            raise ResourceNotFoundError("Challan not found.")
        return ch

    # ------------------------------------------------------------------ paying
    async def pay(self, ch: ChargeChallan, *, method: str, reference: str | None, paid_on: date | None, actor_id: uuid.UUID | None) -> list[str]:
        """Pay every charge still due on the challan (each gets its own receipt) and mark the challan paid. Returns the receipts."""
        from app.fines.models import FineStatus
        from app.fines.service import FineService

        ch = (await self.session.execute(select(ChargeChallan).where(ChargeChallan.id == ch.id).with_for_update())).scalar_one()
        if ch.status != "PENDING":
            raise BusinessRuleViolationError(f"This challan is already {'paid' if ch.status == 'PAID' else 'closed'}.")
        pending = [f for f in await self.charges(ch) if f.status == FineStatus.PENDING]
        if not pending:
            await self.sync(ch)
            raise BusinessRuleViolationError("Nothing is left to pay on this challan.")
        svc, receipts = FineService(self.session), []
        ref = (reference or "").strip() or None
        for n, f in enumerate(pending, 1):
            paid = await svc.mark_paid(f.id, actor_id=actor_id, note=f"Challan {ch.consumer_number}", method=method,
                                       reference=f"{ref}-{n}" if ref and len(pending) > 1 else ref, paid_on=paid_on)
            receipts.append(paid.receipt_number)
        ch.status, ch.paid_at, ch.payment_reference = "PAID", datetime.now(timezone.utc), ref
        await self.session.flush()
        await AuditService(self.session).log(actor_user_id=actor_id, action="charge_challan.paid", entity_type="charge_challan", entity_id=ch.id,
                                             metadata={"method": method, "reference": ref, "receipts": receipts})
        return receipts


async def sync_for_fine(session: AsyncSession, fine_id: uuid.UUID) -> None:
    """A charge paid or waived on its own: close its challan if nothing is left on it."""
    ch = (await session.execute(select(ChargeChallan).join(ChargeChallanItem, ChargeChallanItem.challan_id == ChargeChallan.id)
                                .where(ChargeChallanItem.fine_id == fine_id, ChargeChallan.status == "PENDING"))).scalars().first()
    if ch is not None:
        await ChargeChallanService(session).sync(ch)


async def reopen_for_fine(session: AsyncSession, fine_id: uuid.UUID) -> None:
    """A payment on one of its charges was reversed: a paid / closed challan is owed again (same consumer number)."""
    ch = (await session.execute(select(ChargeChallan).join(ChargeChallanItem, ChargeChallanItem.challan_id == ChargeChallan.id)
                                .where(ChargeChallanItem.fine_id == fine_id, ChargeChallan.status != "PENDING"))).scalars().first()
    if ch is not None:
        ch.status, ch.paid_at, ch.payment_reference = "PENDING", None, None


# ---------------------------------------------------------------------- 1Bill (app/fees/onebill.py asks here for numbers it does not know)
async def onebill_find(session: AsyncSession, consumer_number: str) -> ChargeChallan | None:
    n = (consumer_number or "").strip()
    return (await session.execute(select(ChargeChallan).where(ChargeChallan.consumer_number == n))).scalar_one_or_none() if n else None


async def onebill_amounts(session: AsyncSession, ch: ChargeChallan) -> dict:
    from app.fees.onebill import convenience_for

    due = float(await ChargeChallanService(session).due(ch))
    conv = convenience_for(due)
    return {"due": due, "convenience": conv, "within": round(due + conv, 2)}


async def onebill_name(session: AsyncSession, ch: ChargeChallan) -> str:
    from app.students.models import Student

    st = await session.get(Student, ch.student_id)
    return f"{st.first_name} {st.last_name}".strip() if st else ""
