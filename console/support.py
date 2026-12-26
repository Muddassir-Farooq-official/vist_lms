"""Support tickets from the institutes (app/support), in the owner console.

Every round (and when the Support page opens) the console fetches the tickets changed since the last look from each
institute and keeps a copy. A new ticket, or a new message from an institute, alerts you (Alerts: email / WhatsApp).
Your answer goes straight to the institute: its administrators are notified and see it on their Support page.
"""
from __future__ import annotations

import json

from console import schools, service
from console.db import DB, now


def _last_from(messages: list) -> str | None:
    return (messages[-1] or {}).get("from") if messages else None


async def sync(db: DB, inst: dict) -> list[str]:
    """Fetch what changed at one institute. Returns alert lines for what is new from the institute."""
    since = db.get(f"tickets_since:{inst['id']}")
    try:
        r = await service.call(inst, "GET", "/internal/console/tickets" + (f"?since={since}" if since else ""))
    except service.InstituteError:
        return []
    news, newest = [], since
    for t in r.get("items") or []:
        old = db.one("SELECT * FROM tickets WHERE institute_id = ? AND remote_id = ?", inst["id"], str(t["id"]))
        msgs = t.get("messages") or []
        if old is None:
            db.run("""INSERT INTO tickets (institute_id, remote_id, number, subject, status, page, browser, screenshot, messages,
                      remote_updated_at, created_at, synced_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   inst["id"], str(t["id"]), t["number"], t["subject"], t["status"], t.get("page"), t.get("browser"), t.get("screenshot"),
                   json.dumps(msgs), str(t.get("updated_at")), str(t.get("created_at")), now())
            news.append(f"New ticket #{t['number']} from {inst['name']}: {t['subject']}")
        else:
            before = len(json.loads(old["messages"]))
            db.run("UPDATE tickets SET status = ?, subject = ?, messages = ?, screenshot = coalesce(?, screenshot), remote_updated_at = ?, synced_at = ? WHERE id = ?",
                   t["status"], t["subject"], json.dumps(msgs), t.get("screenshot"), str(t.get("updated_at")), now(), old["id"])
            if len(msgs) > before and _last_from(msgs) == "institute":
                news.append(f"{inst['name']} added to ticket #{t['number']} ({t['subject']}): {msgs[-1].get('text', '')[:200]}")
        u = str(t.get("updated_at") or "")
        if u and (newest is None or u > newest):
            newest = u
    if newest:
        db.put(f"tickets_since:{inst['id']}", newest)
    return news


async def sync_all(db: DB) -> list[str]:
    out = []
    for inst in schools.lms_only(db.all("SELECT * FROM institutes ORDER BY name")):      # schools have no support tickets yet
        out += await sync(db, inst)
    return out


def _row(t: dict, full: bool = False) -> dict:
    t = dict(t)
    t["messages"] = json.loads(t["messages"])
    t["waiting_for_you"] = t["status"] == "OPEN"
    t["has_screenshot"] = bool(t.get("screenshot"))
    if not full:
        t.pop("screenshot", None)
    return t


def listing(db: DB, only_open: bool = False) -> list[dict]:
    rows = db.all("""SELECT t.*, i.name AS institute, i.slug FROM tickets t JOIN institutes i ON i.id = t.institute_id
                     ORDER BY (t.status = 'OPEN') DESC, t.remote_updated_at DESC LIMIT 300""")
    out = [_row(r) for r in rows]
    return [t for t in out if t["status"] != "CLOSED"] if only_open else out


def get(db: DB, tid: int) -> dict | None:
    r = db.one("SELECT t.*, i.name AS institute, i.slug FROM tickets t JOIN institutes i ON i.id = t.institute_id WHERE t.id = ?", tid)
    return _row(r, True) if r else None


async def reply(db: DB, tid: int, text: str, close: bool) -> dict:
    t = db.one("SELECT * FROM tickets WHERE id = ?", tid)
    if not t:
        raise service.InstituteError("No such ticket.")
    inst = db.one("SELECT * FROM institutes WHERE id = ?", t["institute_id"])
    out = await service.call(inst, "POST", f"/internal/console/tickets/{t['remote_id']}/reply", {"text": text, "close": close})
    db.run("UPDATE tickets SET status = ?, messages = ?, remote_updated_at = ?, synced_at = ? WHERE id = ?",
           out["status"], json.dumps(out.get("messages") or []), str(out.get("updated_at")), now(), tid)
    db.log("ticket.answered", f"#{t['number']} {t['subject'][:80]}" + (" (closed)" if close else ""), inst["id"])
    return get(db, tid)
