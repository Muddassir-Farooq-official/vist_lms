"""How each institute uses its portal (the Usage page): which modules are used, which it pays for but does not use, which
locked modules people keep trying to open, and institutes going quiet.

Read from each institute's /internal/console/usage about once an hour (the 5-minute round) and kept in the console's file.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from app.licence.catalog import ALL, MODULES
from console import schools, service
from console.db import DB, now

EVERY_SECONDS = 3600
LABELS = {"core": "Core (students, teaching, attendance, results)", **{k: m["label"] for k, m in MODULES.items()}}


async def fetch(db: DB, inst: dict, *, force: bool = False) -> dict | None:
    key = f"usage:{inst['id']}"
    old = db.get(key)
    if old and not force:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(old["fetched_at"])).total_seconds()
        except (KeyError, ValueError):
            age = EVERY_SECONDS
        if age < EVERY_SECONDS:
            return old
    try:
        data = await service.call(inst, "GET", "/internal/console/usage")
    except service.InstituteError as e:
        if old:
            return old
        return {"error": str(e), "fetched_at": now()}
    data = json.loads(json.dumps(data, default=str))
    data["fetched_at"] = now()
    db.put(key, data)
    return data


def _level(m: dict) -> str:
    w, r = m.get("writes", 0), m.get("reads", 0)
    if w >= 50 or r >= 500:
        return "high"
    if w >= 5 or r >= 50:
        return "some"
    if w or r:
        return "little"
    return "none"


def analyse(db: DB, inst: dict, u: dict | None, today: date | None = None) -> dict:
    today = today or date.today()
    on = service.plan_modules(db, inst.get("plan_code"), json.loads(inst.get("extra_modules") or "[]"))
    on = list(ALL) if on is None else on
    out = {"id": inst["id"], "name": inst["name"], "fetched_at": (u or {}).get("fetched_at"), "error": (u or {}).get("error"),
           "modules": [], "hints": [], "signins": [], "active_by_role": {}, "admin_last_sign_in": None, "tracked_from": None}
    if not u or u.get("error") and "modules" not in u:
        return out
    mods = u.get("modules") or {}
    tracked = u.get("tracked_from")
    young = not tracked or (today - date.fromisoformat(tracked[:10])).days < 14
    for k in ("core",) + tuple(ALL):
        m = mods.get(k) or {}
        out["modules"].append({"key": k, "label": LABELS[k], "on": k == "core" or k in on, "reads": m.get("reads", 0), "writes": m.get("writes", 0),
                               "blocked": m.get("blocked", 0), "reads_before": m.get("reads_before", 0), "writes_before": m.get("writes_before", 0),
                               "last_used": m.get("last_used"), "level": _level(m)})
    hints = []
    unused = [x["label"] for x in out["modules"] if x["on"] and x["key"] != "core" and x["level"] == "none"]
    if unused and not young:
        hints.append({"kind": "UNUSED", "text": f"Paying for but not using (30 days): {', '.join(unused)}. Offer training, or a smaller plan before they ask."})
    wanted = sorted([x for x in out["modules"] if not x["on"] and x["blocked"] >= 3], key=lambda x: -x["blocked"])
    if wanted:
        hints.append({"kind": "UPSELL", "text": "Tried to open locked modules: " + ", ".join(f"{x['label']} ({x['blocked']} times)" for x in wanted)
                      + ". A chance to offer them."})
    sig = u.get("signins") or []
    half = len(sig) // 2
    prev, last = sum(x["n"] for x in sig[:half]), sum(x["n"] for x in sig[half:])
    if half and prev >= 20 and last < prev * 0.5:
        hints.append({"kind": "QUIET", "text": f"Going quiet: {last} sign-ins in the last {half} days against {prev} the {half} before."})
    core = next(x for x in out["modules"] if x["key"] == "core")
    if not young and core["writes_before"] >= 50 and core["writes"] < core["writes_before"] * 0.4:
        hints.append({"kind": "QUIET", "text": f"Much less work recorded: {core['writes']} changes in 30 days against {core['writes_before']} before."})
    adm = u.get("admin_last_sign_in")
    if adm:
        try:
            days = (datetime.now(timezone.utc) - datetime.fromisoformat(str(adm).replace("Z", "+00:00"))).days
            if days >= 14:
                hints.append({"kind": "QUIET", "text": f"No administrator has signed in for {days} days."})
        except ValueError:
            pass
    elif sig:
        hints.append({"kind": "QUIET", "text": "No administrator has ever signed in."})
    busiest = sorted([x for x in out["modules"] if x["key"] != "core" and x["writes"] + x["reads"] > 0], key=lambda x: -(x["writes"] * 10 + x["reads"]))[:3]
    if busiest:
        hints.append({"kind": "GOOD", "text": "Used most: " + ", ".join(x["label"] for x in busiest) + "."})
    out.update({"hints": hints, "signins": sig, "active_by_role": u.get("active_by_role") or {}, "admin_last_sign_in": adm,
                "tracked_from": tracked, "young": young,
                "signins_30": last, "signins_before": prev})
    return out


def overview(db: DB) -> dict:
    rows = [analyse(db, i, db.get(f"usage:{i['id']}")) for i in schools.lms_only(db.all("SELECT * FROM institutes ORDER BY name"))]
    count = lambda kind: sum(1 for r in rows if any(h["kind"] == kind for h in r["hints"]))  # noqa: E731
    return {"institutes": rows, "labels": LABELS, "totals": {"quiet": count("QUIET"), "upsell": count("UPSELL"), "unused": count("UNUSED")}}


async def round_once(db: DB) -> None:
    for inst in schools.lms_only(db.all("SELECT * FROM institutes ORDER BY name")):     # schools report no module usage yet
        await fetch(db, inst)
