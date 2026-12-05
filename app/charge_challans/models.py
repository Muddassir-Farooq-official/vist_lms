"""Hostel / mess / transport challans: one payable bill a month per student for the charges added that month (migration
c9e1a3b5d7f9). The charges themselves stay fines (source HOSTEL / TRANSPORT); a challan only groups them under one
consumer number, payable at the bank (1Bill) or the accounts counter. Paying it pays each charge on it."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPKMixin


class ChargeChallan(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "charge_challans"
    __table_args__ = (UniqueConstraint("consumer_number", name="uq_charge_challans_consumer_number"),
                      Index("ix_charge_challans_student_month", "student_id", "month"))

    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), nullable=False)
    month: Mapped[date] = mapped_column(Date, nullable=False)                       # the first day of the month charged
    consumer_number: Mapped[str] = mapped_column(String(30), nullable=False)
    amount: Mapped[float] = mapped_column(Numeric(12, 2), nullable=False)           # the charges on it when issued / last added to
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")     # PENDING | PAID | CLOSED (nothing left to pay)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_reference: Mapped[str | None] = mapped_column(String(80), nullable=True)


class ChargeChallanItem(Base):
    __tablename__ = "charge_challan_items"

    challan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("charge_challans.id", ondelete="CASCADE"), primary_key=True)
    fine_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("fines.id", ondelete="CASCADE"), primary_key=True, unique=True)
