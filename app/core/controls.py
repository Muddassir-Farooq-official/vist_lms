"""Separation-of-duties helpers: nobody approves their own work, and the institute can never be left without an administrator."""
from __future__ import annotations

import uuid
from typing import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import Permission, Role, RolePermission, User, UserRole
from app.auth.permissions import Roles
from app.core.exceptions import BusinessRuleViolationError


def refuse_self(actor_id, other_id, message: str) -> None:
    """Raise `message` when the person acting is the same person who made the thing being decided."""
    if actor_id is not None and other_id is not None and str(actor_id) == str(other_id):
        raise BusinessRuleViolationError(message)


async def ensure_another_admin(session: AsyncSession, user_id: uuid.UUID) -> None:
    """If `user_id` is an active administrator, make sure at least one OTHER active administrator remains."""
    admins = set((await session.execute(
        select(User.id).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
        .where(Role.code == Roles.ADMIN, User.is_active.is_(True)))).scalars().all())
    if user_id in admins and not (admins - {user_id}):
        raise BusinessRuleViolationError("This is the last active administrator; give someone else Administrator access first.")


async def four_eyes(session: AsyncSession, actor_id, made_by: Iterable, permission: str, message: str) -> bool:
    """One approval is final (owner decision, 1.81): whoever holds the right decides, even on work they did themselves;
    nobody waits for a second administrator. Returns True when the actor also did the work, so the caller records that
    in the activity log (who prepared it and who approved it stay visible)."""
    return actor_id is not None and str(actor_id) in {str(m) for m in made_by if m is not None}
