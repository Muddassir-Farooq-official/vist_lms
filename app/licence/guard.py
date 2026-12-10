"""Applies the licence to every request (app/licence/state.py):

  * a module switched off by the plan: its pages answer "not part of your plan" (403) and its API is refused (403);
  * read-only: every change through the API is refused (423) -- reading, downloading and exporting still work, and so
    do signing in and out, notifications and the console's own private API. Nothing is ever deleted.

Pure ASGI (no request body is read). Before any licence is set nothing is ever refused.
"""
from __future__ import annotations

import json

from app.licence import state, usage
from app.licence.catalog import MODULES, module_of

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# What still works while read-only: signing in / out and passwords, notifications and phone alerts, leaving "view as",
# top-bar banners, and the owner console (which can always prepare a complete copy of the institute's data for them).
READ_ONLY_ALLOWED = ("/api/v1/auth/", "/api/v1/notifications/", "/api/v1/push/", "/api/v1/view-as/", "/api/v1/banners/",
                     "/internal/console/")


def _json(status: int, code: str, message: str):
    body = json.dumps({"error": {"code": code, "message": message, "details": None}}).encode()
    return status, [(b"content-type", b"application/json"), (b"cache-control", b"no-store")], body


def _page(title: str, message: str):
    from html import escape

    body = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{escape(title)}</title><link rel='stylesheet' href='/static/css/dashboard.css'></head>"
            f"<body class='licence-stop'><main style='max-width:560px;margin:12vh auto;padding:24px;font-family:system-ui,sans-serif'>"
            f"<h1 style='font-size:1.4rem'>{escape(title)}</h1><p>{escape(message)}</p>"
            f"<p><a href='javascript:history.back()'>Go back</a></p></main></body></html>").encode()
    return 403, [(b"content-type", b"text/html; charset=utf-8"), (b"cache-control", b"no-store")], body


def _contact(lic) -> str:
    return f" {lic.contact}." if lic.contact else " Please contact the administration."


class LicenceGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if not (path.startswith("/api/") or path.startswith("/dashboard/")):
            await self.app(scope, receive, send)
            return
        method = scope.get("method", "GET")
        lic = await state.current()
        if not lic.set:
            usage.hit(path, method)
            await self.app(scope, receive, send)
            return
        refused = self._check(scope, path, lic)
        usage.hit(path, method, blocked=refused is not None and refused[0] == 403)
        if refused is None:
            await self.app(scope, receive, send)
            return
        status, headers, body = refused
        await send({"type": "http.response.start", "status": status, "headers": headers + [(b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})

    def _check(self, scope, path: str, lic):
        parts = path.split("/")
        if path.startswith("/api/v1/") and len(parts) > 3:
            off = module_of("api", parts[3], lic.modules)
            if off:
                return _json(403, "NOT_IN_PLAN", f"{MODULES[off]['label']} is not part of this institute's plan.{_contact(lic)}")
            if scope.get("method", "GET") not in SAFE_METHODS and lic.read_only and not path.startswith(READ_ONLY_ALLOWED):
                why = lic.read_only_reason or "The subscription has ended"
                return _json(423, "READ_ONLY", f"The portal is read-only for now: {why.rstrip('.')}. You can still see and download "
                                               f"everything, but nothing can be changed.{_contact(lic)}")
            return None
        if path.startswith("/dashboard/") and len(parts) > 2:
            off = module_of("portals", parts[2], lic.modules) or (module_of("pages", parts[3], lic.modules) if len(parts) > 3 else None)
            if off:
                return _page("Not part of your plan", f"{MODULES[off]['label']} is not part of this institute's plan.{_contact(lic)}")
        return None
