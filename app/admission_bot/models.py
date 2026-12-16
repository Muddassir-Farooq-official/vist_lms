"""Admission bot: a chat that answers admission questions from what the institute has made public, takes call-back
requests and full applications. It never reads student records.

The institute writes the menu (questions and answers) and the application form; the owner console switches the bot on
or off per institute. The same conversation engine (engine.py) serves every channel: the chat on the sign-in page, the
public link, and later WhatsApp; a channel only draws the messages and sends back what was typed or tapped.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from datetime import date

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, false, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPKMixin

THEMES = ("classic", "whatsapp", "minimal", "dark")
ITEM_KINDS = ("text", "programs", "fees", "apply", "ai", "callback", "link", "merit", "calculator", "status", "visit", "human")
PORTAL_KINDS = ("merit", "calculator", "status", "visit", "human")     # only while the admission portal is on
FIELD_TYPES = ("text", "phone", "cnic", "email", "marks", "program", "choice", "number")
FIELD_RULES = ("required", "optional", "off")
APPLICATION_STATUSES = ("NEW", "CALLED", "DOCUMENTS", "INTERVIEW", "ADMITTED", "NOT_ADMITTED", "WITHDRAWN")
PAYMENT_STATES = ("NONE", "DUE", "SUBMITTED", "PAID", "REJECTED")      # the application's processing fee
PAYMENT_METHODS = ("JAZZCASH", "EASYPAISA", "BANK")
DOCUMENT_STATUSES = ("PENDING", "ACCEPTED", "REJECTED")
VISIT_STATUSES = ("BOOKED", "VISITED", "NO_SHOW", "CANCELLED")
LIVE_STATES = ("", "WAITING", "ACTIVE", "ENDED")
INTERVIEW_RESULTS = ("", "PASS", "FAIL", "ABSENT")
OFFER_STATES = ("OFFERED", "ACCEPTED", "DECLINED", "EXPIRED")
CALLBACK_STATUSES = ("NEW", "CONTACTED", "ADMITTED", "NOT_INTERESTED")
CHANNELS = ("web", "link", "whatsapp")


class BotSettings(UUIDPKMixin, TimestampMixin, Base):
    """One row per institute (the first row is the one used)."""
    __tablename__ = "admission_bot_settings"

    owner_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())   # owner console
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())           # institute admin
    show_on_signin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    public_link: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    ai_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    bot_name: Mapped[str] = mapped_column(String(60), nullable=False, default="Admissions assistant")
    greeting: Mapped[str] = mapped_column(String(600), nullable=False, default="")
    theme: Mapped[str] = mapped_column(String(20), nullable=False, default="classic", server_default="classic")
    # look and wording that may grow without a migration: accent colour, avatar, bubble position, launcher text...
    look: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    office_phone: Mapped[str] = mapped_column(String(40), nullable=False, default="", server_default="")
    after_submit: Mapped[str] = mapped_column(String(600), nullable=False, default="", server_default="")
    public_program_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    public_fee_structure_ids: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # the admission portal (portal.py): on/off, payment accounts, merit rules, scholarships, documents, visits, live chat,
    # campaigns. One JSON so it can grow without a migration; portal.setup() fills every default.
    admission: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class BotMenuItem(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "admission_bot_menu_items"

    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="text")
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    extra: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)          # e.g. {"url": ...} for a link


class BotFormField(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "admission_bot_form_fields"

    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    key: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    prompt: Mapped[str] = mapped_column(String(300), nullable=False)
    type: Mapped[str] = mapped_column(String(20), nullable=False, default="text")
    rule: Mapped[str] = mapped_column(String(10), nullable=False, default="required")
    choices: Mapped[list] = mapped_column(JSON, nullable=False, default=list)        # for type "choice"


class BotApplication(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "admission_bot_applications"

    ref: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False, default="")
    phone: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    program: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    answers: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)        # every field, by key, as given
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="web")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="NEW", server_default="NEW", index=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("admission_bot_conversations.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # the admission portal
    email: Mapped[str] = mapped_column(String(254), nullable=False, default="", server_default="")
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    cnic: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="", server_default="", index=True)   # campaign
    fee_due: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")                 # processing fee, rupees
    payment_status: Mapped[str] = mapped_column(String(12), nullable=False, default="NONE", server_default="NONE", index=True)
    merit: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)          # marks and aggregate when they checked it
    # tests, interviews and merit lists
    matric_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    inter_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    quota: Mapped[str] = mapped_column(String(30), nullable=False, default="", server_default="")               # "" = open merit
    roll_no: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="", index=True)
    test_slot: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    test_score: Mapped[float | None] = mapped_column(Float, nullable=True)                                       # percent
    test_absent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    interview_slot: Mapped[str] = mapped_column(String(20), nullable=False, default="", server_default="")
    interview_result: Mapped[str] = mapped_column(String(8), nullable=False, default="", server_default="")
    reminders: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)      # which reminder emails went, when


class BotMeritList(UUIDPKMixin, TimestampMixin, Base):
    """One published merit list of a program (1st, 2nd, 3rd...): the offers it made and until when they can be accepted."""
    __tablename__ = "admission_bot_merit_lists"

    program: Mapped[str] = mapped_column(String(200), nullable=False, index=True)    # the program as applicants chose it
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    accept_by: Mapped[date] = mapped_column(Date, nullable=False)
    seats: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)          # {"": open seats, quota key: seats} at publishing
    published_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class BotOffer(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "admission_bot_offers"

    list_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("admission_bot_merit_lists.id", ondelete="CASCADE"), nullable=False, index=True)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("admission_bot_applications.id", ondelete="CASCADE"), nullable=False, index=True)
    quota: Mapped[str] = mapped_column(String(30), nullable=False, default="")
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    aggregate: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="OFFERED", server_default="OFFERED", index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BotDocument(UUIDPKMixin, TimestampMixin, Base):
    """A document an applicant uploaded in the chat (photo, CNIC, result cards...)."""
    __tablename__ = "admission_bot_documents"

    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("admission_bot_applications.id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(300), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(60), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="PENDING", server_default="PENDING")
    note: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class BotPayment(UUIDPKMixin, TimestampMixin, Base):
    """A processing-fee payment the applicant says they made, with the transaction id and a screenshot; the office confirms it."""
    __tablename__ = "admission_bot_payments"

    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("admission_bot_applications.id", ondelete="CASCADE"), nullable=False, index=True)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    txn_id: Mapped[str] = mapped_column(String(60), nullable=False)
    screenshot_key: Mapped[str] = mapped_column(String(300), nullable=False, default="", server_default="")
    screenshot_name: Mapped[str] = mapped_column(String(255), nullable=False, default="", server_default="")
    screenshot_type: Mapped[str] = mapped_column(String(60), nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="SUBMITTED", server_default="SUBMITTED", index=True)
    note: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BotVisit(UUIDPKMixin, TimestampMixin, Base):
    """A campus visit or counselling session booked in the chat."""
    __tablename__ = "admission_bot_visits"

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str] = mapped_column(String(30), nullable=False)
    email: Mapped[str] = mapped_column(String(254), nullable=False, default="")
    program: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    time: Mapped[str] = mapped_column(String(5), nullable=False)                    # "10:00"
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="BOOKED", server_default="BOOKED")
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="", server_default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("admission_bot_conversations.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class BotCallback(UUIDPKMixin, TimestampMixin, Base):
    __tablename__ = "admission_bot_callbacks"

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str] = mapped_column(String(30), nullable=False)
    program: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="web")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="NEW", server_default="NEW", index=True)
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("admission_bot_conversations.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class BotUnanswered(UUIDPKMixin, TimestampMixin, Base):
    """A question the bot could not answer, counted once per wording."""
    __tablename__ = "admission_bot_unanswered"

    question: Mapped[str] = mapped_column(String(500), nullable=False)
    normalised: Mapped[str] = mapped_column(String(500), nullable=False, unique=True)
    times: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="web")
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())


class BotConversation(UUIDPKMixin, TimestampMixin, Base):
    """Where one chat is up to (the engine's state). `token` is the browser's random id, or a hash of a WhatsApp number."""
    __tablename__ = "admission_bot_conversations"

    token: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    channel: Mapped[str] = mapped_column(String(20), nullable=False, default="web")
    state: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    turns: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="", server_default="", index=True)   # campaign
    live: Mapped[str] = mapped_column(String(10), nullable=False, default="", server_default="", index=True)     # live chat
    live_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BotMessage(Base):
    """The conversation log the institute can read (kept 90 days)."""
    __tablename__ = "admission_bot_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("admission_bot_conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    from_bot: Mapped[bool] = mapped_column(Boolean, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    staff_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)   # a live-chat reply
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
