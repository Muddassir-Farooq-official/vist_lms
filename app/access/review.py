"""Access review (Access control -> Review): who holds money and control rights besides the administrators, who holds
rights that should not sit with one person, rights given "until a date" that end soon, and anyone who has left but still
has extra access. Built from the live rights, so it is always current. On the first working days of January, April,
July and October the administrators are reminded to go through it (once a quarter).

When each right was last used is not recorded, so "rights not used for 90 days" is not part of it.
"""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import catalog
from app.access.resolve import effective
from app.auth.permissions import Roles
from app.core.clock import institute_today
from app.core.logging import get_logger

logger = get_logger(__name__)
NOT_STAFF = {Roles.STUDENT, Roles.PARENT, Roles.ALUMNUS}
SOON_DAYS = 14


async def build(session: AsyncSession) -> dict:
    from app.access.models import UserAccessOverride
    from app.auth.models import Role, User, UserRole
    from app.employees.models import Employee, EmployeeStatus

    today = institute_today()
    users = (await session.execute(select(User, Employee).join(Employee, Employee.user_id == User.id).where(User.is_active.is_(True)))).all()
    sensitive, conflicts, leavers = [], [], []
    for u, e in users:
        roles, rights, extra = await effective(session, u.id)
        if Roles.ADMIN in roles or set(roles) <= NOT_STAFF and roles:
            continue
        who = {"user_id": u.id, "employee_id": e.id, "name": f"{e.first_name} {e.last_name}".strip(), "code": e.employee_code,
               "department": e.department, "roles": roles}
        held = sorted(set(rights) & catalog.SENSITIVE)
        if held:
            sensitive.append({**who, "rights": [{"code": c, "label": catalog.label(c), "own": c in (extra or [])} for c in held]})
        pairs = catalog.conflicts_in(rights)
        if pairs:
            conflicts.append({**who, "conflicts": pairs})
        if e.status == EmployeeStatus.TERMINATED and e.left_on is not None and e.left_on < today:
            main = (await session.execute(select(Role.code).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == u.id))).scalars().all()
            if extra or len(set(main) - NOT_STAFF) > 1:
                leavers.append({**who, "left_on": e.left_on, "extra_rights": [catalog.label(c) for c in extra or []]})
    names = {u.id: (f"{e.first_name} {e.last_name}".strip(), e.id) for u, e in users}
    ending = []
    for o in (await session.execute(select(UserAccessOverride).where(UserAccessOverride.effect == "GRANT", UserAccessOverride.until.is_not(None),
                                                                     UserAccessOverride.until >= today,
                                                                     UserAccessOverride.until <= today + timedelta(days=SOON_DAYS))
                                    .order_by(UserAccessOverride.until))).scalars():
        n, emp_id = names.get(o.user_id, ("?", None))
        ending.append({"user_id": o.user_id, "employee_id": emp_id, "name": n, "right": catalog.label(o.permission_code), "until": o.until})
    return {"as_of": today, "sensitive": sensitive, "conflicts": conflicts, "ending_soon": ending, "leavers": leavers,
            "counts": {"sensitive": len(sensitive), "conflicts": len(conflicts), "ending_soon": len(ending), "leavers": len(leavers)},
            "note": "When each right was last used is not recorded, so rights nobody uses cannot be listed."}


async def quarterly_round(session: AsyncSession) -> int:
    """From 9 AM on the 1st of January, April, July and October (or the first day the server runs after it), once a
    quarter: the administrators are reminded to review access, with the counts. Never raises."""
    try:
        from app.core.background import beat
        from app.notifications.family import _once_a_day

        today = institute_today()
        if today.month not in (1, 4, 7, 10) or today.day > 7:
            return 0
        quarter = f"{today.year}-Q{(today.month - 1) // 3 + 1}"
        from app.notifications.email_models import ServiceHeartbeat

        hb = await session.get(ServiceHeartbeat, "access-review")
        if hb is not None and (hb.detail or "").startswith(quarter):
            return 0
        if await _once_a_day(session, "access-review-day", hour=9) is None:
            return 0
        r = await build(session)
        c = r["counts"]
        from app.access.ease import _admins, _tell

        msg = (f"{c['sensitive']} people other than administrators hold money or control rights; {c['conflicts']} hold rights that should not sit "
               f"together; {c['ending_soon']} rights given until a date end within {SOON_DAYS} days; {c['leavers']} people who left still have extra access. "
               "Check that each is still needed.")
        admins = await _admins(session)
        await _tell(session, admins, "Quarterly access review", msg, "/dashboard/admin/access#review")
        await beat(session, "access-review", f"{quarter} told {len(admins)}")
        await beat(session, "access-review-day", today.isoformat())
        return len(admins)
    except Exception as exc:  # noqa: BLE001
        logger.warning("access_review_round_failed", error=str(exc)[:300])
        return 0
