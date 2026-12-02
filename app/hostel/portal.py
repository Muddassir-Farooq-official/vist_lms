"""What a student (or their parent) sees about the hostel: their room and bed, the agreed rent and mess, earlier rooms,
and every monthly hostel / mess / transport charge with whether it is paid and its receipt.

The charges are the HOSTEL / TRANSPORT entries in the student's dues (app/fines; app/hostel/service.charge_stay and
app/monthly_charges). They are paid at the accounts office like any due and then carry a receipt number; paid ones show
in Accounts as income.
"""
from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.fines.models import MONTHLY_SOURCES, Fine, FinePayerType, FineStatus
from app.hostel.models import HostelCharge, HostelRoom, HostelStay

KIND_TEXT = {"RENT": "Hostel rent", "MESS": "Mess", "TRANSPORT": "Transport"}


def _f(v) -> float:
    return round(float(v or 0), 2)


async def student_hostel(session: AsyncSession, student_id: uuid.UUID, *, receipt_base: str) -> dict:
    """receipt_base: where a paid charge's receipt is downloaded, + "<fine_id>.pdf"-style suffix added per row."""
    from app.monthly_charges.models import ChargeLine

    stays = (await session.execute(select(HostelStay, HostelRoom).join(HostelRoom, HostelRoom.id == HostelStay.room_id)
                                   .where(HostelStay.student_id == student_id).order_by(HostelStay.start_date.desc()))).all()
    current = next(((st, r) for st, r in stays if st.end_date is None), None)
    fines = list((await session.execute(select(Fine).where(
        Fine.payer_type == FinePayerType.STUDENT, Fine.payer_id == student_id, Fine.source.in_(MONTHLY_SOURCES),
        Fine.status.in_([FineStatus.PENDING, FineStatus.PAID, FineStatus.WAIVED])).order_by(Fine.issued_at.desc()))).scalars())
    ids = [f.id for f in fines] or [uuid.uuid4()]
    kind: dict = {fid: "RENT" for fid in (await session.execute(select(HostelCharge.fine_id).where(HostelCharge.fine_id.in_(ids)))).scalars()}
    for fid, k in (await session.execute(select(ChargeLine.fine_id, ChargeLine.kind).where(ChargeLine.fine_id.in_(ids)))).all():
        kind.setdefault(fid, {"HOSTEL": "RENT"}.get(k, k))
    rows, unpaid, paid = [], 0.0, 0.0
    for f in fines:
        k = kind.get(f.id) or ("TRANSPORT" if f.source.value == "TRANSPORT" else "RENT")
        st = f.status.value
        if st == "PENDING":
            unpaid += float(f.amount)
        elif st == "PAID":
            paid += float(f.amount)
        rows.append({"id": f.id, "kind": k, "kind_text": KIND_TEXT.get(k, k.title()), "label": f.reason, "amount": _f(f.amount), "status": st,
                     "issued_on": f.issued_at.date() if f.issued_at else None, "paid_on": f.paid_on, "receipt_number": f.receipt_number,
                     "method": f.payment_method, "note": f.resolution_note if st == "WAIVED" else None,
                     "receipt_url": f"{receipt_base}{f.id}/receipt.pdf" if st == "PAID" and f.receipt_number else None})
    out_current = None
    if current:
        st, r = current
        out_current = {"room": r.code, "block": r.block, "floor": r.floor, "bed_no": st.bed_no, "since": st.start_date,
                       "monthly_fee": _f(st.monthly_fee), "mess_fee": _f(st.mess_fee), "total_monthly": _f(float(st.monthly_fee or 0) + float(st.mess_fee or 0))}
    return {"current": out_current,
            "history": [{"room": r.code, "block": r.block, "from": st.start_date, "to": st.end_date, "reason": st.end_reason} for st, r in stays if st.end_date],
            "charges": rows, "unpaid": round(unpaid, 2), "paid": round(paid, 2), "unpaid_count": sum(1 for x in rows if x["status"] == "PENDING"),
            "lives_in_hostel": out_current is not None, "has_anything": bool(stays or rows)}
