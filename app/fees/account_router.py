"""The account views people actually use: my own fees, a student's account (staff), the challan PDF, scholarships/discounts, previous dues."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, File, UploadFile
from starlette.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.fees.batch_terms import shown_term
from app.auth.permissions import Permissions, Roles
from app.core.database import get_db
from app.core.dependencies import CurrentUser, get_current_user, require_any_permission, require_any_role, require_permission
from app.core.exceptions import AuthorizationError, ResourceNotFoundError
from app.employees.repository import EmployeeRepository
from app.fees.account_service import AccountService
from app.fees.challan_pdf import render_challan_pdf
from app.fees.assignment_service import ChallanService, FeeAssignmentService
from app.fees.models import (
    FeeAssignment,
    FeeLedgerEntry,
    FeeStructure,
    FeeType,
    LedgerEntryType,
    PayerType,
    ScholarshipKind,
    ScholarshipStatus,
)
from app.fees.payment_models import PaymentChallan
from app.fees.opening_balance_service import OpeningBalanceService
from app.fees.scholarship_service import OPENING_CODE, ScholarshipService
from app.students.repository import StudentRepository
from app.fees.schemas import PaymentDetails

router = APIRouter(prefix="/fees", tags=["fee-accounts"])
_STAFF = require_permission(Permissions.FEE_OFFICE)       # the Administrator and Accounts by default; can be given on Access control
_SECURITY_HEADERS = {"X-Content-Type-Options": "nosniff"}
MAX_CSV_BYTES = 2 * 1024 * 1024


async def _own_payer(db, user: CurrentUser) -> tuple[PayerType, uuid.UUID] | None:
    student = await StudentRepository(db).get_by_user_id(user.id)
    if student is not None:
        return PayerType.STUDENT, student.id
    employee = await EmployeeRepository(db).get_by_user_id(user.id)
    return (PayerType.EMPLOYEE, employee.id) if employee is not None else None


# ============================================================ account statements
@router.get("/accounts/me", summary="My own fee account: every fee, its installments and challans, discounts, payments and what is still due")
async def my_account(current_user: CurrentUser = Depends(require_permission(Permissions.FEE_VIEW)), db=Depends(get_db)) -> dict:
    own = await _own_payer(db, current_user)
    if own is None:
        raise AuthorizationError("This account has no fee record.")
    return await AccountService(db).build(own[0], own[1], staff_view=False)


@router.get("/accounts/students/{student_id}", summary="One student's whole fee account (admin and accounts office)")
async def student_account(student_id: uuid.UUID, current_user: CurrentUser = Depends(_STAFF), db=Depends(get_db)) -> dict:
    from app.students.permissions import assert_student_id_in_scope

    await assert_student_id_in_scope(db, current_user, student_id)       # limited to some programs: only their students
    return await AccountService(db).build(PayerType.STUDENT, student_id, staff_view=True)


class CombinedPart(BaseModel):
    assignment_id: uuid.UUID
    amount: float = Field(gt=0)


class CombinedPaymentIn(PaymentDetails):
    parts: list[CombinedPart] = Field(min_length=1, max_length=30)
    note: str | None = Field(default=None, max_length=200)


@router.post("/accounts/students/{student_id}/combined-payment", status_code=201,
             summary="One payment (one challan or slip) covering several of a student's fees: each fee gets its share and its own receipt")
async def combined_payment(student_id: uuid.UUID, payload: CombinedPaymentIn,
                           current_user: CurrentUser = Depends(require_permission(Permissions.PAYMENT_RECORD)), db=Depends(get_db)) -> dict:
    from app.fees.combined_payment import record_combined
    from app.students.permissions import assert_student_id_in_scope

    await assert_student_id_in_scope(db, current_user, student_id)
    return await record_combined(db, student_id=student_id, allocations=[(p.assignment_id, p.amount) for p in payload.parts], method=payload.method,
                                 reference=payload.reference, paid_on=payload.paid_on, note=payload.note, late_fine=payload.late_fine,
                                 late_fine_reason=payload.late_fine_reason, actor_id=current_user.id)


# ============================================================ the challan, as a printable PDF
async def _parent_of(db, current_user: CurrentUser, assignment) -> bool:
    """A parent may open their own child's challans and receipts."""
    from app.fees.models import PayerType
    from app.parents.models import ParentStudentLink

    return (Roles.PARENT in current_user.roles and assignment.payer_type == PayerType.STUDENT
            and await db.get(ParentStudentLink, (current_user.id, assignment.payer_id)) is not None)


@router.get("/challans/{challan_id}/pdf", summary="Download a challan as a PDF (the person it belongs to, or staff)")
async def challan_pdf(challan_id: uuid.UUID, current_user: CurrentUser = Depends(require_any_permission(Permissions.FEE_VIEW, Permissions.PARENT_VIEW)), db=Depends(get_db)) -> Response:
    challan = await db.get(PaymentChallan, challan_id)
    if challan is None:
        raise ResourceNotFoundError("Challan not found.")
    assignment = await db.get(FeeAssignment, challan.fee_assignment_id)
    if Permissions.FEE_OFFICE not in current_user.permissions:
        own = await _own_payer(db, current_user)
        if (own is None or (assignment.payer_type, assignment.payer_id) != own) and not await _parent_of(db, current_user, assignment):
            raise ResourceNotFoundError("Challan not found.")             # other people's challans are simply not there
    data = await challan_pdf_data(db, challan, assignment)
    return Response(content=await run_in_threadpool(render_challan_pdf, data), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="challan-{challan.consumer_number}.pdf"', **_SECURITY_HEADERS})


@router.get("/receipts/{entry_id}/pdf", summary="Download the receipt for one recorded payment (the person who paid, or staff)")
async def receipt_pdf(entry_id: uuid.UUID, current_user: CurrentUser = Depends(require_any_permission(Permissions.FEE_VIEW, Permissions.PARENT_VIEW)), db=Depends(get_db)) -> Response:
    from app.fees.receipt_pdf import render_receipt_pdf

    entry = await db.get(FeeLedgerEntry, entry_id)
    if entry is None or entry.entry_type not in (LedgerEntryType.CREDIT, LedgerEntryType.REFUND) or not entry.receipt_number:
        raise ResourceNotFoundError("Receipt not found.")
    assignment = await db.get(FeeAssignment, entry.fee_assignment_id)
    if Permissions.FEE_OFFICE not in current_user.permissions:
        own = await _own_payer(db, current_user)
        if (own is None or (assignment.payer_type, assignment.payer_id) != own) and not await _parent_of(db, current_user, assignment):
            raise ResourceNotFoundError("Receipt not found.")
    data = await receipt_pdf_data(db, entry, assignment)
    return Response(content=await run_in_threadpool(render_receipt_pdf, data), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="receipt-{entry.receipt_number}.pdf"', **_SECURITY_HEADERS})


async def challan_pdf_data(db, challan: PaymentChallan, assignment: FeeAssignment) -> dict:
    """What the challan PDF shows (shared with the WhatsApp document link, app/sms/whatsapp.py)."""
    entry = await db.get(FeeLedgerEntry, challan.fee_ledger_entry_id)
    structure = await db.get(FeeStructure, assignment.fee_structure_id)
    fee_type = await db.get(FeeType, structure.fee_type_id)
    concession = sum(float(e.amount) for e in (await db.execute(select(FeeLedgerEntry).where(
        FeeLedgerEntry.fee_assignment_id == assignment.id, FeeLedgerEntry.entry_type == LedgerEntryType.CONCESSION,
        FeeLedgerEntry.installment_number == entry.installment_number))).scalars())
    text = "Previous dues" if fee_type.code == OPENING_CODE else f"Installment {entry.installment_number} of {structure.installment_count}"
    data = {"consumer_number": challan.consumer_number, "due_date": challan.due_date, "fee_name": structure.name, "installment_text": text,
            "payer": await AccountService(db).payer(assignment.payer_type, assignment.payer_id), "payable": float(challan.amount),
            "charged": float(entry.amount), "concession": concession, "status": challan.status.value, "paid_on": challan.paid_at,
            "generated_on": challan.generated_at or datetime.now(timezone.utc), "late_fee_per_day": float(structure.late_fee_per_day) if structure.late_fee_per_day else None,
            "late_fee_once": bool(getattr(structure, "late_fee_once", False))}
    from app.school.fees import voucher_lines

    lines = await voucher_lines(db, entry.id)                   # School mode: the voucher's items (tuition, transport ...)
    if lines:
        data["installment_text"], data["items"] = lines["title"], lines["items"]
    return data

async def receipt_pdf_data(db, entry: FeeLedgerEntry, assignment: FeeAssignment) -> dict:
    """What the receipt PDF shows (shared with the WhatsApp document link)."""
    from app.core.config import settings

    structure = await db.get(FeeStructure, assignment.fee_structure_id)
    data = {"institute": settings.app_name, "receipt_number": entry.receipt_number, "paid_on": entry.paid_on, "recorded_on": entry.created_at.date(),
            "payer": await AccountService(db).payer(assignment.payer_type, assignment.payer_id), "fee_name": structure.name,
            "term_label": shown_term(assignment, structure), "amount": float(entry.amount), "method": entry.payment_method,
            "reference": entry.payment_reference, "description": entry.description,
            "kind": "refund" if entry.entry_type == LedgerEntryType.REFUND else "receipt",
            "void": entry.entry_type == LedgerEntryType.CREDIT and await ChallanService(db).payment_is_reversed(entry.id)}
    if entry.entry_type == LedgerEntryType.CREDIT:          # moved to the right fee: the receipt keeps its number, names that fee
        from app.fees.move_payment import moved_to

        landed = await moved_to(db, entry.id)
        if landed is not None:
            target = await db.get(FeeAssignment, landed.fee_assignment_id)
            target_structure = await db.get(FeeStructure, target.fee_structure_id)
            data["fee_name"], data["term_label"] = target_structure.name, shown_term(target, target_structure)
            data["description"] = f"{entry.description or ''} — moved from {structure.name} on {landed.created_at:%d %b %Y}".strip(" —")
    return data


# ============================================================ advance credit
class MoveCreditIn(BaseModel):
    from_assignment_id: uuid.UUID
    to_assignment_id: uuid.UUID
    amount: float | None = Field(default=None, gt=0, le=100_000_000)     # empty = as much as possible
    note: str | None = Field(default=None, max_length=200)


@router.post("/accounts/credit/move", summary="Use advance credit on one fee to pay another fee of the same person (accounts office)")
async def move_credit_route(payload: MoveCreditIn, current_user: CurrentUser = Depends(require_permission(Permissions.PAYMENT_RECORD)), db=Depends(get_db)) -> dict:
    from app.fees.assignment_service import move_credit

    return await move_credit(db, from_assignment_id=payload.from_assignment_id, to_assignment_id=payload.to_assignment_id, amount=payload.amount,
                             actor_id=current_user.id, note=payload.note)


# ============================================================ scholarships and discounts
class ScholarshipIn(BaseModel):
    student_id: uuid.UUID
    name: str = Field(min_length=3, max_length=120)
    kind: ScholarshipKind
    value: float = Field(gt=0)
    fee_structure_id: uuid.UUID | None = None       # a single fee only (a discount); empty = every fee, now and in future (a scholarship)
    fee_type_id: uuid.UUID | None = None            # or one kind of fee (e.g. Tuition) in every semester; not together with fee_structure_id
    auto_apply: bool = True
    valid_from: date | None = None
    valid_until: date | None = None
    reason: str = Field(min_length=5, max_length=500)


@router.get("/scholarships", summary="Scholarships and discounts (admin and accounts office)")
async def list_scholarships(student_id: uuid.UUID | None = None, status: ScholarshipStatus | None = None, current_user: CurrentUser = Depends(_STAFF), db=Depends(get_db)) -> list[dict]:
    return await ScholarshipService(db).listing(student_id=student_id, status=status)


@router.post("/scholarships", status_code=201, summary="Give a scholarship or discount (an administrator's is final; the accounts office proposes and an administrator approves)")
async def grant_scholarship(payload: ScholarshipIn, current_user: CurrentUser = Depends(require_any_permission(Permissions.SCHOLARSHIP_MANAGE, Permissions.SCHOLARSHIP_PROPOSE)),
                            db=Depends(get_db)) -> dict:
    from fastapi.responses import JSONResponse

    from app.approvals.models import ApprovalRequest
    from app.approvals.service import pending_response

    s, applied = await ScholarshipService(db).grant(student_id=payload.student_id, name=payload.name.strip(), kind=payload.kind, value=payload.value, fee_structure_id=payload.fee_structure_id,
                                                    fee_type_id=payload.fee_type_id, auto_apply=payload.auto_apply, valid_from=payload.valid_from, valid_until=payload.valid_until, reason=payload.reason.strip(), actor_id=current_user.id)
    if isinstance(s, ApprovalRequest):
        return JSONResponse(status_code=202, content=pending_response(s))
    return {"id": s.id, "status": s.status, "applied": applied}


class ScholarshipEndIn(BaseModel):
    end_date: date | None = None                     # last day it covers (default today); later installments lose the discount
    reason: str | None = Field(default=None, max_length=500)


@router.post("/scholarships/{scholarship_id}/end", summary="End a scholarship or discount: installments due after the end date lose the discount unless already paid in full")
async def end_scholarship(scholarship_id: uuid.UUID, payload: ScholarshipEndIn | None = None,
                          current_user: CurrentUser = Depends(require_permission(Permissions.SCHOLARSHIP_MANAGE)), db=Depends(get_db)) -> dict:
    payload = payload or ScholarshipEndIn()
    return await ScholarshipService(db).end(scholarship_id, actor_id=current_user.id, end_date=payload.end_date, reason=payload.reason)


class ScholarshipEditIn(BaseModel):
    """Only the fields sent are changed. `note` says why (kept on record)."""
    name: str | None = Field(default=None, min_length=3, max_length=120)
    kind: ScholarshipKind | None = None
    value: float | None = Field(default=None, gt=0)
    fee_structure_id: uuid.UUID | None = None
    fee_type_id: uuid.UUID | None = None
    auto_apply: bool | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    reason: str | None = Field(default=None, min_length=5, max_length=500)
    note: str = Field(min_length=5, max_length=500)


@router.patch("/scholarships/{scholarship_id}", summary="Change a running scholarship (a change that gives more, asked by someone who cannot decide, waits for an administrator)")
async def edit_scholarship(scholarship_id: uuid.UUID, payload: ScholarshipEditIn,
                           current_user: CurrentUser = Depends(require_any_permission(Permissions.SCHOLARSHIP_MANAGE, Permissions.SCHOLARSHIP_PROPOSE)),
                           db=Depends(get_db)) -> dict:
    from fastapi.responses import JSONResponse

    from app.approvals.models import ApprovalRequest
    from app.approvals.service import pending_response

    sent = payload.model_fields_set - {"note"}
    changes = {k: getattr(payload, k) for k in sent}
    for k in ("name", "kind", "value", "auto_apply", "valid_from", "reason"):     # these cannot be emptied
        if k in changes and changes[k] is None:
            changes.pop(k)
    # The accounts office only proposes: every change it makes waits for an administrator.
    s, summary = await ScholarshipService(db).update(scholarship_id, changes, actor_id=current_user.id, note=payload.note,
                                                     always_ask=Permissions.SCHOLARSHIP_MANAGE not in current_user.permissions)
    if isinstance(s, ApprovalRequest):
        return JSONResponse(status_code=202, content=pending_response(s))
    return {"id": s.id, "status": s.status, **summary}


@router.get("/scholarships/reset-preview", summary="What 'remove all discounts' would do (nothing is saved)")
async def reset_scholarships_preview(current_user: CurrentUser = Depends(require_permission(Permissions.SCHOLARSHIP_MANAGE)), db=Depends(get_db)) -> dict:
    sp = await db.begin_nested()                     # worked out for real inside a savepoint, then thrown away
    try:
        rows = await ScholarshipService(db).reset_all(actor_id=current_user.id, note="preview")
    finally:
        await sp.rollback()
    return _reset_summary(rows) | {"waiting_requests": await _waiting_scholarship_requests(db)}


class ScholarshipResetIn(BaseModel):
    confirm: str                                     # must be RESET
    note: str = Field(min_length=5, max_length=500)


@router.post("/scholarships/reset", summary="Remove all discounts: every scholarship ends; unpaid installments go back to the full amount; paid ones keep theirs")
async def reset_scholarships(payload: ScholarshipResetIn, current_user: CurrentUser = Depends(require_permission(Permissions.SCHOLARSHIP_MANAGE)),
                             db=Depends(get_db)) -> dict:
    from app.core.exceptions import BusinessRuleViolationError

    if payload.confirm.strip().upper() != "RESET":
        raise BusinessRuleViolationError("Type RESET to confirm.")
    if await _waiting_scholarship_requests(db):
        raise BusinessRuleViolationError("Some scholarship requests still wait on the Approvals page. Approve or reject them first.")
    rows = await ScholarshipService(db).reset_all(actor_id=current_user.id, note=payload.note.strip())
    return _reset_summary(rows)


async def _waiting_scholarship_requests(db) -> int:
    from sqlalchemy import func, select

    from app.approvals.models import ApprovalRequest

    return (await db.execute(select(func.count()).select_from(ApprovalRequest).where(
        ApprovalRequest.kind.in_(["SCHOLARSHIP", "SCHOLARSHIP_EDIT"]), ApprovalRequest.status == "REQUESTED"))).scalar_one()


def _reset_summary(rows: list[dict]) -> dict:
    return {"scholarships": len(rows), "running": sum(1 for r in rows if r["status_before"] == "ACTIVE"),
            "removed_from_unpaid": round(sum(r["removed_from_unpaid"] for r in rows), 2),
            "kept_on_paid": round(sum(r["kept_on_paid_installments"] for r in rows), 2),
            "students": len({r["roll_number"] + r["student"] for r in rows if r["removed_from_unpaid"] > 0}),
            "rows": [r for r in rows if r["removed_from_unpaid"] > 0 or r["status_before"] == "ACTIVE"]}


# ============================================================ previous dues (opening balances)
class OpeningBalanceIn(BaseModel):
    student_id: uuid.UUID
    amount: Decimal = Field(gt=0)
    due_date: date
    note: str | None = Field(default=None, max_length=300)


@router.post("/opening-balances", status_code=201, summary="Record what one student already owed before this system (accounts office)")
async def add_opening_balance(payload: OpeningBalanceIn, current_user: CurrentUser = Depends(require_permission(Permissions.OPENING_BALANCE_ADD)), db=Depends(get_db)) -> dict:
    return await OpeningBalanceService(db).add(student_id=payload.student_id, amount=payload.amount, due_date=payload.due_date, note=payload.note, actor_id=current_user.id)


@router.get("/opening-balances", summary="Previous-dues entries, newest first, with what is still owed on each (admin and accounts office)")
async def list_opening_balances(q: str | None = None, current_user: CurrentUser = Depends(_STAFF), db=Depends(get_db)) -> list[dict]:
    return await OpeningBalanceService(db).listing(q=q)


class CancelOpeningIn(BaseModel):
    reason: str = Field(min_length=5, max_length=255)


@router.post("/opening-balances/{ledger_entry_id}/cancel", summary="Cancel a previous-dues entry typed in by mistake (what is still owed on it is written off)")
async def cancel_opening_balance(ledger_entry_id: uuid.UUID, payload: CancelOpeningIn, current_user: CurrentUser = Depends(require_permission(Permissions.FEE_MANAGE)),
                                 db=Depends(get_db)) -> dict:
    from fastapi.responses import JSONResponse

    from app.approvals.service import gate, pending_response

    entry = await db.get(FeeLedgerEntry, ledger_entry_id)
    if entry is not None and entry.entry_type == LedgerEntryType.DEBIT:
        # Writing off previous dues: an administrator's is final; anyone else's waits for one (approval rules may say otherwise).
        req = await gate(db, kind="PREVIOUS_DUES_CANCEL", actor_id=current_user.id, target_id=entry.id, amount=float(entry.amount), reason=payload.reason,
                         payload={"ledger_entry_id": entry.id, "reason": payload.reason},
                         summary=f"Write off previous dues of Rs. {float(entry.amount):,.0f} ({entry.description or 'previous dues'})"[:300])
        if req is not None:
            return JSONResponse(status_code=202, content=pending_response(req))
    return await OpeningBalanceService(db).cancel_entry(ledger_entry_id, reason=payload.reason, actor_id=current_user.id)


async def _csv(file: UploadFile) -> bytes:
    content = await file.read(MAX_CSV_BYTES + 1)
    if len(content) > MAX_CSV_BYTES:
        from app.core.exceptions import BusinessRuleViolationError

        raise BusinessRuleViolationError("That file is too large (2 MB at most).")
    return content


@router.post("/opening-balances/check", summary="Check a CSV of previous dues without saving anything (roll_number, amount, due_date, note)")
async def check_opening_csv(file: UploadFile = File(...), current_user: CurrentUser = Depends(require_permission(Permissions.OPENING_BALANCE_ADD)), db=Depends(get_db)) -> list[dict]:
    return await OpeningBalanceService(db).check_csv(await _csv(file))


@router.post("/opening-balances/import", summary="Import a CSV of previous dues (every row must be valid)")
async def import_opening_csv(file: UploadFile = File(...), current_user: CurrentUser = Depends(require_permission(Permissions.OPENING_BALANCE_ADD)), db=Depends(get_db)) -> dict:
    return await OpeningBalanceService(db).import_csv(await _csv(file), actor_id=current_user.id, commit=True)