"""The institute's licence, as last set by the owner console. One row (id = 1); no row = no licence set: every module on,
no expiry, never read-only (how every institute ran before the console)."""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class InstituteLicence(Base):
    __tablename__ = "institute_licence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)                      # always 1
    customer_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    plan_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    plan_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    modules: Mapped[list | None] = mapped_column(JSON, nullable=True)               # optional modules switched on; NULL = all
    expires_on: Mapped[date | None] = mapped_column(Date, nullable=True)            # NULL = no end date
    warn_days: Mapped[int] = mapped_column(Integer, nullable=False, default=15, server_default="15")
    grace_days: Mapped[int] = mapped_column(Integer, nullable=False, default=14, server_default="14")
    read_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")   # switched on by the owner
    read_only_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    contact: Mapped[str | None] = mapped_column(String(200), nullable=True)        # who to call to renew, shown on the banners
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ConsoleBilling(Base):
    """The owner's invoices to this institute, as last sent by the owner console (one row, id = 1). Shown to administrators
    only: the open ones in a bar at the top of the portal, each one as a page to print or save as PDF."""
    __tablename__ = "console_billing"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)                      # always 1
    data: Mapped[dict] = mapped_column(JSON, nullable=False)                        # {company, customer, contact, invoices: [...]}
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ModuleUsage(Base):
    """How much each module was used each day (app/licence/usage.py), for the owner console's Usage page."""
    __tablename__ = "module_usage"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    module: Mapped[str] = mapped_column(String(40), primary_key=True)            # a key of app/licence/catalog.py MODULES, or "core"
    reads: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    writes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    blocked: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
