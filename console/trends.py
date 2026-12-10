"""Each institute's day-by-day figures, from the 5-minute round: uptime, speed, students, staff, sign-ins, files, disk.

One row per institute per day (daily_stats). Kept for 3 years (about 1,100 small rows per institute).
"""
from __future__ import annotations

from datetime import date, timedelta

from console.db import DB

KEEP_DAYS = 1100


def record(db: DB, inst: dict, snap: dict | None) -> None:
    if not snap:
        return
    day = date.today().isoformat()
    ok = 1 if snap.get("ok") else 0
    d = snap.get("data") or {}
    c = d.get("counts") or {}
    srv = (((d.get("server") or {}).get("data") or {}).get("server") or {})
    site = next((x for x in (((d.get("server") or {}).get("data") or {}).get("sites") or []) if x.get("name") == inst["slug"]), None) or {}
    db.run("""INSERT INTO daily_stats (institute_id, day, checks, up_checks, latency_sum) VALUES (?, ?, 0, 0, 0)
              ON CONFLICT(institute_id, day) DO NOTHING""", inst["id"], day)
    db.run("UPDATE daily_stats SET checks = checks + 1, up_checks = up_checks + ?, latency_sum = latency_sum + ? WHERE institute_id = ? AND day = ?",
           ok, int(snap.get("latency_ms") or 0) if ok else 0, inst["id"], day)
    if ok and d:                                     # the figures from the latest good check of the day
        db.run("""UPDATE daily_stats SET students = ?, staff = ?, users = ?, signed_in_7d = ?, storage_bytes = coalesce(?, storage_bytes),
                  disk_used_pct = coalesce(?, disk_used_pct), version = coalesce(?, version) WHERE institute_id = ? AND day = ?""",
               c.get("students"), c.get("staff"), c.get("users"), c.get("signed_in_last_7_days"), site.get("storage_bytes"),
               srv.get("disk_used_pct"), d.get("version"), inst["id"], day)
    if db.get("trends_pruned") != day:
        db.run("DELETE FROM daily_stats WHERE day < ?", (date.today() - timedelta(days=KEEP_DAYS)).isoformat())
        db.put("trends_pruned", day)


def _pct(up: int, checks: int) -> float | None:
    return round(100 * up / checks, 2) if checks else None


def uptime(db: DB, inst_id: int, start: date, end: date) -> dict:
    """Uptime between two days (both included): % of the 5-minute checks that found it answering."""
    r = db.one("SELECT coalesce(sum(checks), 0) AS c, coalesce(sum(up_checks), 0) AS u, count(*) AS days FROM daily_stats "
               "WHERE institute_id = ? AND day BETWEEN ? AND ?", inst_id, start.isoformat(), end.isoformat())
    down_min = (r["c"] - r["u"]) * 5
    return {"pct": _pct(r["u"], r["c"]), "checks": r["c"], "days": r["days"], "down_minutes": down_min}


def month_bounds(d: date) -> tuple[date, date]:
    first = d.replace(day=1)
    nxt = (first + timedelta(days=32)).replace(day=1)
    return first, nxt - timedelta(days=1)


def for_institute(db: DB, inst_id: int, today: date | None = None) -> dict:
    """The institute page: this month, last month, the last 30 days day by day, and 12 months of uptime."""
    today = today or date.today()
    this0, _ = month_bounds(today)
    last0, last1 = month_bounds(this0 - timedelta(days=1))
    rows = db.all("SELECT * FROM daily_stats WHERE institute_id = ? AND day >= ? ORDER BY day", inst_id, (today - timedelta(days=29)).isoformat())
    days = [{"day": r["day"], "uptime": _pct(r["up_checks"], r["checks"]),
             "latency_ms": round(r["latency_sum"] / r["up_checks"]) if r["up_checks"] else None,
             "students": r["students"], "staff": r["staff"], "signed_in_7d": r["signed_in_7d"], "storage_bytes": r["storage_bytes"]}
            for r in rows]
    months = []
    m = this0
    for _ in range(12):
        a, b = month_bounds(m)
        u = uptime(db, inst_id, a, min(b, today))
        if u["checks"]:
            months.append({"month": a.strftime("%b %Y"), **u})
        m = (a - timedelta(days=1)).replace(day=1)
    return {"this_month": uptime(db, inst_id, this0, today), "last_month": {"month": last0.strftime("%b %Y"), **uptime(db, inst_id, last0, last1)},
            "days": days, "months": months}


def growth(db: DB, months: int = 12, today: date | None = None) -> list[dict]:
    """Students, staff and institutes at the end of each of the last N months (the last figures of each month)."""
    today = today or date.today()
    out = []
    m = today.replace(day=1)
    starts = []
    for _ in range(months):
        starts.append(m)
        m = (m - timedelta(days=1)).replace(day=1)
    for a in reversed(starts):
        _, b = month_bounds(a)
        rows = db.all("""SELECT s.institute_id, s.students, s.staff FROM daily_stats s
                         JOIN (SELECT institute_id, max(day) AS d FROM daily_stats WHERE day BETWEEN ? AND ? AND students IS NOT NULL
                               GROUP BY institute_id) l ON l.institute_id = s.institute_id AND l.d = s.day""",
                      a.isoformat(), min(b, today).isoformat())
        out.append({"month": a.strftime("%b %Y"), "institutes": len(rows) if rows else None,
                    "students": sum(r["students"] or 0 for r in rows) if rows else None,
                    "staff": sum(r["staff"] or 0 for r in rows) if rows else None})
    return out


def disk(db: DB, today: date | None = None) -> dict:
    """The server's disk over the last 60 days and, from the last 30, about when it would be full at that pace."""
    today = today or date.today()
    rows = db.all("SELECT day, max(disk_used_pct) AS pct FROM daily_stats WHERE day >= ? AND disk_used_pct IS NOT NULL GROUP BY day ORDER BY day",
                  (today - timedelta(days=59)).isoformat())
    series = [{"day": r["day"], "pct": round(r["pct"], 1)} for r in rows]
    recent = [r for r in series if r["day"] >= (today - timedelta(days=29)).isoformat()]
    full_in = None
    per_month = None
    if len(recent) >= 7:
        xs = [(date.fromisoformat(r["day"]) - today).days for r in recent]
        ys = [r["pct"] for r in recent]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        var = sum((x - mx) ** 2 for x in xs)
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / var if var else 0.0
        per_month = round(slope * 30, 1)
        if slope > 0.005:
            full_in = max(0, int((100 - ys[-1]) / slope))
    return {"series": series, "growth_per_month_pct": per_month, "full_in_days": full_in, "now_pct": series[-1]["pct"] if series else None}
