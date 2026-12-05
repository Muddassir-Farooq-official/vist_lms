"""One payment covering several fees of one student: e.g. a single manual challan (from before this system, or a bank
slip) that paid tuition, clinical and retention together. Each fee gets its own payment and receipt, all with the same
date, method and the challan / slip number (marked "part 1 of 3", ...), so every fee's balance, the day book and the bank
reconciliation stay right. All or nothing: if any part is refused, nothing is recorded."""
from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BusinessRuleViolationError


async def record_combined(session: AsyncSession, *, student_id: uuid.UUID, allocations: list[tuple[uuid.UUID, float]], method, reference: str | None,
                          paid_on: date | None, note: str | None, late_fine: str | None, late_fine_reason: str | None, actor_id: uuid.UUID) -> dict:
    from app.fees.assignment_service import FeeAssignmentService
    from app.fees.models import FeeAssignment, PayerType
    from app.fees.references import refuse_reused_reference
    from app.fees.schemas import RecordPaymentRequest

    parts = [(a, round(float(x), 2)) for a, x in allocations if round(float(x), 2) > 0]
    if not parts:
        raise BusinessRuleViolationError("Enter how much of the payment goes to each fee.")
    if len({a for a, _ in parts}) != len(parts):
        raise BusinessRuleViolationError("Each fee can appear only once.")
    for aid, _ in parts:
        a = await session.get(FeeAssignment, aid)
        if a is None or a.payer_type != PayerType.STUDENT or a.payer_id != student_id:
            raise BusinessRuleViolationError("Every fee must belong to this student.")
    ref = (reference or "").strip() or None
    await refuse_reused_reference(session, ref, getattr(method, "value", method))      # the slip / challan number, once
    svc, n, receipts = FeeAssignmentService(session), len(parts), []
    what = "Combined payment" + (f": {note.strip()}" if (note or "").strip() else "")
    async with session.begin_nested():               # all or nothing, even inside a longer transaction
        for i, (aid, amount) in enumerate(parts, 1):
            part_ref = (f"{ref} part {i} of {n}" if n > 1 else ref)[:100] if ref else None
            entry = await svc.record_payment(aid, RecordPaymentRequest(amount=amount, method=method, reference=part_ref, paid_on=paid_on,
                                                                        late_fine=late_fine, late_fine_reason=late_fine_reason, description=what[:255]),
                                             actor_id=actor_id, may_remove_fine=True)
            receipts.append({"assignment_id": aid, "amount": amount, "receipt_number": entry.receipt_number, "entry_id": entry.id})
    return {"total": round(sum(x for _, x in parts), 2), "receipts": receipts}
