"""Support tickets: an institute's administrators report a problem to their portal provider (the owner console).
One row per ticket; the conversation is a short JSON list. Migration f2a4b6c8d0e2."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, UUIDPKMixin


class SupportTicket(UUIDPKMixin, Base):
    __tablename__ = "support_tickets"

    number: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    subject: Mapped[str] = mapped_column(String(160), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="OPEN")      # OPEN | ANSWERED | CLOSED
    page: Mapped[str | None] = mapped_column(String(300), nullable=True)                  # where they were when they reported it
    browser: Mapped[str | None] = mapped_column(String(300), nullable=True)
    screenshot: Mapped[str | None] = mapped_column(Text, nullable=True)                   # data:image/... (checked, <= 1.5 MB)
    messages: Mapped[list] = mapped_column(JSON, nullable=False, default=list)            # [{"from": "institute"|"provider", "by", "at", "text"}]
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
