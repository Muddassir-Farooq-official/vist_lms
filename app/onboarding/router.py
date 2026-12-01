"""Onboarding: the administrator's setup checklist, each person's own to-do list, and page help for the guided tours."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.auth.permissions import Roles
from app.auth.schemas import CurrentUser
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.exceptions import AuthorizationError
from app.onboarding.service import OnboardingService, page_help

router = APIRouter(prefix="/onboarding", tags=["Onboarding"])


@router.get("/setup", summary="Set up your LMS: the steps in order, each done or not (administrator)")
async def setup(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    if Roles.ADMIN not in current_user.roles:
        raise AuthorizationError("Only the administrator sets up the LMS.")
    return await OnboardingService(db).setup()


@router.get("/first-run", summary="Whether this is a brand-new institute whose administrator should see the first-run wizard")
async def first_run(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    if Roles.ADMIN not in current_user.roles:
        return {"needed": False}
    return {"needed": await OnboardingService(db).first_run_needed()}


@router.get("/me", summary="What I still have to do: my profile, and today's important things")
async def me(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    if current_user.viewing_as_by:
        return {"profile": None, "todo": [], "grace_days_left": None, "must_finish": False}
    return await OnboardingService(db).me(current_user.id, current_user.roles)


@router.get("/page-help", summary="The manual's words for a page of a portal (for the guided tours)")
async def help_for_page(portal: str, label: str, current_user: CurrentUser = Depends(get_current_user)) -> dict:
    return page_help(portal[:20], label[:80]) or {}


# ---------------------------------------------------------------------- guided tours, remembered on the account (1.83)
@router.get("/tours", summary="My guided-tour choice and the pages whose tour I have seen (same on every device)")
async def my_tours(current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.auth.models import User

    u = await db.get(User, current_user.id)
    if u is None or current_user.viewing_as_by:
        return {"pref": "off", "seen": []}
    return {"pref": u.tour_pref, "seen": list(u.tours_seen or [])}


class ToursIn(BaseModel):
    pref: str | None = Field(default=None, pattern="^(on|off)$")
    seen: str | None = Field(default=None, max_length=200)          # a page address whose tour was finished or skipped


@router.post("/tours", summary="Turn automatic tours on or off for me, or note a page's tour as seen")
async def set_my_tours(body: ToursIn, current_user: CurrentUser = Depends(get_current_user), db=Depends(get_db)) -> dict:
    from app.auth.models import User

    u = await db.get(User, current_user.id)
    if u is None or current_user.viewing_as_by:
        return {"pref": "off", "seen": []}
    if body.pref:
        u.tour_pref = body.pref
    if body.seen and body.seen.startswith("/"):
        seen = [p for p in (u.tours_seen or []) if p != body.seen]
        u.tours_seen = (seen + [body.seen])[-300:]               # a new list, so the change is saved
    await db.flush()
    return {"pref": u.tour_pref, "seen": list(u.tours_seen or [])}
