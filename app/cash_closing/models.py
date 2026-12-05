"""Cashier day-close (migration d0f2a4c6e8b1): at the end of a day each cashier counts the cash in the drawer; the system
shows what it should be (cash they recorded in minus cash they paid out that day); any short or excess is recorded and
an administrator signs off."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPKMixin


class CashClosing(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "cash_closings"
    __table_args__ = (UniqueConstraint("cashier_id", "day", name="uq_cash_closings_cashier_day"),)

    cashier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    expected: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)      # by the system when counted
    counted: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)
    difference: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)    # counted - expected: + excess, - short
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="SUBMITTED")   # SUBMITTED | ACCEPTED
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
