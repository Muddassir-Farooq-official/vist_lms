"""The licence in effect now, cached briefly in each web worker (the guard checks it on every request).

States:  ACTIVE     nothing to say
         EXPIRING   within warn_days of the end date: administrators see a renewal banner
         GRACE      past the end date, within grace_days: administrators see a banner with the read-only date
         READ_ONLY  past the grace days, or switched on by the owner: everyone can see and export, nothing can be changed
Nothing is ever deleted in any state.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select

from app.core.clock import institute_today

TTL_SECONDS = 20
_cache: dict = {"at": 0.0, "lic": None, "loaded": False}


@dataclass
class Licence:
    customer_name: str | None = None
    plan_code: str | None = None
    plan_name: str | None = None
    modules: list | None = None
    expires_on: date | None = None
    warn_days: int = 15
    grace_days: int = 14
    read_only_forced: bool = False
    read_only_reason: str | None = None
    contact: str | None = None
    set: bool = False                                   # a licence was set by the console at all
    extra: dict = field(default_factory=dict)

    def state(self, today: date | None = None) -> dict:
        today = today or institute_today()
        out = {"state": "ACTIVE", "days_left": None, "read_only_from": None, "expires_on": self.expires_on}
        if self.expires_on is not None:
            ro_from = self.expires_on + timedelta(days=self.grace_days + 1)
            out["read_only_from"] = ro_from
            if today > self.expires_on + timedelta(days=self.grace_days):
                out["state"] = "READ_ONLY"
            elif today > self.expires_on:
                out["state"], out["days_left"] = "GRACE", (ro_from - today).days
            elif (self.expires_on - today).days <= self.warn_days:
                out["state"], out["days_left"] = "EXPIRING", (self.expires_on - today).days
        if self.read_only_forced:
            out["state"] = "READ_ONLY"
        return out

    @property
    def read_only(self) -> bool:
        return self.state()["state"] == "READ_ONLY"


def from_row(row) -> Licence:
    if row is None:
        return Licence()
    return Licence(customer_name=row.customer_name, plan_code=row.plan_code, plan_name=row.plan_name,
                   modules=list(row.modules) if row.modules is not None else None, expires_on=row.expires_on,
                   warn_days=row.warn_days, grace_days=row.grace_days, read_only_forced=row.read_only,
                   read_only_reason=row.read_only_reason, contact=row.contact, set=True)


async def load(session) -> Licence:
    from app.licence.models import InstituteLicence

    return from_row((await session.execute(select(InstituteLicence).where(InstituteLicence.id == 1))).scalar_one_or_none())


async def current() -> Licence:
    """The licence, at most TTL_SECONDS old. A database problem never locks anyone out: the last known (or an empty) licence."""
    now = time.monotonic()
    if _cache["loaded"] and now - _cache["at"] < TTL_SECONDS:
        return _cache["lic"]
    try:
        from app.core.database import AsyncSessionLocal

        async with AsyncSessionLocal() as s:
            lic = await load(s)
        _cache.update(at=now, lic=lic, loaded=True)
    except Exception:                                   # noqa: BLE001 - before the migration, or the database is down
        if not _cache["loaded"]:
            return Licence()
    return _cache["lic"]


def remember(lic: Licence) -> None:
    _cache.update(at=time.monotonic(), lic=lic, loaded=True)


def forget() -> None:
    _cache.update(at=0.0, lic=None, loaded=False)
