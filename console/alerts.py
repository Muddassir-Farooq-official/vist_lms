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


async def send_to(db: DB, subject: str, body: str, *, email: str | None = None, phone: str | None = None) -> list[str]:
    """Send to someone else (an institute's billing contact) on the channels you set up under Alerts."""
    s = get_settings(db)
    out = []
    if email and s["email"]["on"] and s["email"]["host"]:
        ok, why = await asyncio.to_thread(_send_email, {**s["email"], "to": email}, subject, body)
        out.append(f"email to {email}: {why}")
    if phone and s["whatsapp"]["on"]:
        ok, why = await _send_whatsapp({**s["whatsapp"], "to": phone}, body)
        out.append(f"whatsapp to {phone}: {why}")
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
    try:
        from console import linking

        await linking.pickup(db)                              # institutes the server handed over ("Add from this server")
    except Exception as e:                                   # noqa: BLE001 - never stop the health checks
        db.log("link.failed", f"{type(e).__name__}: {e}"[:300])
    for inst in db.all("SELECT * FROM institutes ORDER BY name"):
        snap = await service.refresh(db, inst, record=True)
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
    try:
        from console import updates

        for subject, body in updates.new_events(db):
            await send_all(db, subject, body + (f"\n{public_url}/updates" if public_url else ""))
            sent += 1
    except Exception as e:                                  # noqa: BLE001 - never stop the health checks
        db.log("updates.failed", f"{type(e).__name__}: {e}"[:500])
    try:
        from console import support

        for line in await support.sync_all(db):
            await send_all(db, "\U0001F4E9 Support: " + line[:120], line + (f"\n{public_url}/support" if public_url else ""))
            sent += 1
    except Exception as e:                                  # noqa: BLE001 - never stop the health checks
        db.log("support.failed", f"{type(e).__name__}: {e}"[:300])
    try:
        from console import videos

        await videos.push_all(db)
    except Exception as e:                                  # noqa: BLE001
        db.log("videos.failed", f"{type(e).__name__}: {e}"[:300])
    try:
        billed = await billing_round(db, public_url)
    except Exception as e:                                  # noqa: BLE001 - billing must never stop the health checks
        db.log("billing.failed", f"{type(e).__name__}: {e}"[:500])
        billed = {}
    db.put("last_round", now())
    return {"sent": sent, "opened": opened, "closed": closed, **billed}


async def billing_round(db: DB, public_url: str = "", today=None, only: int | None = None) -> dict:
    """Invoices made by themselves, reminders to the billing contact and to you, the licence and the invoices sent to each
    institute (again, until it arrives)."""
    from datetime import date

    from console import billing

    today = today or date.today()
    made = reminded = pushed = 0
    rows = db.all("SELECT * FROM institutes WHERE id = ?", only) if only else db.all("SELECT * FROM institutes ORDER BY name")
    for inst in rows:
        made += len(billing.due_invoices(db, inst, today))
        inst = db.one("SELECT * FROM institutes WHERE id = ?", inst["id"])
        p = billing.profile(db, inst["id"])
        notify = None
        for inv in billing.invoices_for(db, inst["id"], today):
            if inv["status"] == "PAID" and not inv["extended"]:
                inst = billing.apply_extension(db, inst, inv)
            if inv["status"] not in ("ISSUED", "PART_PAID"):
                continue
            key = billing.reminder_due(inv, today)
            if key is None:
                continue
            subject, text = billing.reminder_text(db, inst, inv, key)
            out = await send_to(db, subject, text, email=(p.get("contact_email") or inst.get("contact_email")) if p["remind_email"] else None,
                                phone=(p.get("contact_phone") or inst.get("contact_phone")) if p["remind_whatsapp"] else None)
            db.log("billing.reminder", f"{inv['number']} {key}: {'; '.join(out) or 'no email/WhatsApp contact or channel'}", inst["id"])
            if key == "overdue_0":
                await send_all(db, f"\U0001F4B8 {inst['name']}: invoice {inv['number']} is overdue",
                               f"{inst['name']} has not paid {inv['number']} ({billing.money(inv['left'], billing.company(db)['currency'])}), "
                               f"due {inv['due_on']}.\n{public_url + '/billing' if public_url else ''}".strip())
            billing.mark_reminded(db, inv, key)
            notify = notify or {"kind": key, "number": inv["number"], "title": subject}
            reminded += 1
        if db.get(f"licence_pending:{inst['id']}"):
            try:
                await service.push_licence(db, inst)
                db.put(f"licence_pending:{inst['id']}", False)
                db.log("licence.set", "new end date sent to the institute", inst["id"])
            except service.InstituteError:
                pass
        if await service.push_billing(db, inst, notify=notify, today=today):
            pushed += 1
    try:
        from console import usage

        await usage.round_once(db)                       # how each institute uses its portal, about once an hour each
    except Exception as e:                               # noqa: BLE001 - never stop the round
        db.log("usage.failed", f"{type(e).__name__}: {e}"[:300])
    try:
        from console import notices

        await notices.retry_paid(db)                      # payment notices whose invoice was paid while the institute was away
    except Exception as e:                               # noqa: BLE001 - never stop the round
        db.log("notice.retry_failed", f"{type(e).__name__}: {e}"[:300])
    return {"invoices_made": made, "reminders": reminded, "billing_sent": pushed}


async def loop(db: DB, seconds: int, public_url: str) -> None:
    await asyncio.sleep(20)
    while True:
        try:
            await round_once(db, public_url)
        except Exception as e:                              # noqa: BLE001 - never let the checks stop
            db.log("round.failed", f"{type(e).__name__}: {e}"[:500])
        await asyncio.sleep(seconds)
