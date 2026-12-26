"""What the console does with institutes: read their status, set their licence, ask their server for a backup or a
restore test, and work out what needs the owner's attention (console/alerts.py tells them)."""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone

import httpx

from app.licence.catalog import ALL, MODULES
from console import schools
from console.db import DB, now

TIMEOUT = 15.0


def client_for(inst: dict) -> httpx.AsyncClient:
    """How the console reaches one institute (replaced in tests)."""
    return httpx.AsyncClient(base_url=inst["url"].rstrip("/"), timeout=TIMEOUT, headers={"X-Console-Token": inst["token"]})


class InstituteError(Exception):
    pass


async def call(inst: dict, method: str, path: str, body: dict | None = None) -> dict:
    try:
        async with client_for(inst) as c:
            r = await c.request(method, path, json=body)
    except httpx.HTTPError as e:
        raise InstituteError(f"Could not reach it: {type(e).__name__}") from e
    if r.status_code == 404:
        # The institute answers 404 both to a wrong key and to an address it does not have. If its status still answers,
        # the key is right: its server is on an older version without this (updates wait for "Roll out to everyone").
        if path != "/internal/console/status":
            try:
                async with client_for(inst) as c:
                    st = await c.get("/internal/console/status")
                if st.status_code == 200:
                    ver = (st.json() or {}).get("version") or "an older version"
                    raise InstituteError(f"This institute's server is on {ver}, which does not have this yet. Update it "
                                         "(Updates \u2192 Roll out to everyone, or sites.sh rollout approve), then try again.")
            except httpx.HTTPError:
                pass
            except ValueError:
                pass
        raise InstituteError("It refused the key (404): check the address and the key from sites.sh console-link.")
    if r.status_code >= 400:
        try:
            msg = r.json().get("detail") or r.json().get("error", {}).get("message")
        except ValueError:
            msg = r.text[:200]
        raise InstituteError(f"It answered {r.status_code}: {msg}")
    return r.json()


def _dt(v) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ------------------------------------------------------------------ plans and licences
def catalog(kind: str) -> tuple[str, ...]:
    """Every module an institute of this kind can have: the LMS's, or a school's (console/schools.py)."""
    return schools.ALL if kind == schools.SCHOOL else ALL


def plan_modules(db: DB, plan_code: str | None, extra: list | None, kind: str = schools.LMS) -> list[str] | None:
    """The modules an institute gets: its plan's plus any extras. No plan = every module (None)."""
    if not plan_code:
        return None
    every = catalog(kind)
    p = db.one("SELECT modules FROM plans WHERE code = ?", plan_code)
    mods = set(json.loads(p["modules"])) if p else set(every)
    mods |= set(extra or [])
    return sorted(m for m in mods if m in every)


def days_or(v, default: int) -> int:
    """warn_days / grace_days: 0 is a real choice (e.g. read-only the day after the end date); only empty means the default."""
    return default if v is None or v == "" else int(v)


def licence_body(db: DB, inst: dict) -> dict:
    plan = db.one("SELECT name FROM plans WHERE code = ?", inst["plan_code"]) if inst.get("plan_code") else None
    return {"customer_name": inst["name"], "plan_code": inst.get("plan_code"), "plan_name": plan["name"] if plan else None,
            "modules": plan_modules(db, inst.get("plan_code"), json.loads(inst.get("extra_modules") or "[]"), schools.kind_of(inst)),
            "expires_on": inst.get("expires_on") or None, "warn_days": days_or(inst.get("warn_days"), 15), "grace_days": days_or(inst.get("grace_days"), 14),
            "read_only": bool(inst.get("read_only")), "read_only_reason": inst.get("read_only_reason") or None,
            "contact": inst.get("licence_contact") or None}


async def push_licence(db: DB, inst: dict) -> dict:
    out = await call(inst, "PUT", "/internal/console/licence", licence_body(db, inst))
    db.run("UPDATE institutes SET licence_pushed_at = ? WHERE id = ?", now(), inst["id"])
    return out


async def push_billing(db: DB, inst: dict, *, notify: dict | None = None, force: bool = False, today=None) -> bool:
    """Send the institute its invoices when they changed (or with something to tell its administrators). False if not sent.
    A school keeps its billing here in the console only (school_vist does not show invoices yet)."""
    if schools.is_school(inst):
        return False
    from console import billing

    body = billing.body_for_institute(db, inst, today)
    h = billing.body_hash(body)
    key = f"billing_hash:{inst['id']}"
    if not force and not notify and db.get(key) == h:
        return False
    if not body["invoices"] and db.get(key) is None and not force:
        return False                                       # nothing has ever been billed: nothing to send
    body["notify"] = notify
    try:
        await call(inst, "PUT", "/internal/console/billing", body)
    except InstituteError:
        db.put(key, None if db.get(key) is None else "resend")
        return False
    db.put(key, h)
    return True


def import_licence(db: DB, inst_id: int, lic: dict) -> None:
    """An institute that already has a licence (e.g. the console's file was lost and it was added again): take it over."""
    if not lic or not lic.get("set"):
        return
    plan = lic.get("plan_code")
    inst = db.one("SELECT kind FROM institutes WHERE id = ?", inst_id) or {}
    kind = schools.kind_of(inst)
    if plan and not db.one("SELECT code FROM plans WHERE code = ?", plan):
        db.run("INSERT INTO plans (code, name, modules, price_note, position, kind) VALUES (?, ?, ?, ?, 99, ?)",
               plan, lic.get("plan_name") or plan, json.dumps(lic.get("modules") or list(catalog(kind))), "Taken over from an institute", kind)
    base = set(plan_modules(db, plan, [], kind) or [])
    extra = sorted(set(lic.get("modules") or []) - base) if lic.get("modules") is not None else []
    db.run("""UPDATE institutes SET plan_code = ?, extra_modules = ?, expires_on = ?, warn_days = ?, grace_days = ?, read_only = ?,
              read_only_reason = ?, licence_contact = ?, updated_at = ? WHERE id = ?""",
           plan, json.dumps(extra), lic.get("expires_on"), days_or(lic.get("warn_days"), 15), days_or(lic.get("grace_days"), 14),
           1 if lic.get("read_only") else 0, lic.get("read_only_reason"), lic.get("contact"), now(), inst_id)


# ------------------------------------------------------------------ status
async def refresh(db: DB, inst: dict, *, record: bool = False) -> dict:
    """Read the institute's status now. record=True (the 5-minute round only) also counts the check in its day's figures,
    which give the uptime % and the trends; a check you start by hand is not counted."""
    t0 = time.monotonic()
    try:
        data = await call(inst, "GET", "/internal/console/status")
        ms = int((time.monotonic() - t0) * 1000)
        db.run("""INSERT INTO snapshots (institute_id, taken_at, ok, latency_ms, error, data, last_ok_at) VALUES (?, ?, 1, ?, NULL, ?, ?)
                  ON CONFLICT(institute_id) DO UPDATE SET taken_at = excluded.taken_at, ok = 1, latency_ms = excluded.latency_ms,
                  error = NULL, data = excluded.data, last_ok_at = excluded.last_ok_at""", inst["id"], now(), ms, json.dumps(data, default=str), now())
        kind = schools.SCHOOL if (data or {}).get("kind") == schools.SCHOOL else schools.LMS
        if kind != schools.kind_of(inst):                     # a school says so in its status (school_vist 4.3 and newer)
            db.run("UPDATE institutes SET kind = ? WHERE id = ?", kind, inst["id"])
            inst["kind"] = kind
    except InstituteError as e:
        db.run("""INSERT INTO snapshots (institute_id, taken_at, ok, latency_ms, error) VALUES (?, ?, 0, NULL, ?)
                  ON CONFLICT(institute_id) DO UPDATE SET taken_at = excluded.taken_at, ok = 0, error = excluded.error""", inst["id"], now(), str(e))
    snap = snapshot(db, inst["id"])
    if record:
        from console import trends

        trends.record(db, inst, snap)
    return snap


def snapshot(db: DB, inst_id: int) -> dict | None:
    s = db.one("SELECT * FROM snapshots WHERE institute_id = ?", inst_id)
    if s and s.get("data"):
        s["data"] = json.loads(s["data"])
    return s


# ------------------------------------------------------------------ what needs attention
def problems_for(inst: dict, snap: dict | None, today: date | None = None) -> list[tuple[str, str]]:
    """(kind, message) for one institute, from its latest status. Kinds: DOWN, BACKUP, VERIFY, HELPER, SERVER, LICENCE."""
    out: list[tuple[str, str]] = []
    nowdt = datetime.now(timezone.utc)
    today = today or nowdt.date()
    if snap is None:
        return out
    if not snap["ok"]:
        out.append(("DOWN", f"not answering: {snap.get('error') or 'no reply'}"))
    d = snap.get("data") or {}
    if d:
        b = d.get("backups") or {}
        last_ok = _dt((b.get("last_ok") or {}).get("finished_at"))
        last = b.get("last") or {}
        if last and last.get("ok") is False:
            out.append(("BACKUP", f"the last backup failed ({(last.get('detail') or '')[:120]})"))
        elif last_ok is None:
            out.append(("BACKUP", "has never been backed up"))
        elif nowdt - last_ok > timedelta(hours=36):
            out.append(("BACKUP", f"no successful backup for {int((nowdt - last_ok).total_seconds() // 3600)} hours"))
        v = b.get("verify") or {}
        vt = _dt(v.get("finished_at"))
        if v and v.get("ok") is False:
            out.append(("VERIFY", "the last restore test failed"))
        elif vt is None or nowdt - vt > timedelta(days=35):
            out.append(("VERIFY", "no restore test in the last 35 days"))
        h = _dt(d.get("helper_last_seen"))
        if h is None or nowdt - h > timedelta(minutes=15):
            helper = "school_site.sh jobs" if schools.is_school(inst) else "sites.sh jobs"
            out.append(("HELPER", f"the server's helper ({helper}) has not checked in for 15 minutes: backups and requests wait"))
        for p in ((d.get("server") or {}).get("problems") or [])[:5]:
            out.append(("SERVER", str(p)[:200]))
    lic_exp = _dt(inst.get("expires_on") + "T00:00:00+00:00") if inst.get("expires_on") else None
    if lic_exp is not None:
        days = (lic_exp.date() - today).days
        grace = days_or(inst.get("grace_days"), 14)
        if days < -grace:
            out.append(("LICENCE", f"licence ended {-days} days ago: the portal is read-only"))
        elif days < 0:
            out.append(("LICENCE", f"licence ended {-days} days ago: read-only in {grace + days + 1} days unless renewed"))
        elif days <= 7:
            out.append(("LICENCE", f"licence ends in {days} days ({lic_exp.date():%d %b %Y})"))
    if inst.get("read_only"):
        out.append(("LICENCE", "switched to read-only by you" + (f": {inst['read_only_reason']}" if inst.get("read_only_reason") else "")))
    return out


def summary(db: DB, inst: dict) -> dict:
    snap = snapshot(db, inst["id"])
    d = (snap or {}).get("data") or {}
    b = d.get("backups") or {}
    srv = (((d.get("server") or {}).get("data") or {}).get("server") or {})
    site = next((x for x in (((d.get("server") or {}).get("data") or {}).get("sites") or []) if x.get("name") == inst["slug"]), None) or {}
    mem = srv.get("memory") or {}
    lic = d.get("licence") or {}
    kind = schools.kind_of(inst)
    every = catalog(kind)
    mods = plan_modules(db, inst.get("plan_code"), json.loads(inst.get("extra_modules") or "[]"), kind)
    plan = db.one("SELECT name FROM plans WHERE code = ?", inst["plan_code"]) if inst.get("plan_code") else None
    return {"id": inst["id"], "name": inst["name"], "slug": inst["slug"], "kind": kind, "public_url": inst.get("public_url") or d.get("public_url"),
            "up": bool(snap and snap["ok"]), "checked_at": (snap or {}).get("taken_at"), "latency_ms": (snap or {}).get("latency_ms"),
            "error": (snap or {}).get("error"), "version": d.get("version"), "counts": d.get("counts") or {},
            "last_backup": (b.get("last_ok") or {}).get("finished_at"), "last_backup_failed": (b.get("last") or {}).get("ok") is False,
            "last_verify": (b.get("verify") or {}).get("finished_at"), "verify_ok": (b.get("verify") or {}).get("ok"),
            "disk_used_pct": srv.get("disk_used_pct"), "disk_free": srv.get("disk_free"),
            "memory_used_pct": _mem_pct(mem), "storage_bytes": site.get("storage_bytes"), "cert_expires": site.get("cert_expires"),
            "plan": plan["name"] if plan else ("Every module" if not inst.get("plan_code") else inst["plan_code"]),
            "modules_on": len(mods) if mods is not None else len(every), "modules_total": len(every),
            "expires_on": inst.get("expires_on"), "read_only": bool(inst.get("read_only")),
            "licence_state": lic.get("state"), "licence_synced": _synced(db, inst, lic),
            "setup": d.get("setup"),
            "problems": [{"kind": k, "message": m} for k, m in problems_for(inst, snap)]}


def _mem_pct(mem: dict) -> float | None:
    return mem.get("used_pct") if isinstance(mem, dict) else None


def _synced(db: DB, inst: dict, lic: dict) -> bool | None:
    """Does the institute have the licence the console last set? None = not known yet."""
    if not lic:
        return None
    want = licence_body(db, inst)
    have = {k: lic.get(k) for k in ("plan_code", "modules", "expires_on", "read_only")}
    wanted = {k: want.get(k) for k in ("plan_code", "modules", "expires_on", "read_only")}
    if not inst.get("licence_pushed_at") and not lic.get("set"):
        return True
    return json.dumps(have, sort_keys=True, default=str) == json.dumps(wanted, sort_keys=True, default=str)


def module_list(kind: str = schools.LMS) -> list[dict]:
    mods = schools.MODULES if kind == schools.SCHOOL else MODULES
    return [{"key": k, "label": m["label"], "about": m["about"]} for k, m in mods.items()]
