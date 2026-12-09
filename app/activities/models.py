"""Activity records: seminars, workshops, student week, tours and every other activity, kept with their evidence
(photos, files, the report) for inspections and annual reports.

An activity moves DRAFT -> PROPOSED (when its type needs the principal's approval first) -> PLANNED -> HELD -> VERIFIED.
RETURNED goes back to the coordinator with a note; ARCHIVED stands in for deleting (nothing is ever deleted).
"Report complete" is not a status: it is a HELD activity whose evidence checklist is complete (app/activities/evidence.py).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, Time, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPKMixin

STATUSES = ("DRAFT", "PROPOSED", "RETURNED", "PLANNED", "HELD", "VERIFIED", "ARCHIVED")
ROLES = ("PARTICIPANT", "VOLUNTEER", "ORGANISER", "PRESENTER", "WINNER")


class EvidenceKind(UUIDPKMixin, Base):
    """Something an activity type can ask for: a kind of file (attendance sheet, notification...) or, for the built-in
    REPORT / RESOURCE_PERSON / STUDENTS, something written on the record itself. Institutes add their own kinds."""
    __tablename__ = "activity_evidence_kinds"

    code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    built_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default="100")


class ActivityType(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "activity_types"

    name: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    checklist: Mapped[list] = mapped_column(JSON, nullable=False, default=list)          # evidence kind codes
    min_photos: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default="3")
    needs_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    on_portal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    sort: Mapped[int] = mapped_column(Integer, nullable=False, default=100, server_default="100")


class Activity(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "activities"
    __table_args__ = (Index("ix_activities_start_date", "start_date"), Index("ix_activities_status", "status"))

    number: Mapped[str] = mapped_column(String(20), nullable=False, unique=True)            # ACT-2026-0041
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    type_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("activity_types.id", ondelete="RESTRICT"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="DRAFT")
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    end_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    off_campus: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    venue: Mapped[str | None] = mapped_column(String(200), nullable=True)
    department: Mapped[str | None] = mapped_column(String(100), nullable=True)
    committee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("committees.id", ondelete="SET NULL"), nullable=True, index=True)
    audience: Mapped[list] = mapped_column(JSON, nullable=False, default=list)               # [{"program_id", "semester"|null}]; [] = all
    students_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    staff_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    guests_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    about: Mapped[str | None] = mapped_column(Text, nullable=True)
    report: Mapped[str | None] = mapped_column(Text, nullable=True)
    budget: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    spent: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    expense_ref: Mapped[str | None] = mapped_column(String(60), nullable=True)
    record_students: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    show_on_portal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    calendar_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("calendar_events.id", ondelete="SET NULL"), nullable=True)
    # a tour or trip
    transport: Mapped[str | None] = mapped_column(String(150), nullable=True)
    timings: Mapped[str | None] = mapped_column(String(100), nullable=True)
    emergency_contact: Mapped[str | None] = mapped_column(String(150), nullable=True)
    parents_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    # who and when
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    proposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # reminders already sent (the daily round sends each once)
    reminded_on: Mapped[date | None] = mapped_column(Date, nullable=True)            # coordinators: evidence still missing
    escalated_on: Mapped[date | None] = mapped_column(Date, nullable=True)           # verifiers: evidence still missing
    approval_reminded_on: Mapped[date | None] = mapped_column(Date, nullable=True)   # approvers: proposal not yet decided


class ActivityCoordinator(Base):
    __tablename__ = "activity_coordinators"

    activity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("activities.id", ondelete="CASCADE"), primary_key=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"), primary_key=True, index=True)


class ActivityGuest(UUIDPKMixin, Base):
    """A guest speaker / resource person."""
    __tablename__ = "activity_guests"

    activity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("activities.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    designation: Mapped[str | None] = mapped_column(String(120), nullable=True)
    organisation: Mapped[str | None] = mapped_column(String(150), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)


class ActivityPhoto(UUIDPKMixin, Base):
    __tablename__ = "activity_photos"

    activity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("activities.id", ondelete="CASCADE"), nullable=False, index=True)
    storage_key: Mapped[str] = mapped_column(String(300), nullable=False)
    content_type: Mapped[str] = mapped_column(String(60), nullable=False)
    caption: Mapped[str | None] = mapped_column(String(200), nullable=True)
    is_cover: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ActivityFile(UUIDPKMixin, Base):
    """A document kept with the activity, labelled with what it is (an evidence kind code)."""
    __tablename__ = "activity_files"

    activity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("activities.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(300), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ActivityLink(UUIDPKMixin, Base):
    """A video or album link (YouTube, Drive, Facebook): kept as a link, not uploaded."""
    __tablename__ = "activity_links"

    activity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("activities.id", ondelete="CASCADE"), nullable=False, index=True)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    label: Mapped[str | None] = mapped_column(String(150), nullable=True)
    added_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class ActivityParticipant(Base):
    """A student who took part: goes on their co-curricular record."""
    __tablename__ = "activity_participants"

    activity_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("activities.id", ondelete="CASCADE"), primary_key=True)
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="CASCADE"), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(12), nullable=False, default="PARTICIPANT")
