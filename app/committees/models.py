"""Committees and their meetings: agenda, minutes, decisions and action items.

Only a committee's members and administrators see its meetings and minutes; the person an action item is given to also
sees that item. The chair or secretary schedules meetings, writes the minutes and gives action items; the chair (or an
administrator) makes the minutes final, after which they can no longer change. Action items remind their owner until
they are done."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, String, Text, Time, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Committee(Base):
    __tablename__ = "committees"
    __table_args__ = (UniqueConstraint("name", name="uq_committees_name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    purpose: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    # Regular meetings (1.89): {"weeks": [1, 3], "weekday": "THURSDAY", "time": "11:00", "place": "...", "agenda": "..."}
    # -- "the 1st and 3rd Thursday of every month at 11:00". Meetings for the next 3 months are made from it.
    schedule: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


class CommitteeMember(Base):
    __tablename__ = "committee_members"

    committee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("committees.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(10), nullable=False, default="MEMBER")       # CHAIR | SECRETARY | MEMBER


class CommitteeMeeting(Base):
    __tablename__ = "committee_meetings"
    __table_args__ = (Index("ix_committee_meetings_committee", "committee_id", "held_on"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    committee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("committees.id", ondelete="CASCADE"), nullable=False)
    held_on: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    place: Mapped[str | None] = mapped_column(String(120), nullable=True)
    agenda: Mapped[str] = mapped_column(Text, nullable=False)
    minutes: Mapped[str | None] = mapped_column(Text, nullable=True)
    decisions: Mapped[str | None] = mapped_column(Text, nullable=True)
    attended: Mapped[str | None] = mapped_column(String(2000), nullable=True)                 # names, as written by the secretary
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="SCHEDULED")      # SCHEDULED | FINAL | CANCELLED
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finalised_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    finalised_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # made from the committee's regular schedule: the rule's date (it may have moved off a holiday to held_on)
    planned_on: Mapped[date | None] = mapped_column(Date, nullable=True)


class MeetingPhoto(Base):
    """A photo kept with a meeting's record (taken on the phone or uploaded) -- chair or secretary, until final."""
    __tablename__ = "committee_meeting_photos"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("committee_meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(300), nullable=False)
    content_type: Mapped[str] = mapped_column(String(60), nullable=False)
    caption: Mapped[str | None] = mapped_column(String(200), nullable=True)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class MeetingConfirmation(Base):
    """A member ticked "I have read the agenda and will come"."""
    __tablename__ = "committee_meeting_confirmations"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("committee_meetings.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class MeetingReminder(Base):
    """Which reminder each member already got (slot e.g. "2026-12-04 AM"), so none is sent twice."""
    __tablename__ = "committee_meeting_reminders"

    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("committee_meetings.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    slot: Mapped[str] = mapped_column(String(16), primary_key=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ActionItem(Base):
    __tablename__ = "committee_actions"
    __table_args__ = (Index("ix_committee_actions_owner", "owner_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    meeting_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("committee_meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(8), nullable=False, default="OPEN")            # OPEN | DONE | DROPPED
    done_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminded_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
