"""Which product this institute runs: the University edition, or the School & College edition (Playgroup to Class 12,
Pakistani boards and Cambridge O / A Level, and Inter colleges). Both run on the same code; the edition decides the
institute type (school_mode: classes, sections, school wording, roll call, report cards...) and the product name shown
on the sign-in page and in the menus.

Only the owner console sets it (/internal/console/edition), so an institute's administrator can't change the type of
the portal by mistake. Stored like the design switch: rows in policy_settings.
    edition.kind     "university" | "school"         (no row: not chosen yet; the old Settings -> Institute type applies)
    edition.product  the product's name, e.g. "VIST School"   (no row: no product name is shown)
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

KINDS = {"university": "University", "school": "School & College"}
_TTL = 30.0
_cache: tuple[float, dict] | None = None


async def get(session: AsyncSession, *, fresh: bool = False) -> dict:
    """{"kind": "university" | "school" | "", "product": str, "locked": bool}"""
    global _cache
    if _cache and not fresh and _cache[0] > time.monotonic():
        return dict(_cache[1])
    from app.policy.models import PolicySetting

    rows = {r.key: r.value for r in (await session.execute(select(PolicySetting).where(PolicySetting.key.like("edition.%")))).scalars()}
    kind = rows.get("edition.kind") if rows.get("edition.kind") in KINDS else ""
    out = {"kind": kind, "label": KINDS.get(kind, ""), "product": (rows.get("edition.product") or "")[:60], "locked": bool(kind)}
    _cache = (time.monotonic() + _TTL, out)
    return dict(out)


def cached() -> dict:
    """The last value read (for templates); empty until the first read."""
    return dict(_cache[1]) if _cache else {"kind": "", "label": "", "product": "", "locked": False}


async def set_edition(session: AsyncSession, kind: str, product: str) -> dict:
    """Set the edition (and with it the institute type) and the product name. Returns the new value."""
    global _cache
    from app.policy import service as policy
    from app.policy.models import PolicySetting

    if kind not in KINDS:
        raise ValueError("Unknown edition.")
    now = datetime.now(timezone.utc)
    for key, value in (("edition.kind", kind), ("edition.product", (product or "").strip()[:60]), ("school_mode", "1" if kind == "school" else "0")):
        row = await session.get(PolicySetting, key)
        if key == "edition.product" and not value:
            if row is not None:
                await session.delete(row)
            continue
        if row is None:
            session.add(PolicySetting(key=key, value=value, updated_by=None, updated_at=now))
        else:
            row.value, row.updated_at = value, now
    await session.flush()
    await policy.apply_from_db(session)          # school_mode takes effect at once in this worker; others within a minute
    _cache = None
    return await get(session, fresh=True)
