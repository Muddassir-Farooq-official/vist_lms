"""Which design each part of the portal shows: the classic one or the new one.

Only the owner console changes these (/internal/console/designs), one institute at a time, so a new design can go to
the demo institute first and be put back to classic at once if people don't like it. Nothing is redeployed and no
record changes: the choice is one row in policy_settings ("design.<part>" = "classic" | "new"); no row means classic.

The classic designs are kept for about two months after a new one ships, then removed.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

PREFIX = "design."
CHOICES = ("classic", "new")
DEFAULT = "classic"
PARTS: dict[str, str] = {
    "signin": "Sign-in page",
    "home": "Home pages (faculty, office staff, principal, administrators)",
    "menu": "Menu (icon rail on computers, app bar with a + button on phones)",
}

_TTL = 30.0                                # other workers see a change within this many seconds
_cache: dict[str, tuple[float, dict[str, str]]] = {}


async def get_all(session: AsyncSession, *, fresh: bool = False) -> dict[str, str]:
    """{part: "classic" | "new"} for every part."""
    hit = _cache.get("all")
    if hit and not fresh and hit[0] > time.monotonic():
        return dict(hit[1])
    from app.policy.models import PolicySetting

    rows = {r.key[len(PREFIX):]: r.value for r in (await session.execute(
        select(PolicySetting).where(PolicySetting.key.like(PREFIX + "%")))).scalars()}
    out = {p: (rows.get(p) if rows.get(p) in CHOICES else DEFAULT) for p in PARTS}
    _cache["all"] = (time.monotonic() + _TTL, out)
    return dict(out)


async def choice(session: AsyncSession, part: str) -> str:
    """The design this part shows. Any trouble reading it means classic, so a page never breaks over this."""
    try:
        return (await get_all(session)).get(part, DEFAULT)
    except Exception:  # noqa: BLE001 - the classic design is always safe to show
        return DEFAULT


async def is_new(session: AsyncSession, part: str) -> bool:
    return await choice(session, part) == "new"


async def set_choice(session: AsyncSession, part: str, value: str) -> dict[str, str]:
    from app.policy.models import PolicySetting

    if part not in PARTS:
        raise ValueError(f"Unknown part '{part}'.")
    if value not in CHOICES:
        raise ValueError("Choose classic or new.")
    key = PREFIX + part
    row = await session.get(PolicySetting, key)
    now = datetime.now(timezone.utc)
    if row is None:
        session.add(PolicySetting(key=key, value=value, updated_by=None, updated_at=now))
    else:
        row.value, row.updated_by, row.updated_at = value, None, now
    await session.flush()
    _cache.clear()
    return await get_all(session, fresh=True)


def known(part: str) -> bool:
    """For templates (no database there): True when this worker last read "new" for this part. Kept at most _TTL old
    by refresh_if_stale() on every page request; classic until it has been read once."""
    hit = _cache.get("all")
    return bool(hit) and hit[1].get(part) == "new"


async def refresh_if_stale() -> None:
    hit = _cache.get("all")
    if hit and hit[0] > time.monotonic():
        return
    from app.core.database import AsyncSessionLocal

    try:
        async with AsyncSessionLocal() as session:
            await get_all(session, fresh=True)
    except Exception:  # noqa: BLE001 - keep what this worker had (or classic); a page never breaks over this
        if hit:
            _cache["all"] = (time.monotonic() + _TTL, hit[1])


def describe(current: dict[str, str]) -> list[dict]:
    return [{"key": p, "label": label, "value": current.get(p, DEFAULT)} for p, label in PARTS.items()]
