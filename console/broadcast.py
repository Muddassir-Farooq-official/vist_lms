"""One message to many institutes at once (Notices page): every institute, those on chosen plans, or chosen ones. Each
gets the usual owner message (a top bar for administrators or everyone, for N days, and a notification to the
administrators). Kept here so it can be taken down everywhere in one go.
"""
from __future__ import annotations

import json

from console import control, schools, service
from console.db import DB, now


class BroadcastError(Exception):
    pass


def targets(db: DB, who: str, plans: list[str], ids: list[int]) -> list[dict]:
    insts = schools.lms_only(db.all("SELECT * FROM institutes ORDER BY name"))          # schools cannot show messages yet
    if who == "ALL":
        return insts
    if who == "PLANS":
        want = set(plans)
        return [i for i in insts if (i.get("plan_code") or "") in want]
    want_ids = set(ids)
    return [i for i in insts if i["id"] in want_ids]


async def send(db: DB, body: dict) -> dict:
    insts = targets(db, body["who"], body.get("plans") or [], body.get("institute_ids") or [])
    if not insts:
        raise BroadcastError("No institute matches. Choose who gets it.")
    msg = {"message": body["message"].strip(), "audience": body["audience"], "days": body["days"], "tone": body["tone"],
           "notify_admins": body.get("notify_admins", True)}
    results = []
    for inst in insts:
        try:
            out = await control.send_message(db, inst, msg)
            results.append({"institute_id": inst["id"], "name": inst["name"], "remote_id": str(out["id"]), "told": out.get("told", 0), "ok": True})
        except service.InstituteError as e:
            results.append({"institute_id": inst["id"], "name": inst["name"], "ok": False, "error": str(e)[:200]})
    bid = db.run("INSERT INTO broadcasts (message, audience, tone, days, who, results, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 msg["message"], msg["audience"], msg["tone"], msg["days"], body["who"], json.dumps(results), now())
    db.log("broadcast.sent", f"to {sum(r['ok'] for r in results)} of {len(results)} institutes: {msg['message'][:100]}")
    return get(db, bid)


def get(db: DB, bid: int) -> dict | None:
    r = db.one("SELECT * FROM broadcasts WHERE id = ?", bid)
    if r:
        r["results"] = json.loads(r["results"] or "[]")
    return r


def listing(db: DB) -> list[dict]:
    out = []
    for r in db.all("SELECT * FROM broadcasts ORDER BY id DESC LIMIT 30"):
        r["results"] = json.loads(r["results"] or "[]")
        out.append(r)
    return out


async def take_down(db: DB, bid: int) -> dict:
    b = get(db, bid)
    if not b:
        raise BroadcastError("No such message.")
    for r in b["results"]:
        if not r.get("ok") or r.get("removed"):
            continue
        inst = db.one("SELECT * FROM institutes WHERE id = ?", r["institute_id"])
        if not inst:
            r["removed"] = True
            continue
        try:
            await control.remove_message(db, inst, r["remote_id"])
            r["removed"] = True
        except service.InstituteError as e:
            if "No such message" in str(e):
                r["removed"] = True
            else:
                r["remove_error"] = str(e)[:200]
    db.run("UPDATE broadcasts SET results = ?, removed_at = CASE WHEN ? THEN ? ELSE removed_at END WHERE id = ?", json.dumps(b["results"]),
           1 if all(r.get("removed") or not r.get("ok") for r in b["results"]) else 0, now(), bid)
    return get(db, bid)
