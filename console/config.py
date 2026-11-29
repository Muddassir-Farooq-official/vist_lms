"""The console's settings, from its own environment file (/opt/lms-console/console.env, written by sites.sh console-setup)."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class ConsoleSettings:
    owner_username: str
    owner_password_hash: str          # argon2
    totp_secret: str                  # base32, the owner's authenticator app
    session_secret: str
    db_path: str
    public_url: str
    poll_seconds: int
    secure_cookies: bool
    dev: bool                         # tests / local only: no HTTPS cookies, no poller

    @classmethod
    def from_env(cls) -> "ConsoleSettings":
        e = os.environ.get
        pw_hash = e("CONSOLE_OWNER_PASSWORD_HASH", "")
        if not pw_hash and e("CONSOLE_OWNER_PASSWORD_HASH_B64"):
            # sites.sh writes it base64-encoded: an argon2 hash is full of "$", which env files would try to expand
            import base64

            pw_hash = base64.b64decode(e("CONSOLE_OWNER_PASSWORD_HASH_B64", "")).decode()
        return cls(owner_username=e("CONSOLE_OWNER_USERNAME", ""), owner_password_hash=pw_hash,
                   totp_secret=e("CONSOLE_TOTP_SECRET", ""), session_secret=e("CONSOLE_SESSION_SECRET", ""),
                   db_path=e("CONSOLE_DB", "/data/console.db"), public_url=e("CONSOLE_PUBLIC_URL", "").rstrip("/"),
                   poll_seconds=max(60, int(e("CONSOLE_POLL_SECONDS", "300") or 300)),
                   secure_cookies=e("CONSOLE_SECURE_COOKIES", "1") != "0", dev=e("CONSOLE_DEV", "0") == "1")

    def problems(self) -> list[str]:
        out = []
        if not self.owner_username:
            out.append("CONSOLE_OWNER_USERNAME is empty")
        if not self.owner_password_hash.startswith("$argon2"):
            out.append("CONSOLE_OWNER_PASSWORD_HASH is not an argon2 hash")
        if len(self.totp_secret) < 16:
            out.append("CONSOLE_TOTP_SECRET is missing")
        if len(self.session_secret) < 32:
            out.append("CONSOLE_SESSION_SECRET must be at least 32 characters")
        return out
