"""Admission bot: a chat that answers admission questions from what the institute has made public, takes call-back
requests and full applications. It never reads student records.

The institute writes the menu (questions and answers) and the application form; the owner console switches the bot on
or off per institute. The same conversation engine (engine.py) serves every channel: the chat on the sign-in page, the
public link, and later WhatsApp; a channel only draws the messages and sends back what was typed or tapped.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text, false, true
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, TimestampMixin, UUIDPKMixin

THEMES = ("classic", "whatsapp", "minimal", "dark")
ITEM_KINDS = ("text", "programs", "fees", "apply", "ai", "callback", "link")
FIELD_TYPES = ("text", "phone", "cnic", "email", "marks", "program", "choice", "number")
FIELD_RULES = ("required", "optional", "off")
APPLICATION_STATUSES = ("NEW", "CALLED", "DOCUMENTS", "ADMITTED", "NOT_ADMITTED", "WITHDRAWN")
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


class BotMessage(Base):
    """The conversation log the institute can read (kept 90 days)."""
    __tablename__ = "admission_bot_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("admission_bot_conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    from_bot: Mapped[bool] = mapped_column(Boolean, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
