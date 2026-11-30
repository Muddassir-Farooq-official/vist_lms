"""Training videos from the portal provider (owner console), as unlisted YouTube links. The provider decides what exists
(title, description, link, order); each institute's administrators decide which roles see each one (administrators
always see all). Migration a1c3e5a7b9d1."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class TrainingVideo(Base):
    __tablename__ = "training_videos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)      # the console's id
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    youtube_id: Mapped[str] = mapped_column(String(11), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    roles: Mapped[list] = mapped_column(JSON, nullable=False, default=list)              # role codes chosen by the institute
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
