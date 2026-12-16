"""More control over each institute, from the owner console (docs/owner-console.md "Control").

Through the institute's own private API (app/licence/console_ops.py, its key): administrators and their passwords,
sign-ins and activity, messages (top bars + notifications), the complete package (database + files + restore guide).
Through the server's request folder (scripts/server/rollout.sh, like Updates): restart, switch off / on, recent errors.

A password change and a package download each ask for a NEW 6-digit code from the owner's authenticator app.
"""
from __future__ import annotations

import secrets
import time

import httpx

from console import auth, service, updates
from console.db import DB

TICKET_SECONDS = 300
_tickets: dict[str, dict] = {}            # one-time download tickets: {ticket: {"inst": id, "job": id, "exp": t}}


class ControlError(Exception):
    pass


def check_code(db: DB, secret: str | None, code: str | None) -> None:
    """A fresh 6-digit code (never one already used, here or to sign in)."""
    if not secret:
        raise ControlError("The console has no authenticator set up.")
    step = auth.matching_step(secret, code or "")
    if step is None:
        raise ControlError("That 6-digit code is not right. Use the code your app shows now.")
    if step <= int(db.get("totp_last_step", 0)):
        raise ControlError("That code was already used. Wait for the next one (it changes every 30 seconds).")
    db.put("totp_last_step", step)


# ------------------------------------------------------------------ through the institute's private API
async def admins(inst: dict) -> dict:
    return await service.call(inst, "GET", "/internal/console/admins")


async def set_admin_password(db: DB, inst: dict, *, username: str, password: str, end_sessions: bool, reset_two_step: bool) -> dict:
    out = await service.call(inst, "PUT", "/internal/console/admin-password",
                             {"username": username, "password": password, "end_sessions": end_sessions, "reset_two_step": reset_two_step})
    db.log("admin.password", f"new password for {username}" + (", sessions ended" if end_sessions else "")
           + (", two-step sign-in reset" if reset_two_step else ""), inst["id"])
    return out


async def reset_admin_two_step(db: DB, inst: dict, *, username: str) -> dict:
    out = await service.call(inst, "POST", "/internal/console/admin-two-step-reset", {"username": username})
    db.log("admin.two_step_reset", f"sign-in code app switched off for {username} (sets it up again at the next sign-in)", inst["id"])
    return out


async def activity(inst: dict) -> dict:
    return await service.call(inst, "GET", "/internal/console/activity")


async def messages(inst: dict) -> dict:
    return await service.call(inst, "GET", "/internal/console/messages")


async def send_message(db: DB, inst: dict, body: dict) -> dict:
    out = await service.call(inst, "POST", "/internal/console/messages", body)
    db.log("message.sent", f"to {'everyone' if body.get('audience') == 'EVERYONE' else 'administrators'} for {body.get('days')} day(s): "
                           f"{body.get('message', '')[:120]}", inst["id"])
    return out


async def closure(inst: dict) -> dict:
    return await service.call(inst, "GET", "/internal/console/closure")


async def set_closure(db: DB, inst: dict, body: dict) -> dict:
    out = await service.call(inst, "PUT", "/internal/console/closure", body)
    db.log("portal." + ("closed" if body.get("closed") else "reopened"), (body.get("title") or "") if body.get("closed") else "", inst["id"])
    try:
        await service.refresh(db, inst)          # the billing page shows open / closed from the latest status: update it now
    except Exception:  # noqa: BLE001 - the next 5-minute round does it anyway
        pass
    return out


async def admission_bot(inst: dict) -> dict:
    return await service.call(inst, "GET", "/internal/console/admission-bot")


async def set_admission_bot(db: DB, inst: dict, enabled: bool) -> dict:
    out = await service.call(inst, "PUT", "/internal/console/admission-bot", {"enabled": enabled})
    db.log("admission_bot." + ("on" if enabled else "off"), "", inst["id"])
    return out


async def designs(inst: dict) -> dict:
    return await service.call(inst, "GET", "/internal/console/designs")


async def set_design(db: DB, inst: dict, key: str, value: str) -> dict:
    out = await service.call(inst, "PUT", "/internal/console/designs", {"key": key, "value": value})
    db.log("design.changed", f"{key}: {value}", inst["id"])
    return out


EDITIONS = {"university": "University", "school": "School & College"}


def product_names(db: DB) -> dict:
    """The product name of each edition (owner console → Plans → Products), shown on the institutes' pages."""
    names = db.get("product_names", {}) or {}
    return {k: str(names.get(k) or "") for k in EDITIONS}


async def edition(inst: dict) -> dict:
    return await service.call(inst, "GET", "/internal/console/edition")


async def set_edition(db: DB, inst: dict, kind: str) -> dict:
    """Which product this institute runs. Sends the edition's product name with it."""
    out = await service.call(inst, "PUT", "/internal/console/edition", {"kind": kind, "product": product_names(db)[kind]})
    db.log("edition.changed", EDITIONS[kind], inst["id"])
    try:
        await service.refresh(db, inst)
    except Exception:  # noqa: BLE001 - the next round shows it anyway
        pass
    return out


async def remove_message(db: DB, inst: dict, message_id: str) -> dict:
    out = await service.call(inst, "DELETE", f"/internal/console/messages/{message_id}")
    db.log("message.removed", message_id, inst["id"])
    return out


async def ask_package(db: DB, inst: dict) -> dict:
    out = await service.call(inst, "POST", "/internal/console/exports")
    db.put(f"package:{inst['id']}", str(out["id"]))
    if not out.get("already"):
        db.log("package.asked", "complete package (database + files) being prepared", inst["id"])
    return out


async def package(db: DB, inst: dict) -> dict | None:
    job = db.get(f"package:{inst['id']}")
    if not job:
        return None
    try:
        return await service.call(inst, "GET", f"/internal/console/exports/{job}")
    except service.InstituteError:
        return None


def new_ticket(inst_id: int, job: str) -> str:
    now = time.time()
    for k in [k for k, v in _tickets.items() if v["exp"] < now]:
        _tickets.pop(k, None)
    t = secrets.token_urlsafe(24)
    _tickets[t] = {"inst": inst_id, "job": job, "exp": now + TICKET_SECONDS}
    return t


def use_ticket(ticket: str) -> dict | None:
    v = _tickets.pop(ticket, None)
    return v if v and v["exp"] >= time.time() else None


async def open_download(inst: dict, job: str) -> tuple[httpx.AsyncClient, httpx.Response]:
    """The institute's file, streamed (it can be hundreds of MB): the caller closes both."""
    client = service.client_for(inst)                     # its timeout is per read, so a big file streams fine
    try:
        r = await client.send(client.build_request("GET", f"/internal/console/exports/{job}/download"), stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        raise ControlError(f"Could not reach the institute: {type(e).__name__}") from e
    if r.status_code != 200:
        await r.aclose()
        await client.aclose()
        raise ControlError("The package is not ready or has expired (it is kept 1 hour). Prepare a new one.")
    return client, r


# ------------------------------------------------------------------ through the server (as root, within a minute)
SERVER_ACTIONS = {"restart": "restart", "off": "off", "on": "on", "logs": "logs"}


def server_action(db: DB, inst: dict, action: str) -> str:
    if action not in SERVER_ACTIONS:
        raise ControlError("Unknown action.")
    if action in ("off", "on") and inst["slug"] == "vertex":
        raise ControlError("Vertex is the server's own institute: it cannot be switched off from here.")
    try:
        return updates.ask(db, action, name=inst["slug"])
    except updates.UpdateError as e:
        raise ControlError(str(e)) from e


def logs(inst: dict) -> dict:
    p = updates.folder() / "logs" / f"{inst['slug']}.txt"
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
        return {"taken": True, "text": text[-200_000:], "lines": max(0, text.count("\n") - 1), "at": p.stat().st_mtime}
    except OSError:
        return {"taken": False, "text": "", "lines": 0, "at": None}


# ------------------------------------------------------------------ the whole server (from the snapshots)
def server(db: DB) -> dict:
    """The server's disk, memory, load and every site, as the institutes last reported it (Vertex sees every site)."""
    best = None
    for inst in db.all("SELECT * FROM institutes ORDER BY slug != 'vertex', name"):
        snap = service.snapshot(db, inst["id"])
        srv = (((snap or {}).get("data") or {}).get("server") or {})
        data = srv.get("data") or {}
        if not data:
            continue
        if best is None or (data.get("owner") and not best[1].get("owner")):
            best = (inst, data, srv)
    if best is None:
        return {"ready": False}
    inst, data, srv = best
    return {"ready": True, "from": inst["name"], "taken_at": srv.get("taken_at"), "server": data.get("server") or {},
            "sites": data.get("sites") or [], "problems": srv.get("problems") or []}

