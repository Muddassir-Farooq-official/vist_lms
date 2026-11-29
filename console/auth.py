"""Owner sign-in: username + password (argon2) + the 6-digit code from the owner's authenticator app, every time.

The session is a signed cookie (HMAC-SHA256 with CONSOLE_SESSION_SECRET), HttpOnly, SameSite=Strict, Secure, 12 hours.
After 5 wrong attempts in 15 minutes, sign-in is closed for 15 minutes. A code can be used only once.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import struct
import time

COOKIE = "console_session"
SESSION_SECONDS = 12 * 3600
_failures: list[float] = []


# ------------------------------------------------------------------ codes (RFC 6238), as app/auth/two_factor.py
def _code_at(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    return str((struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000).zfill(6)


def code_now(secret: str, at: float | None = None) -> str:
    return _code_at(secret, int((at if at is not None else time.time()) // 30))


def matching_step(secret: str, code: str, at: float | None = None) -> int | None:
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != 6:
        return None
    n = int((at if at is not None else time.time()) // 30)
    for c in (n, n - 1, n + 1):
        if hmac.compare_digest(_code_at(secret, c), code):
            return c
    return None


# ------------------------------------------------------------------ password
def password_ok(stored_hash: str, password: str) -> bool:
    from argon2 import PasswordHasher
    from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

    try:
        return PasswordHasher().verify(stored_hash, password or "")
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def hash_password(password: str) -> str:
    from argon2 import PasswordHasher

    return PasswordHasher().hash(password)


# ------------------------------------------------------------------ throttling
def locked_for() -> int:
    """Seconds sign-in stays closed (0 = open)."""
    now = time.time()
    _failures[:] = [t for t in _failures if now - t < 900]
    if len(_failures) >= 5:
        return int(900 - (now - _failures[-5]))
    return 0


def failed() -> None:
    _failures.append(time.time())


def reset_failures() -> None:
    _failures.clear()


# ------------------------------------------------------------------ the session cookie
def _sign(secret: str, payload: bytes) -> str:
    return base64.urlsafe_b64encode(hmac.new(secret.encode(), payload, hashlib.sha256).digest()).decode().rstrip("=")


def make_session(secret: str, username: str) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"u": username, "exp": int(time.time()) + SESSION_SECONDS}).encode()).decode().rstrip("=")
    return payload + "." + _sign(secret, payload.encode())


def read_session(secret: str, cookie: str | None) -> str | None:
    if not cookie or "." not in cookie:
        return None
    payload, sig = cookie.rsplit(".", 1)
    if not hmac.compare_digest(_sign(secret, payload.encode()), sig):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, TypeError):
        return None
    if int(data.get("exp", 0)) < time.time():
        return None
    return data.get("u")
