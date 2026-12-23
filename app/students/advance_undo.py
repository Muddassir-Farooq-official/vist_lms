"""Undo a semester move (Students -> More -> Advance semester), the same day it was made.

A move records who moved, from which semester, and the new-semester fees it charged (audit log
"student.semester_advanced_bulk", entity_id = the move's id). Undo puts each of those students back and cancels those
fees, unless the student has moved again since, or has already paid something on a fee the move charged: then the
student stays and is listed, to be put right by hand. Cancelling a fee normally needs a second person (owner
decision 10); here it is only the charges this same move created minutes or hours ago, unpaid, so the undo cancels
them itself and records each cancellation.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.models import AuditLog
from app.audit.service import AuditService
from app.core.clock import institute_today
from app.core.config import settings
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError

MOVED = "student.semester_advanced_bulk"
UNDONE = "student.semester_advance_undone"


def _local_date(at: datetime):
    return at.astimezone(ZoneInfo(settings.institute_timezone)).date()


async def _undone_ids(db: AsyncSession, since: datetime) -> set:
    rows = (await db.execute(select(AuditLog.entity_id).where(AuditLog.action == UNDONE, AuditLog.created_at >= since))).scalars()
    return set(rows)


async def last_undoable(db: AsyncSession, *, program_ids: set | None = None) -> dict | None:
    """The newest move made today that has not been undone (within the person's programs, if they are limited)."""
    from app.auth.models import User
    from app.programs.models import Program

    today = institute_today()
    rows = (await db.execute(select(AuditLog).where(AuditLog.action == MOVED, AuditLog.entity_id.is_not(None))
                             .order_by(AuditLog.created_at.desc()).limit(20))).scalars().all()
    rows = [r for r in rows if _local_date(r.created_at) == today]
    if not rows:
        return None
    undone = await _undone_ids(db, rows[-1].created_at)
    for r in rows:
        meta = r.log_metadata or {}
        if r.entity_id in undone or not meta.get("moved"):
            continue
        pid = meta.get("program_id")
        if program_ids is not None and (pid is None or uuid.UUID(pid) not in program_ids):
            continue
        program = "All programs"
        if pid:
            p = await db.get(Program, uuid.UUID(pid))
            program = f"{p.code} \u2014 {p.name}" if p else "A program"
        by = await db.get(User, r.actor_user_id) if r.actor_user_id else None
        return {"batch_id": r.entity_id, "at": r.created_at.astimezone(ZoneInfo(settings.institute_timezone)).strftime("%H:%M"),
                "by": by.username if by else None, "program": program, "from_semester": meta.get("from_semester"),
                "student_count": len(meta["moved"])}
    return None


async def undo(db: AsyncSession, batch_id: uuid.UUID, *, actor_id: uuid.UUID, program_ids: set | None = None) -> dict:
    from app.fees.assignment_service import FeeAssignmentService
    from app.fees.models import AssignmentStatus, FeeAssignment, FeeLedgerEntry, LedgerEntryType
    from app.students.models import Student

    row = (await db.execute(select(AuditLog).where(AuditLog.action == MOVED, AuditLog.entity_id == batch_id))).scalar_one_or_none()
    if row is None or not (row.log_metadata or {}).get("moved"):
        raise ResourceNotFoundError("That semester move was not found.")
    if _local_date(row.created_at) != institute_today():
        raise BusinessRuleViolationError("Only a move made today can be undone. Change those students one by one instead.")
    if batch_id in await _undone_ids(db, row.created_at):
        raise BusinessRuleViolationError("This move has already been undone.")
    meta = row.log_metadata
    pid = meta.get("program_id")
    if program_ids is not None and (pid is None or uuid.UUID(pid) not in program_ids):
        raise BusinessRuleViolationError("This move includes students outside your programs.")

    moved = {uuid.UUID(m["id"]): int(m["from"]) for m in meta["moved"]}
    fee_ids = [uuid.UUID(a) for a in meta.get("fee_assignments", [])]
    fees = list((await db.execute(select(FeeAssignment).where(FeeAssignment.id.in_(fee_ids)))).scalars()) if fee_ids else []
    paid = set()
    if fee_ids:
        paid_rows = (await db.execute(select(FeeLedgerEntry.fee_assignment_id).where(
            FeeLedgerEntry.fee_assignment_id.in_(fee_ids),
            FeeLedgerEntry.entry_type.in_([LedgerEntryType.CREDIT, LedgerEntryType.CREDIT_IN])).group_by(FeeLedgerEntry.fee_assignment_id)
            .having(func.sum(FeeLedgerEntry.amount) > 0))).scalars()
        paid = set(paid_rows)
    paid_students = {f.payer_id for f in fees if f.id in paid}
    fees_by_student: dict = {}
    for f in fees:
        fees_by_student.setdefault(f.payer_id, []).append(f)

    students = {s.id: s for s in (await db.execute(select(Student).where(Student.id.in_(list(moved))))).scalars()}
    service = FeeAssignmentService(db)
    restored, cancelled, kept = 0, 0, []
    for sid, was in moved.items():
        s = students.get(sid)
        if s is None:
            continue
        name = {"roll_number": s.roll_number, "name": f"{s.first_name} {s.last_name}"}
        if s.current_semester != was + 1:
            kept.append({**name, "reason": f"Now in semester {s.current_semester}: changed since the move"})
            continue
        if sid in paid_students:
            kept.append({**name, "reason": "Has already paid on the new semester's fee: put right by hand"})
            continue
        s.current_semester = was
        restored += 1
        for f in fees_by_student.get(sid, []):
            if f.status == AssignmentStatus.ACTIVE:
                await service.change_status(f.id, status=AssignmentStatus.CANCELLED, actor_id=actor_id, approved=True,
                                            reason="Semester move undone the same day")
                cancelled += 1
    await AuditService(db).log(actor_user_id=actor_id, action=UNDONE, entity_type="student", entity_id=batch_id,
                               metadata={"restored": restored, "kept": len(kept), "fees_cancelled": cancelled,
                                         "program_id": pid, "from_semester": meta.get("from_semester")})
    await db.flush()
    return {"restored": restored, "kept": kept[:200], "fees_cancelled": cancelled}
