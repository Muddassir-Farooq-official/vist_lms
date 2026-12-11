"""Shared dependencies: authenticate the request, then authorize it.

Dependency chain per protected route:
    get_current_user  ->  require_permission("x.y")  ->  route body
Resource-scope checks (e.g. "is this teacher assigned to this section")
happen inside each domain's own service layer using the CurrentUser object,
since only that domain knows how to resolve its own resource ownership.
"""
from __future__ import annotations

from datetime import datetime, timezone

import time
import uuid

import jwt
from fastapi import Cookie, Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.schemas import CurrentUser
from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import decode_access_token


# user id -> (checked_at, is_active, must_change_password, roles, permissions, must_verify_email, extra_permissions). A
# signed token alone would let a deactivated, terminated or re-roled person keep working until it expires, so the
# account is re-read from the database at most every `session_check_seconds` and what it says there wins over what the
# token claims. Rights are worked out by app/access/resolve.py (roles, custom roles, a person's own rights and end dates).
_session_ok: dict[str, tuple] = {}


def forget_all_sessions() -> None:
    """Re-read every account on its next request (after a role's rights changed)."""
    _session_ok.clear()


async def email_gate_on(db: AsyncSession) -> bool:
    """True when the administrator requires a verified email AND email can actually be sent (otherwise nobody could
    get a code, so the requirement waits until the mail server is set up again)."""
    from app.notifications.email_models import EmailSettings

    row = (await db.execute(select(EmailSettings.require_verified_email, EmailSettings.enabled, EmailSettings.host, EmailSettings.from_email)
                            .where(EmailSettings.id == 1))).one_or_none()
    return bool(row and row[0] and row[1] and row[2] and row[3])


async def _fresh_account(db: AsyncSession, user_id: str) -> tuple | None:
    """(is_active, must_change_password, roles, permissions, must_verify_email, extra_permissions)."""
    from app.access.resolve import effective
    from app.auth.models import User

    try:
        uid = uuid.UUID(str(user_id))
    except ValueError:
        return None
    row = (await db.execute(select(User.is_active, User.must_change_password, User.email, User.email_verified_at).where(User.id == uid))).one_or_none()
    if row is None:
        return None
    roles, perms, extra = await effective(db, uid)
    must_verify = not (row[2] and row[3]) and await email_gate_on(db)
    return bool(row[0]), bool(row[1]), roles, perms, must_verify, extra, await _revoked_before(str(uid))


REVOKED_KEY = "auth:revoked_before:{}"


async def revoke_access_tokens(user_id) -> None:
    """Every access token of this person issued before now stops working (password changed or reset, account switched
    off, rights taken away, signed out everywhere). Kept in Redis as long as an access token can live. Never raises."""
    import logging

    try:
        from app.core.redis import get_redis

        await get_redis().set(REVOKED_KEY.format(user_id), str(int(time.time())), ex=int(settings.jwt_access_token_expire_minutes) * 60 + 120)
    except Exception as exc:  # noqa: BLE001 - Redis down: the refresh tokens are still revoked in the database
        logging.getLogger(__name__).warning("revoke_access_tokens_failed: %s", str(exc)[:200])
    forget_session(user_id)


async def _revoked_before(user_id: str) -> int:
    try:
        from app.core.redis import get_redis

        v = await get_redis().get(REVOKED_KEY.format(user_id))
        return int(v) if v else 0
    except Exception:  # noqa: BLE001 - Redis down: rely on the database checks
        return 0


def forget_session(user_id) -> None:
    """Re-read this account from the database on its next request (after it changed, e.g. its email was verified)."""
    _session_ok.pop(str(user_id), None)


async def _decode_current_user(
    access_token_cookie: str | None, authorization: str | None, db: AsyncSession
) -> CurrentUser:
    """Shared decode logic for both variants below — accepts either the
    HttpOnly cookie (browser/Jinja flow) or a Bearer header (API
    clients). Cookie takes precedence when both are present."""
    token = access_token_cookie
    if token is None and authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1]

    if not token:
        raise AuthenticationError("Not authenticated.")

    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Session expired. Please log in again.") from exc
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Invalid session.") from exc

    user_id = str(payload["sub"])
    now = time.monotonic()
    cached = _session_ok.get(user_id)
    ttl = max(int(settings.session_check_seconds or 0), 0)
    # An account still waiting to verify its email, or to change its first password, is always re-read, so it gets in
    # the moment it does (on every server) instead of being sent back to that page for a few seconds.
    if cached is None or ttl == 0 or now - cached[0] >= ttl or cached[5] or cached[2]:
        fresh = await _fresh_account(db, user_id)
        if fresh is None or not fresh[0]:
            _session_ok.pop(user_id, None)
            raise AuthenticationError("This account is no longer active. Please contact the office.")
        cached = (now, *fresh)
        if len(_session_ok) > 5000:
            _session_ok.clear()
        _session_ok[user_id] = cached
    _, _, must_change, roles, perms, must_verify, extra, revoked_before = cached
    if revoked_before and int(payload.get("iat") or 0) < revoked_before:
        raise AuthenticationError("You were signed out (the password was changed or the account was updated). Please sign in again.")

    viewer = payload.get("va")
    return CurrentUser(
        id=payload["sub"],
        username=payload.get("username", ""),
        roles=roles,
        permissions=perms,
        extra_permissions=extra,
        # An administrator viewing someone's screens is never sent to that person's change-password form.
        must_change_password=False if viewer else must_change,
        email_verification_required=False if viewer else must_verify,
        viewing_as_by=payload.get("va_name") if viewer else None,
        viewing_as_by_id=viewer,
        viewing_as_until=datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc) if viewer and payload.get("exp") else None,
    )


async def get_current_user_allow_pending_password_change(
    access_token_cookie: str | None = Cookie(default=None, alias="access_token"),
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    """Identical to get_current_user below, EXCEPT it does not block a
    must_change_password account. Use this ONLY for the handful of
    endpoints that must stay reachable before a fresh account's
    password is changed: POST /auth/change-password itself, GET
    /auth/me (so the frontend can show 'please change your password'
    instead of erroring), and POST /auth/logout (a locked-out user
    should still be able to log out cleanly). Every other protected
    endpoint should keep using get_current_user, which enforces the
    block — see that function's docstring for why this split exists."""
    return await _decode_current_user(access_token_cookie, authorization, db)


async def get_current_user(
    access_token_cookie: str | None = Cookie(default=None, alias="access_token"),
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    """Real security fix, not a new feature: must_change_password has
    existed on the User model and in the JWT payload since early in
    this project, but nothing ever actually enforced it — a fresh
    account (issued a fixed, documented default password specifically
    BECAUSE must_change_password limits the exposure window) could call
    any endpoint its role permits without ever being forced to change
    that password first. This was explicitly flagged as a known gap in
    app/core/constants.py. Now: any account with must_change_password
    still True can reach NOTHING through this dependency except the
    three endpoints that use get_current_user_allow_pending_password_change
    instead (see that function's docstring)."""
    current_user = await _decode_current_user(access_token_cookie, authorization, db)
    if current_user.must_change_password:
        raise AuthorizationError(
            "You must change your password before accessing this. Use POST /auth/change-password."
        )
    if current_user.email_verification_required:
        raise AuthorizationError("Verify your email address before using the portal: open /verify-email.")
    return current_user


def _missing(*codes: str) -> str:
    """'You do not have the right to: Set salaries. Ask an administrator (Access control).' -- plain words, with the
    code kept at the end for support."""
    try:
        from app.access.catalog import label

        words = " or ".join(label(c) for c in codes)
    except Exception:  # noqa: BLE001
        words = " or ".join(codes)
    return f"You do not have the right to: {words}. Ask an administrator to give it to you (Access control). [Missing required permission: {codes[0]}]"


def require_permission(permission_code: str):
    """Dependency factory: `Depends(require_permission(Permissions.STUDENT_IMPORT))`."""

    async def _check(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if permission_code not in current_user.permissions:
            raise AuthorizationError(_missing(permission_code))
        return current_user

    return _check


def require_any_permission(*permission_codes: str):
    """Allow a request that holds ANY of these permissions (e.g. the administration, or the exam department for result work)."""

    async def _check(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not set(permission_codes) & set(current_user.permissions):
            raise AuthorizationError(_missing(*permission_codes))
        return current_user

    return _check


def require_any_role(*role_codes: str):
    async def _check(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if not set(role_codes) & set(current_user.roles):
            raise AuthorizationError("You do not have access to this resource.")
        return current_user

    return _check


DbSession = Depends(get_db)