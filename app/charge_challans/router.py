"""Hostel / mess / transport challans: the student's own (with the printable challan), and the accounts office's list and
counter payment."""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.auth.permissions import Permissions
from app.core.database import get_db
from app.core.dependencies import CurrentUser, get_current_user, require_permission
from app.core.exceptions import ResourceNotFoundError

router = APIRouter(prefix="/charge-challans", tags=["hostel / transport challans"])
manage = require_permission(Permissions.FINE_MANAGE)


def _svc(db):
    from app.charge_challans.service import ChargeChallanService

    return ChargeChallanService(db)


async def _my_student_id(db, user: CurrentUser) -> uuid.UUID | None:
    from app.students.models import Student

    return (await db.execute(select(Student.id).where(Student.user_id == user.id))).scalar_one_or_none()


@router.get("/me", summary="My hostel / mess / transport challans (student)")
async def mine(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> list[dict]:
    sid = await _my_student_id(db, current_user)
    return await _svc(db).for_student(sid) if sid else []


@router.get("", summary="Hostel / mess / transport challans, by month and status (accounts)")
async def listing(month: date | None = None, status: str | None = None, current_user: CurrentUser = Depends(manage), db=Depends(get_db)) -> list[dict]:
    return await _svc(db).listing(month, status)


@router.get("/{challan_id}/pdf", summary="The printable challan (bank, institute and student copies)")
async def pdf(challan_id: uuid.UUID, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> Response:
    from starlette.concurrency import run_in_threadpool

    from app.fees.challan_pdf import render_challan_pdf
    from app.students.models import Student

    svc = _svc(db)
    ch = await svc.get(challan_id)
    if Permissions.FINE_MANAGE not in (current_user.permissions or []) and ch.student_id != await _my_student_id(db, current_user):
        raise ResourceNotFoundError("Challan not found.")
    await svc.sync(ch)
    d = await svc.out(ch)
    st = await db.get(Student, ch.student_id)
    pending = [c for c in d["charges"] if c["status"] == "PENDING"]
    doc = {"consumer_number": ch.consumer_number, "payer": {"name": f"{st.first_name} {st.last_name}".strip(), "identifier": st.roll_number},
           "fee_name": "Hostel / mess / transport", "installment_text": d["label"], "items": [(c["reason"][:46], c["amount"]) for c in (pending or d["charges"])],
           "charged": d["due"], "concession": 0, "payable": d["due"] if ch.status == "PENDING" else d["amount"], "due_date": ch.due_date,
           "status": "PAID" if ch.status != "PENDING" else "PENDING", "paid_on": ch.paid_at.date() if ch.paid_at else None, "generated_on": date.today()}
    body = await run_in_threadpool(render_challan_pdf, doc)
    return Response(content=body, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="challan-{ch.consumer_number}.pdf"'})


class PayIn(BaseModel):
    method: str = Field(default="CASH", max_length=20)
    reference: str | None = Field(default=None, max_length=60)
    paid_on: date | None = None


@router.post("/{challan_id}/pay", summary="Paid at the counter (or a bank slip brought in): every charge on it is paid, each with a receipt (accounts)")
async def pay(challan_id: uuid.UUID, payload: PayIn, current_user: CurrentUser = Depends(manage), db=Depends(get_db)) -> dict:
    svc = _svc(db)
    ch = await svc.get(challan_id)
    receipts = await svc.pay(ch, method=payload.method, reference=payload.reference, paid_on=payload.paid_on, actor_id=current_user.id)
    return {**(await svc.out(ch)), "receipts": receipts}
