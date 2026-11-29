"""Alerts to the owner: by email and/or WhatsApp (the same Meta template or link gateway the institutes use, app/sms/whatsapp.py).

Every round (every CONSOLE_POLL_SECONDS, 5 minutes by default) each institute's status is read and its problems compared
with the open ones: a new problem is sent once (an institute that stops answering only after a second round, so a
restart does not wake anyone), and when it clears a short "resolved" follows. Nothing is sent twice for the same thing.
"""
from __future__ import annotations

import asyncio
import re
import smtplib
import ssl
from email.message import EmailMessage

import httpx

from console import service
from console.db import DB, now

DEFAULTS = {"email": {"on": False, "host": "", "port": 587, "security": "starttls", "username": "", "password": "", "from": "", "to": ""},
            "whatsapp": {"on": False, "mode": "META", "meta_phone_number_id": "", "meta_token": "", "meta_template_text": "",
                         "meta_template_language": "en", "link_url": "", "link_method": "GET", "link_body": "", "link_api_key": "",
                         "link_sender": "", "link_success_marker": "", "to": ""}}
SECRET_FIELDS = {("email", "password"), ("whatsapp", "meta_token"), ("whatsapp", "link_api_key")}
_ICON = {"DOWN": "\U0001F534", "BACKUP": "\U0001F4BE", "VERIFY": "\U0001F9EA", "HELPER": "⚙️", "SERVER": "\U0001F5A5️", "LICENCE": "\U0001F4C5"}


def get_settings(db: DB) -> dict:
    s = db.get("alerts", {}) or {}
    return {k: {**DEFAULTS[k], **(s.get(k) or {})} for k in DEFAULTS}


def public_settings(db: DB) -> dict:
    """For the screen: secrets are never sent back, only whether they are set."""
    s = get_settings(db)
    for ch, f in SECRET_FIELDS:
        s[ch][f + "_set"] = bool(s[ch].get(f))
        s[ch][f] = ""
    return s


def save_settings(db: DB, new: dict) -> None:
    cur = get_settings(db)
    for ch in DEFAULTS:
        for k, v in (new.get(ch) or {}).items():
            if k not in DEFAULTS[ch]:
                continue
            if (ch, k) in SECRET_FIELDS and not v:
                continue                                    # empty = keep the saved secret
            cur[ch][k] = v
    db.put("alerts", cur)


# ------------------------------------------------------------------ sending
def _send_email(cfg: dict, subject: str, body: str) -> tuple[bool, str]:
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, cfg["from"] or cfg["username"], cfg["to"]
    msg.set_content(body)
    try:
        if cfg.get("security") == "ssl":
            s = smtplib.SMTP_SSL(cfg["host"], int(cfg["port"]), timeout=20, context=ssl.create_default_context())
        else:
            s = smtplib.SMTP(cfg["host"], int(cfg["port"]), timeout=20)
            if cfg.get("security") == "starttls":
                s.starttls(context=ssl.create_default_context())
        with s:
            if cfg.get("username"):
                s.login(cfg["username"], cfg["password"])
            s.send_message(msg)
        return True, "sent"
    except (OSError, smtplib.SMTPException) as e:
        return False, f"{type(e).__name__}: {str(e)[:150]}"


async def _send_whatsapp(cfg: dict, body: str) -> tuple[bool, str]:
    from app.sms.whatsapp import WhatsAppConfig, send

    wc = WhatsAppConfig(mode=cfg.get("mode") or "META", send_documents=False,
                        meta_phone_number_id=cfg.get("meta_phone_number_id"), meta_token=cfg.get("meta_token"),
                        meta_template_text=cfg.get("meta_template_text"), meta_template_language=cfg.get("meta_template_language") or "en",
                        link_url=cfg.get("link_url"), link_method=cfg.get("link_method") or "GET", link_body=cfg.get("link_body"),
                        link_api_key=cfg.get("link_api_key"), link_sender=cfg.get("link_sender"),
                        link_success_marker=cfg.get("link_success_marker"))
    if not wc.ready:
        return False, "WhatsApp is not fully set up"
    async with httpx.AsyncClient(timeout=20) as c:
        return await send(c, wc, cfg["to"], body[:1000], None)


async def send_all(db: DB, subject: str, body: str) -> list[str]:
    """Send on every channel switched on. Returns what happened, one line per channel."""
    s = get_settings(db)
    out = []
    if s["email"]["on"] and s["email"]["host"] and s["email"]["to"]:
        ok, why = await asyncio.to_thread(_send_email, s["email"], subject, body)
        out.append(f"email: {why}")
    if s["whatsapp"]["on"] and s["whatsapp"]["to"]:
        ok, why = await _send_whatsapp(s["whatsapp"], f"{subject}\n{body}")
        out.append(f"whatsapp: {why}")
    db.log("alert.sent", f"{subject} | {'; '.join(out) or 'no channel is switched on'}")
    return out


# ------------------------------------------------------------------ one round
def _key(inst_id: int, kind: str, message: str) -> str:
    if kind in ("SERVER", "LICENCE"):
        return f"{inst_id}:{kind}:{re.sub(r'[0-9]+', '#', message)[:80]}"
    return f"{inst_id}:{kind}"


async def round_once(db: DB, public_url: str = "") -> dict:
    """Read every institute, update the open problems and send what is new or resolved."""
    sent, opened, closed = 0, 0, 0
    seen: set[str] = set()
    for inst in db.all("SELECT * FROM institutes ORDER BY name"):
        snap = await service.refresh(db, inst)
        for kind, msg in service.problems_for(inst, snap):
            k = _key(inst["id"], kind, msg)
            seen.add(k)
            row = db.one("SELECT * FROM issues WHERE key = ?", k)
            if row is None or row["resolved_at"]:
                db.run("""INSERT INTO issues (key, institute_id, kind, message, first_seen, last_seen, notified_at, resolved_at)
                          VALUES (?, ?, ?, ?, ?, ?, NULL, NULL) ON CONFLICT(key) DO UPDATE SET message = excluded.message,
                          first_seen = excluded.first_seen, last_seen = excluded.last_seen, notified_at = NULL, resolved_at = NULL""",
                       k, inst["id"], kind, msg, now(), now())
                opened += 1
                row = db.one("SELECT * FROM issues WHERE key = ?", k)
                if kind == "DOWN":
                    continue                            # wait for a second round before waking anyone
            else:
                db.run("UPDATE issues SET message = ?, last_seen = ? WHERE key = ?", msg, now(), k)
            if not row["notified_at"]:
                await send_all(db, f"{_ICON.get(kind, '!')} {inst['name']}: {msg}",
                               f"{inst['name']} ({inst['slug']}): {msg}\n{public_url + '/institutes/' + str(inst['id']) if public_url else ''}".strip())
                db.run("UPDATE issues SET notified_at = ? WHERE key = ?", now(), k)
                sent += 1
    for row in db.all("SELECT * FROM issues WHERE resolved_at IS NULL"):
        if row["key"] in seen:
            continue
        db.run("UPDATE issues SET resolved_at = ? WHERE key = ?", now(), row["key"])
        closed += 1
        if row["notified_at"]:
            inst = db.one("SELECT name FROM institutes WHERE id = ?", row["institute_id"]) or {"name": "An institute"}
            await send_all(db, f"✅ {inst['name']}: resolved", f"Resolved: {row['message']}")
            sent += 1
    db.put("last_round", now())
    return {"sent": sent, "opened": opened, "closed": closed}


async def loop(db: DB, seconds: int, public_url: str) -> None:
    await asyncio.sleep(20)
    while True:
        try:
            await round_once(db, public_url)
        except Exception as e:                              # noqa: BLE001 - never let the checks stop
            db.log("round.failed", f"{type(e).__name__}: {e}"[:500])
        await asyncio.sleep(seconds)
