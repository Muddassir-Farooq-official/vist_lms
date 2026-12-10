from __future__ import annotations

import uuid
from dataclasses import dataclass

from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.auth.models import User
from app.auth.repository import AuthRepository
from app.core.config import settings
from app.core.constants import DEFAULT_STUDENT_PASSWORD
from app.core.exceptions import AuthenticationError, BusinessRuleViolationError, RateLimitedError
from app.core.redis import get_redis
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    needs_rehash,
    refresh_token_expiry,
    verify_password,
)


@dataclass
class AuthTokens:
    access_token: str
    refresh_token: str
    expires_in_minutes: int


_DUMMY: list[str] = []


def _dummy_hash() -> str:
    """A real Argon2 hash of a random password, made once: checking against it costs what a real check costs."""
    if not _DUMMY:
        import secrets as _secrets

        _DUMMY.append(hash_password(_secrets.token_urlsafe(16)))
    return _DUMMY[0]


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = AuthRepository(session)
        self.audit = AuditService(session)

    async def _roles_and_permissions(self, user: User) -> tuple[list[str], list[str]]:
        from app.access.resolve import effective

        roles, perms, _extra = await effective(self.session, user.id)
        return roles, perms

    async def _check_rate_limit(self, *, username: str, ip: str | None) -> None:
        """Only FAILED sign-ins count (counted in _count_failure). Two limits:
        - per (username, ip): one source hammering one account;
        - per username across all sources: rotating IPs. This one is NOT applied to an IP the
          person has signed in from successfully in the last 30 days, so a stranger guessing
          passwords cannot lock the real user out of their own account (lockout denial of service)."""
        redis = get_redis()
        per_ip = int(await redis.get(f"ratelimit:login:{username}:{ip or 'unknown'}") or 0)
        if per_ip >= settings.rate_limit_login_per_minute:
            raise RateLimitedError("Too many wrong passwords. Please wait a minute and try again.")
        if ip and int(await redis.get(f"ratelimit:login:ip:{ip}") or 0) >= int(getattr(settings, "rate_limit_login_failures_per_ip_per_hour", 100) or 100):
            raise RateLimitedError("Too many wrong passwords from this network. Please wait a while and try again.")
        total = int(await redis.get(f"ratelimit:login:global:{username}") or 0)
        if total >= settings.rate_limit_login_per_username_per_hour and not await self._known_place(username, ip):
            raise RateLimitedError("Too many wrong passwords for this account from different places. Try again later, "
                                   "from a computer you normally use, or ask the office for a new one-time password.")

    async def _known_place(self, username: str, ip: str | None) -> bool:
        if not ip:
            return False
        from datetime import timedelta

        from app.auth.models import LoginAttempt

        since = datetime.now(timezone.utc) - timedelta(days=30)
        row = (await self.session.execute(select(LoginAttempt.id).where(
            LoginAttempt.username_attempted == username, LoginAttempt.ip_address == ip,
            LoginAttempt.success.is_(True), LoginAttempt.created_at >= since).limit(1))).first()
        return row is not None

    async def _count_failure(self, *, username: str, ip: str | None) -> None:
        redis = get_redis()
        k1 = f"ratelimit:login:{username}:{ip or 'unknown'}"
        if await redis.incr(k1) == 1:
            await redis.expire(k1, 60)
        k2 = f"ratelimit:login:global:{username}"
        if await redis.incr(k2) == 1:
            await redis.expire(k2, 3600)
        if ip:                                   # many usernames tried from one address (password spraying)
            k3 = f"ratelimit:login:ip:{ip}"
            if await redis.incr(k3) == 1:
                await redis.expire(k3, 3600)

    async def _clear_failures(self, *, username: str, ip: str | None) -> None:
        await get_redis().delete(f"ratelimit:login:{username}:{ip or 'unknown'}")

    async def _deactivation_reason(self, user: User) -> str:
        """Only ever called after the password has already been
        confirmed correct — see the ordering note in login() above.
        Deliberately specific rather than a generic 'account disabled':
        a suspended/dropped/graduated student or a terminated employee
        needs to know why, not just that something's wrong, and this is
        an internal institutional system, not a public consumer app
        where confirming account state to a verified credential holder
        is a meaningful information-leak concern."""
        from app.employees.models import Employee, EmployeeStatus
        from app.students.models import Student, StudentStatus

        student = (
            await self.session.execute(select(Student).where(Student.user_id == user.id))
        ).scalar_one_or_none()
        if student is not None:
            if student.status == StudentStatus.SUSPENDED:
                return "Your account has been suspended. Contact the office for details."
            if student.status == StudentStatus.DROPPED:
                return "Your account has been deactivated because your enrollment was dropped."
            if student.status == StudentStatus.GRADUATED:
                return "Your account has been deactivated because you have graduated."

        employee = (
            await self.session.execute(select(Employee).where(Employee.user_id == user.id))
        ).scalar_one_or_none()
        if employee is not None and employee.status == EmployeeStatus.TERMINATED:
            return "Your account has been deactivated. Contact the office for details."

        return "Your account has been deactivated. Contact the office for details."

    async def login(
        self, *, username: str, password: str, ip: str | None, user_agent: str | None
    ) -> tuple[User, AuthTokens]:
        user = await self.check_password(username=username, password=password, ip=ip, user_agent=user_agent)
        return user, await self.start_session(user, ip=ip, user_agent=user_agent)

    async def check_password(self, *, username: str, password: str, ip: str | None, user_agent: str | None) -> User:
        """Username and password only (rate limits, lock-out reasons, rehash). Issues nothing: start_session() does,
        straight away or after the two-step code (app/auth/two_factor.py)."""
        await self._check_rate_limit(username=username, ip=ip)

        user = await self.repo.get_user_by_username(username)
        # Password checked BEFORE the is_active check, deliberately —
        # giving a specific "your account is suspended" reason is only
        # safe once we already know the password was correct. Checking
        # is_active first (the previous behavior) would let someone
        # confirm a username exists and is deactivated without ever
        # having the right password, which is exactly the information
        # leak this ordering avoids.
        # an unknown username takes as long as a known one (a hash is checked either way), so timing never tells which exist
        password_ok = verify_password(password, user.password_hash if user else _dummy_hash())
        password_ok = password_ok and bool(user)

        success = password_ok and bool(user) and user.is_active
        if success:
            await self.repo.record_login_attempt(username_attempted=username, user_id=user.id, success=True, ip_address=ip, user_agent=user_agent)
        else:
            # A failed sign-in ends in an error, which rolls the request back; write the evidence in its own
            # committed session so it is kept (audit SEC-03).
            from app.core.side_log import committed_now

            async def _write(uid):
                async with committed_now(self.session) as side:
                    await AuthRepository(side).record_login_attempt(username_attempted=username, user_id=uid, success=False,
                                                                    ip_address=ip, user_agent=user_agent)
                    if not password_ok or user is None:
                        await AuditService(side).log(actor_user_id=None, action="auth.login_failed", entity_type="user", entity_id=None,
                                                     metadata={"username": username}, ip=ip, user_agent=user_agent)
                    else:
                        await AuditService(side).log(actor_user_id=uid, action="auth.login_blocked_inactive", entity_type="user", entity_id=uid,
                                                     metadata={"username": username}, ip=ip, user_agent=user_agent)

            try:
                await _write(user.id if user else None)
            except IntegrityError:
                # The account row is not committed yet (created in this same transaction): keep the evidence without the link.
                await _write(None)

        if not password_ok or user is None:
            await self._count_failure(username=username, ip=ip)
            raise AuthenticationError("Invalid username or password.")

        if not user.is_active:
            raise AuthenticationError(await self._deactivation_reason(user))

        # Opportunistic rehash-on-login: this is the only place the
        # plaintext password is ever available, so it's the only place
        # a hash can be transparently upgraded to the hasher's current
        # parameters (e.g. if PasswordHasher's time/memory cost is
        # tightened later). needs_rehash() has existed since this
        # module was written but was never actually called anywhere —
        # meaning no existing user's hash could ever have been
        # upgraded even if the parameters had changed. Placed after the
        # is_active check so a suspended/deactivated account's hash is
        # never touched.
        await self._clear_failures(username=username, ip=ip)
        if needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        return user

    async def start_session(self, user: User, *, ip: str | None, user_agent: str | None) -> AuthTokens:
        """Access + refresh tokens for a person whose sign-in is complete."""
        roles, perms = await self._roles_and_permissions(user)
        access_token = create_access_token(
            user_id=user.id,
            username=user.username,
            roles=roles,
            permissions=perms,
            must_change_password=user.must_change_password,
        )

        raw_refresh = generate_refresh_token()
        family_id = uuid.uuid4()
        await self.repo.create_refresh_token(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_refresh),
            family_id=family_id,
            expires_at=refresh_token_expiry(),
            user_agent=user_agent,
            ip_address=ip,
        )

        from datetime import datetime, timezone

        user.last_login_at = datetime.now(timezone.utc)

        await self.audit.log(
            actor_user_id=user.id,
            action="auth.login_success",
            entity_type="user",
            entity_id=user.id,
            ip=ip,
            user_agent=user_agent,
        )

        return AuthTokens(
            access_token=access_token,
            refresh_token=raw_refresh,
            expires_in_minutes=settings.jwt_access_token_expire_minutes,
        )

    async def refresh(
        self, *, raw_refresh_token: str, ip: str | None, user_agent: str | None
    ) -> tuple[User, AuthTokens]:
        token_hash = hash_refresh_token(raw_refresh_token)
        existing = await self.repo.get_refresh_token_by_hash(token_hash)

        if existing is None:
            raise AuthenticationError("Invalid refresh token.")

        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)

        if existing.revoked_at is not None:
            # Reuse of an already-rotated/revoked token — treat as a stolen
            # token scenario and kill the whole family (Section 21).
            await self.repo.revoke_token_family(existing.family_id)
            await self.audit.log(
                actor_user_id=existing.user_id,
                action="auth.refresh_reuse_detected",
                entity_type="refresh_token",
                entity_id=existing.id,
                ip=ip,
                user_agent=user_agent,
            )
            raise AuthenticationError("Refresh token has been revoked.")

        if existing.expires_at < now:
            raise AuthenticationError("Refresh token has expired.")

        user = await self.repo.get_user_by_id(existing.user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("Account is not active.")

        # Rotate: issue a new token in the same family, revoke the old one.
        raw_new = generate_refresh_token()
        new_token = await self.repo.create_refresh_token(
            user_id=user.id,
            token_hash=hash_refresh_token(raw_new),
            family_id=existing.family_id,
            expires_at=refresh_token_expiry(),
            user_agent=user_agent,
            ip_address=ip,
        )
        await self.repo.revoke_token(existing, replaced_by_id=new_token.id)

        roles, perms = await self._roles_and_permissions(user)
        access_token = create_access_token(
            user_id=user.id,
            username=user.username,
            roles=roles,
            permissions=perms,
            must_change_password=user.must_change_password,
        )

        return user, AuthTokens(
            access_token=access_token,
            refresh_token=raw_new,
            expires_in_minutes=settings.jwt_access_token_expire_minutes,
        )

    async def logout(self, *, raw_refresh_token: str) -> None:
        token_hash = hash_refresh_token(raw_refresh_token)
        existing = await self.repo.get_refresh_token_by_hash(token_hash)
        if existing is not None and existing.revoked_at is None:
            await self.repo.revoke_token(existing)

    async def change_password(
        self, *, user: User, current_password: str, new_password: str, current_refresh_token: str | None = None,
    ) -> None:
        if not verify_password(current_password, user.password_hash):
            raise AuthenticationError("Current password is incorrect.")
        if verify_password(new_password, user.password_hash):
            raise BusinessRuleViolationError("Choose a password different from your current one.")
        if new_password.strip().lower() in {DEFAULT_STUDENT_PASSWORD.lower(), (user.username or "").lower()}:
            raise BusinessRuleViolationError("That password is too easy to guess. Choose something only you know.")
        user.password_hash = hash_password(new_password)
        user.must_change_password = False
        user.temp_password = None
        # End every OTHER session (e.g. a stolen one), but keep this one
        # alive — the forced first-login change continues straight into
        # the dashboard on the same session.
        await self.repo.revoke_all_for_user(
            user.id,
            except_token_hash=hash_refresh_token(current_refresh_token) if current_refresh_token else None,
        )
        await self.audit.log(
            actor_user_id=user.id,
            action="auth.password_changed",
            entity_type="user",
            entity_id=user.id,
        )