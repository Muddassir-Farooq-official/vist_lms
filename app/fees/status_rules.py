"""What happens to a student's fees when their status changes (owner decisions 4 and 6, audit FIN-13).

- Suspended or dropped: late fees stop counting from that day (FeeAssignment.late_fee_paused_from). Made active again:
  they count again from that day (late_fee_paused_until); the days in between never carry a late fee.
- Dropped (left the institute): every installment not yet due is cancelled, unless the office keeps them for this
  student. Anything already due stays owed. Cancelling is a CONCESSION row per installment (the ledger is never edited),
  so it shows on the statement and can be traced in the audit log.
- Withdrawn from one course: the same, for that course's own fee only.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.clock import institute_today
from app.fees.models import AssignmentStatus, FeeAssignment, FeeLedgerEntry, FeeStructure, LedgerEntryType, PayerType

CANCEL_PREFIX = "Cancelled: not yet due when"


async def _active_student_fees(session: AsyncSession, student_id: uuid.UUID) -> list[FeeAssignment]:
    return list((await session.execute(select(FeeAssignment).where(
        FeeAssignment.payer_type == PayerType.STUDENT, FeeAssignment.payer_id == student_id, FeeAssignment.status == AssignmentStatus.ACTIVE))).scalars())


async def cancel_future_installments(session: AsyncSession, assignment: FeeAssignment, *, after: date, why: str, actor_id) -> float:
    """Cancel what is still unpaid on installments due after `after`. Returns the total cancelled."""
    from app.fees.assignment_service import FeeStatusCalculator, late_pause, lock_assignment, sync_challans
    from app.fees.repository import FeeAssignmentRepository

    assignment = await lock_assignment(session, assignment.id)
    if assignment.status != AssignmentStatus.ACTIVE:
        return 0.0
    entries = await FeeAssignmentRepository(session).get_ledger(assignment.id)
    now, total = datetime.now(timezone.utc), 0.0
    for r in FeeStatusCalculator.installments(entries, None, pause=late_pause(assignment)):
        if r["due_date"] is None or r["due_date"] <= after or r["remaining"] <= 0.005:
            continue
        session.add(FeeLedgerEntry(fee_assignment_id=assignment.id, entry_type=LedgerEntryType.CONCESSION, amount=r["remaining"],
                                   installment_number=r["installment_number"], related_entry_id=r["ledger_entry_id"],
                                   description=f"{CANCEL_PREFIX} {why}"[:255], created_by=actor_id, created_at=now))
        total += r["remaining"]
    if total:
        await session.flush()
        await sync_challans(session, assignment)
        await AuditService(session).log(actor_user_id=actor_id, action="fee.future_installments_cancelled", entity_type="fee_assignment",
                                        entity_id=assignment.id, metadata={"amount": round(total, 2), "after": after.isoformat(), "why": why})
    return round(total, 2)


async def apply_student_status(session: AsyncSession, student_id: uuid.UUID, *, old_status, new_status, actor_id, keep_future_fees: bool = False,
                               reason: str | None = None) -> dict:
    from app.students.models import StudentStatus

    today = institute_today()
    out = {"paused": 0, "resumed": 0, "cancelled": 0.0}
    for a in await _active_student_fees(session, student_id):
        if new_status in (StudentStatus.SUSPENDED, StudentStatus.DROPPED):
            if a.late_fee_paused_from is None or a.late_fee_paused_until is not None:
                a.late_fee_paused_from, a.late_fee_paused_until = today, None
                out["paused"] += 1
        elif new_status == StudentStatus.ACTIVE and a.late_fee_paused_from is not None and a.late_fee_paused_until is None:
            a.late_fee_paused_until = today
            out["resumed"] += 1
        if new_status == StudentStatus.DROPPED and not keep_future_fees:
            out["cancelled"] += await cancel_future_installments(session, a, after=today, why=f"the student left on {today:%d %b %Y}", actor_id=actor_id)
    await session.flush()
    if any(out.values()) or keep_future_fees:
        await AuditService(session).log(actor_user_id=actor_id, action="fee.status_rules_applied", entity_type="student", entity_id=student_id,
                                        metadata={**out, "new_status": new_status.value, "kept_future_fees": keep_future_fees, "reason": reason})
    return out


async def cancel_course_fee_after_withdrawal(session: AsyncSession, enrollment, *, actor_id) -> float:
    rows = (await session.execute(select(FeeAssignment, FeeStructure).join(FeeStructure, FeeStructure.id == FeeAssignment.fee_structure_id).where(
        FeeAssignment.enrollment_id == enrollment.id, FeeAssignment.status == AssignmentStatus.ACTIVE))).all()
    total = 0.0
    today = institute_today()
    for a, structure in rows:
        total += await cancel_future_installments(session, a, after=today, why=f"withdrew from the course on {today:%d %b %Y}", actor_id=actor_id)
    return total


async def missed_while_suspended(session: AsyncSession, student_id: uuid.UUID) -> list[dict]:
    """Class fees assigned in bulk while this student was suspended (bulk assignment covers active students only), that
    they still do not have. Listed when the suspension is lifted, so the office can assign them with one click."""
    from app.fees.models import FeeStructureProgram, FeeStructureSemester, FeeStructureStatus
    from app.students.models import Student, StudentStatus, StudentStatusHistory

    s = await session.get(Student, student_id)
    if s is None:
        return []
    hist = list((await session.execute(select(StudentStatusHistory).where(StudentStatusHistory.student_id == student_id)
                                       .order_by(StudentStatusHistory.changed_at))).scalars())
    windows, start = [], None
    for h in hist:
        if h.new_status == StudentStatus.SUSPENDED:
            start = h.changed_at
        elif start is not None:
            windows.append((start, h.changed_at))
            start = None
    if start is not None:
        windows.append((start, datetime.now(timezone.utc)))
    if not windows:
        return []
    have = set((await session.execute(select(FeeAssignment.fee_structure_id).where(FeeAssignment.payer_type == PayerType.STUDENT,
                                                                                   FeeAssignment.payer_id == student_id))).scalars())
    out = []
    for fs in (await session.execute(select(FeeStructure).where(FeeStructure.status == FeeStructureStatus.ACTIVE, FeeStructure.applies_to_students.is_(True),
                                                                 FeeStructure.course_id.is_(None), FeeStructure.activated_at.is_not(None)))).scalars():
        if fs.id in have or not any(a <= fs.activated_at <= b for a, b in windows):
            continue
        progs = set((await session.execute(select(FeeStructureProgram.program_id).where(FeeStructureProgram.fee_structure_id == fs.id))).scalars())
        sems = set((await session.execute(select(FeeStructureSemester.semester_number).where(FeeStructureSemester.fee_structure_id == fs.id))).scalars())
        if (progs and s.program_id not in progs) or (sems and s.current_semester not in sems):
            continue
        out.append({"fee_structure_id": fs.id, "name": fs.name, "term": fs.term_label, "total": float(fs.total_amount), "assigned_on": fs.activated_at})
    return out


async def assign_missed(session: AsyncSession, student_id: uuid.UUID, structure_ids: list[uuid.UUID], *, actor_id: uuid.UUID) -> int:
    from app.core.exceptions import ValidationAppError
    from app.fees.service import FeeStructureService

    allowed = {x["fee_structure_id"] for x in await missed_while_suspended(session, student_id)}
    svc = FeeStructureService(session)
    n = 0
    for sid in dict.fromkeys(structure_ids):
        if sid not in allowed:
            raise ValidationAppError("A chosen fee is not one this student missed while suspended.")
        fs = await session.get(FeeStructure, sid)
        a = FeeAssignment(fee_structure_id=fs.id, payer_type=PayerType.STUDENT, payer_id=student_id)
        session.add(a)
        await session.flush()
        await svc._generate_installments(a, fs, actor_id=actor_id)
        n += 1
    if n:
        await AuditService(session).log(actor_user_id=actor_id, action="fee.missed_while_suspended_assigned", entity_type="student", entity_id=student_id,
                                        metadata={"structures": [str(x) for x in structure_ids]})
    return n


# ---------------------------------------------------------------------- leaving: the office picks what to cancel
LEAVE_PREFIX = "Cancelled when the student left"


async def leaving_dues(session: AsyncSession, student_id: uuid.UUID) -> dict:
    """Everything a student still owes, for the Drop dialog: each fee with something unpaid on it (due or not, plus
    the late fee built up on it) and each unpaid fine (hostel, transport, library, late fees already posted ...)."""
    from app.fees.assignment_service import FeeStatusCalculator, late_pause, late_rate
    from app.fines.models import Fine, FinePayerType, FineStatus

    today = institute_today()
    fees = []
    rows = (await session.execute(select(FeeAssignment, FeeStructure).join(FeeStructure, FeeStructure.id == FeeAssignment.fee_structure_id).where(
        FeeAssignment.payer_type == PayerType.STUDENT, FeeAssignment.payer_id == student_id, FeeAssignment.status == AssignmentStatus.ACTIVE)
        .order_by(FeeStructure.name))).all()
    for a, structure in rows:
        entries = list((await session.execute(select(FeeLedgerEntry).where(FeeLedgerEntry.fee_assignment_id == a.id))).scalars())
        inst = FeeStatusCalculator.installments(entries, late_rate(structure), pause=late_pause(a))
        owed = round(sum(r["remaining"] for r in inst), 2)
        late = round(sum(max(r["late_fee"] - r["late_fee_posted"], 0.0) for r in inst), 2)
        if owed <= 0.005 and late <= 0.005:
            continue
        due = round(sum(r["remaining"] for r in inst if r["due_date"] and r["due_date"] <= today), 2)
        fees.append({"id": a.id, "name": structure.name, "term": a.term_label or structure.term_label,
                     "charged": round(sum(r["charged"] for r in inst), 2), "paid": round(sum(r["paid"] for r in inst), 2),
                     "owed": owed, "due_now": due, "not_yet_due": round(owed - due, 2), "late_fee": late})
    fines = [{"id": f.id, "reason": f.reason, "amount": float(f.amount), "source": f.source.value, "awaiting_approval": f.status == FineStatus.PENDING_APPROVAL}
             for f in (await session.execute(select(Fine).where(Fine.payer_type == FinePayerType.STUDENT, Fine.payer_id == student_id,
                                                                Fine.status.in_((FineStatus.PENDING, FineStatus.PENDING_APPROVAL)))
                                             .order_by(Fine.issued_at))).scalars()]
    return {"fees": fees, "fines": fines,
            "total": round(sum(f["owed"] + f["late_fee"] for f in fees) + sum(f["amount"] for f in fines if not f["awaiting_approval"]), 2)}


async def check_leaving_ids(session: AsyncSession, student_id: uuid.UUID, *, fee_ids, fine_ids) -> None:
    """Refuse before anything changes when a ticked fee or fine is not an open one of this student."""
    from app.core.exceptions import BusinessRuleViolationError
    from app.fines.models import Fine, FinePayerType, FineStatus

    for fid in fee_ids or []:
        a = await session.get(FeeAssignment, fid)
        if a is None or a.payer_type != PayerType.STUDENT or a.payer_id != student_id or a.status != AssignmentStatus.ACTIVE:
            raise BusinessRuleViolationError("One of the ticked fees is not an open fee of this student. Open the dialog again.")
    for fid in fine_ids or []:
        f = await session.get(Fine, fid)
        if f is None or f.payer_type != FinePayerType.STUDENT or f.payer_id != student_id or f.status not in (FineStatus.PENDING, FineStatus.PENDING_APPROVAL):
            raise BusinessRuleViolationError("One of the ticked fines is not an open fine of this student. Open the dialog again.")


async def cancel_on_leaving(session: AsyncSession, student_id: uuid.UUID, *, fee_ids: list[uuid.UUID], fine_ids: list[uuid.UUID],
                            why: str, actor_id) -> dict:
    """Cancel what the office ticked when the student left. A fee: every installment's unpaid part (due or not) is
    cancelled with a CONCESSION row, and the late fee built up on it is closed off; money already paid on it stays
    received. A fine: waived (or, if it was still waiting for approval, turned down). Ticked ids that do not belong to
    this student, or are no longer open, are refused."""
    from app.core.exceptions import BusinessRuleViolationError
    from app.fees.assignment_service import FeeStatusCalculator, late_pause, late_rate, lock_assignment, sync_challans
    from app.fees.repository import FeeAssignmentRepository
    from app.fines.models import Fine, FinePayerType, FineStatus
    from app.fines.service import FineService

    why = (why or "").strip()[:150]
    note = f"{LEAVE_PREFIX} on {institute_today():%d %b %Y}" + (f": {why}" if why else "")
    out = {"fees": 0, "fees_amount": 0.0, "late_fee_amount": 0.0, "fines": 0, "fines_amount": 0.0}
    for fid in dict.fromkeys(fee_ids):
        a = await session.get(FeeAssignment, fid)
        if a is None or a.payer_type != PayerType.STUDENT or a.payer_id != student_id or a.status != AssignmentStatus.ACTIVE:
            raise BusinessRuleViolationError("One of the ticked fees is not an open fee of this student. Open the dialog again.")
        a = await lock_assignment(session, fid)
        structure = await session.get(FeeStructure, a.fee_structure_id)
        entries = await FeeAssignmentRepository(session).get_ledger(a.id)
        now, amount = datetime.now(timezone.utc), 0.0
        for r in FeeStatusCalculator.installments(entries, None, pause=late_pause(a)):
            if r["remaining"] <= 0.005:
                continue
            session.add(FeeLedgerEntry(fee_assignment_id=a.id, entry_type=LedgerEntryType.CONCESSION, amount=r["remaining"],
                                       installment_number=r["installment_number"], related_entry_id=r["ledger_entry_id"],
                                       description=note[:255], created_by=actor_id, created_at=now))
            amount += r["remaining"]
        await session.flush()
        # The late fee built up until today is not owed either: mark it as dealt with on each installment.
        late = 0.0
        entries = await FeeAssignmentRepository(session).get_ledger(a.id)
        debits = {e.id: e for e in entries if e.entry_type == LedgerEntryType.DEBIT}
        for r in FeeStatusCalculator.installments(entries, late_rate(structure), pause=late_pause(a)):
            left = r["late_fee"] - r["late_fee_posted"]
            if left > 0.005 and r["ledger_entry_id"] in debits:
                debits[r["ledger_entry_id"]].late_fee_charged_amount = r["late_fee"]
                late += left
        await session.flush()
        await sync_challans(session, a)
        await AuditService(session).log(actor_user_id=actor_id, action="fee.cancelled_on_leaving", entity_type="fee_assignment", entity_id=a.id,
                                        metadata={"student_id": str(student_id), "amount": round(amount, 2), "late_fee_written_off": round(late, 2), "why": why})
        out["fees"] += 1
        out["fees_amount"] += amount
        out["late_fee_amount"] += late
    fines = FineService(session)
    for fid in dict.fromkeys(fine_ids):
        f = await session.get(Fine, fid)
        if f is None or f.payer_type != FinePayerType.STUDENT or f.payer_id != student_id or f.status not in (FineStatus.PENDING, FineStatus.PENDING_APPROVAL):
            raise BusinessRuleViolationError("One of the ticked fines is not an open fine of this student. Open the dialog again.")
        if f.status == FineStatus.PENDING_APPROVAL:
            await fines.reject(f.id, actor_id=actor_id, note=note)
        else:
            await fines.waive(f.id, actor_id=actor_id, note=note)
            out["fines_amount"] += float(f.amount)
        out["fines"] += 1
    return {k: round(v, 2) if isinstance(v, float) else v for k, v in out.items()}
