"""Cashier day-close: a cashier closes their own cash for a day; administrators see every close and sign them off."""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.auth.permissions import Permissions
from app.core.database import get_db
from app.core.dependencies import CurrentUser, require_permission

router = APIRouter(prefix="/cash-closings", tags=["cash day-close"])
cashier = require_permission(Permissions.PAYMENT_RECORD)        # whoever takes money at the counter
viewer = require_permission(Permissions.ACCOUNT_VIEW)
approver = require_permission(Permissions.ACCOUNT_APPROVE)      # administrators


def _svc(db):
    from app.cash_closing.service import CashClosingService

    return CashClosingService(db)


@router.get("/mine", summary="My cash for a day (default today): what the system expects in my drawer, and my close if done")
async def mine(day: date | None = None, current_user: CurrentUser = Depends(cashier), db=Depends(get_db)) -> dict:
    return await _svc(db).mine(current_user.id, day)


class CloseIn(BaseModel):
    day: date | None = None
    counted: float = Field(ge=0, le=100_000_000)
    note: str | None = Field(default=None, max_length=500)


@router.post("", status_code=201, summary="Close my cash for the day: the cash I counted (a short or excess needs a note)")
async def close(payload: CloseIn, current_user: CurrentUser = Depends(cashier), db=Depends(get_db)) -> dict:
    return await _svc(db).submit(current_user.id, day=payload.day, counted=payload.counted, note=payload.note)


@router.get("", summary="Day-closes: everyone's (accounts) or only mine")
async def listing(from_date: date | None = None, to_date: date | None = None, status: str | None = None, only_mine: bool = False,
                  current_user: CurrentUser = Depends(viewer), db=Depends(get_db)) -> list[dict]:
    return await _svc(db).listing(from_date=from_date, to_date=to_date, status=status or None, cashier_id=current_user.id if only_mine else None)


class DecideIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


@router.post("/{closing_id}/accept", summary="Sign off a cashier's day-close (administrator; a short or excess needs how it is settled)")
async def accept(closing_id: uuid.UUID, payload: DecideIn, current_user: CurrentUser = Depends(approver), db=Depends(get_db)) -> dict:
    return await _svc(db).decide(closing_id, admin_id=current_user.id, note=payload.note)
