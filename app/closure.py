"""Closing the portal with a message (owner console -> The portal -> Close the portal).

While closed, every page shows the owner's message (and every API call answers 503 with it); nothing is deleted and
the server keeps running: backups, updates and the owner console's private API (/internal/) carry on, and reopening
is instant. Optionally administrators can still sign in and work (e.g. while the institute settles its account).

Works the same for every institute, including the server's own (Vertex), which cannot be switched off the hard way.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, String, Text, false, select
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, UUIDPKMixin

TTL = 15.0                       # every worker sees a change within this many seconds
ALWAYS_OPEN = ("/internal/", "/health", "/static/", "/favicon", "/robots.txt", "/manifest", "/sw.js", "/service-worker")
SIGN_IN = ("/api/v1/auth/", "/login", "/forgot-password", "/change-password")


class PortalClosure(UUIDPKMixin, Base):
    __tablename__ = "portal_closure"

    closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    admins_may_enter: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


@dataclass(frozen=True)
class State:
    closed: bool = False
    title: str = ""
    message: str = ""
    admins_may_enter: bool = False
    since: str | None = None


DEFAULT_TITLE = "This portal is closed for now"
_cache: tuple[float, State] | None = None


def current() -> State:
    """What this worker last read (open until read once)."""
    return _cache[1] if _cache else State()


async def _read(session) -> State:
    row = (await session.execute(select(PortalClosure).limit(1))).scalar_one_or_none()
    if row is None:
        return State()
    return State(row.closed, row.title or "", row.message or "", row.admins_may_enter, row.changed_at.isoformat() if row.changed_at else None)


async def refresh_if_stale() -> State:
    global _cache
    if _cache and _cache[0] > time.monotonic():
        return _cache[1]
    from app.core.database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            st = await _read(session)
    except Exception:  # noqa: BLE001 - e.g. before the migration: keep what we had (open by default)
        st = current()
    _cache = (time.monotonic() + TTL, st)
    return st


async def set_state(session, *, closed: bool, title: str = "", message: str = "", admins_may_enter: bool = False) -> State:
    global _cache
    row = (await session.execute(select(PortalClosure).limit(1))).scalar_one_or_none()
    if row is None:
        row = PortalClosure(id=uuid.uuid4(), closed=False, title="", message="", admins_may_enter=False, changed_at=datetime.now(timezone.utc))
        session.add(row)
    row.closed, row.admins_may_enter = closed, admins_may_enter
    if closed:
        row.title, row.message = title.strip()[:120], message.strip()[:2000]
    row.changed_at = datetime.now(timezone.utc)
    await session.flush()
    st = await _read(session)
    _cache = (time.monotonic() + TTL, st)
    return st


def _is_admin(access_token: str | None) -> bool:
    if not access_token:
        return False
    import jwt

    from app.core.config import settings

    try:
        payload = jwt.decode(access_token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return False
    return "ADMIN" in (payload.get("roles") or []) and not payload.get("va")


def blocks(path: str, access_token: str | None, st: State) -> bool:
    """True when this request gets the closed page / answer instead of the portal."""
    if not st.closed or path.startswith(ALWAYS_OPEN):
        return False
    if st.admins_may_enter:
        if path == "/" or path.startswith(SIGN_IN):
            return False                                   # administrators sign in; anyone else is stopped right after
        return not _is_admin(access_token)
    return True
