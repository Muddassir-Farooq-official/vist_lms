"""Safe updates, as the owner console sees them (scripts/server/rollout.sh keeps the state; docs/owner-console.md).

The server's folder /opt/lms-rollout is mounted here (CONSOLE_ROLLOUT_DIR, /rollout). The console only READS it, except
for requests/: one small file per thing you ask (roll out to everyone, update / roll back / hold / release one institute).
The server checks every request again and carries it out as root within a minute (sites.sh jobs); the result appears in
done/. Nothing here can run a command on the server by itself.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

from console.db import DB

NAME_RE = re.compile(r"^[a-z][a-z0-9]{1,19}$")
IMAGE_RE = re.compile(r"^vist-lms:[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
VERSION_RE = re.compile(r"^vist-lms:v(\d+(?:\.\d+)*)-")
ACTIONS = ("approve", "update", "rollback", "hold", "release", "restart", "off", "on", "logs", "link")
STAGE_TEXT = {"WAITING": "Waiting for your approval", "ROLLING": "Rolling out now", "DONE": "Rolled out to everyone",
              "PARTLY": "Rolled out, with problems", "FAILED_EARLY": "Failed on the early institutes: not rolled out"}


class UpdateError(Exception):
    pass


def folder() -> Path:
    return Path(os.environ.get("CONSOLE_ROLLOUT_DIR", "/rollout"))


def read_kv(path: Path) -> dict:
    out: dict = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def version_of(image: str | None) -> str | None:
    m = VERSION_RE.match(image or "")
    return m.group(1) if m else None


def _vkey(v: str | None) -> tuple:
    try:
        return tuple(int(x) for x in (v or "0").split("."))
    except ValueError:
        return (0,)


def release_notes(newer_than: str | None, up_to: str | None) -> list[dict]:
    """What changed between two versions (app/releases.json of the newest code, which the console runs)."""
    try:
        rel = json.loads((Path(__file__).resolve().parents[1] / "app" / "releases.json").read_text())
    except (OSError, ValueError):
        return []
    lo, hi = _vkey(newer_than), _vkey(up_to) if up_to else (10 ** 6,)
    return [{"version": r.get("version"), "date": r.get("date"), "title": r.get("title"), "summary": r.get("summary"),
             "changes": r.get("changes") or []} for r in rel if lo < _vkey(r.get("version")) <= hi][:15]


def log_lines(limit: int = 60) -> list[dict]:
    try:
        lines = (folder() / "log").read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        p = (line.split("\t") + [""] * 5)[:5]
        out.append({"at": p[0], "name": p[1], "status": p[2], "image": p[3], "version": version_of(p[3]), "detail": p[4]})
    return out


def state(db: DB) -> dict:
    d = folder()
    if not d.is_dir() or not (d / "requests").is_dir():
        return {"ready": False, "folder": str(d)}
    pending = read_kv(d / "pending.env")
    if pending:
        pending["version"] = pending.get("VERSION") or version_of(pending.get("IMAGE"))
        pending["stage_text"] = STAGE_TEXT.get(pending.get("STAGE", ""), pending.get("STAGE"))
    holds = {p.stem: read_kv(p) for p in (d / "holds").glob("*.env")} if (d / "holds").is_dir() else {}
    server = {p.stem: read_kv(p) for p in (d / "sites").glob("*.env")} if (d / "sites").is_dir() else {}
    linked = {i["slug"]: i for i in db.all("SELECT id, name, slug FROM institutes")}
    names = sorted(set(server) | set(holds) | set(linked), key=lambda n: (n != "vertex", n))
    rows = []
    for n in names:
        s = server.get(n, {})
        inst = linked.get(n)
        snap = None
        if inst:
            r = db.one("SELECT data FROM snapshots WHERE institute_id = ?", inst["id"])
            snap = json.loads(r["data"]) if r and r.get("data") else None
        image = s.get("IMAGE") or None
        rows.append({"name": n, "institute_id": inst["id"] if inst else None, "title": inst["name"] if inst else n,
                     "image": image, "version": (snap or {}).get("version") or version_of(image),
                     "commit": (snap or {}).get("commit"), "prev_image": s.get("PREV_IMAGE") or None,
                     "prev_version": version_of(s.get("PREV_IMAGE")), "status": s.get("STATUS"), "at": s.get("AT"),
                     "detail": s.get("DETAIL"), "tried": s.get("TRIED") or None,
                     "hold": ({"reason": holds[n].get("REASON"), "at": holds[n].get("AT")} if n in holds else None),
                     "on_pending": bool(pending.get("IMAGE")) and image == pending.get("IMAGE")})
    behind = [r["version"] for r in rows if r["version"] and not r["on_pending"]]
    oldest = min(behind, key=_vkey) if behind else None
    return {"ready": True, "pending": pending or None, "institutes": rows,
            "notes": release_notes(oldest, pending.get("version")) if pending else [],
            "notes_from": oldest, "log": log_lines(), "requests": requests_list()}


def requests_list() -> list[dict]:
    d = folder()
    out = []
    for p in sorted((d / "requests").glob("*.req"), reverse=True)[:20]:
        r = read_kv(p)
        out.append({"id": p.stem, "result": "QUEUED", "action": r.get("ACTION"), "name": r.get("NAME"), "at": None, "detail": "Waiting for the server (within a minute)"})
    done = sorted((d / "done").glob("*.env"), key=lambda p: p.stat().st_mtime, reverse=True)[:20] if (d / "done").is_dir() else []
    for p in done:
        r = read_kv(p)
        out.append({"id": p.stem, "result": r.get("RESULT"), "action": r.get("ACTION"), "name": r.get("NAME"), "at": r.get("AT"),
                    "detail": r.get("DETAIL")})
    return out


def ask(db: DB, action: str, *, name: str | None = None, image: str | None = None, reason: str | None = None) -> str:
    """Leave a request for the server. Returns its id."""
    if action not in ACTIONS:
        raise UpdateError("Unknown action.")
    if action != "approve" and not (name and NAME_RE.match(name)):
        raise UpdateError("Which institute?")
    if image and not IMAGE_RE.match(image):
        raise UpdateError("Bad version.")
    d = folder() / "requests"
    if not d.is_dir():
        raise UpdateError("Safe updates are not set up on this server yet (run: sudo bash scripts/server/sites.sh console-restart).")
    for p in d.glob("*.req"):
        r = read_kv(p)
        if r.get("ACTION") == action and r.get("NAME", "") == (name or ""):
            raise UpdateError("The same request is already waiting for the server.")
    reason = re.sub(r"[\r\n\t=]", " ", (reason or "").strip())[:200]
    rid = f"{int(time.time() * 1000)}-{secrets.token_hex(3)}"
    body = f"ACTION={action}\nNAME={name or ''}\nIMAGE={image or ''}\nREASON={reason}\nID={rid}\n"
    tmp = d / f".{rid}.tmp"
    tmp.write_text(body, encoding="utf-8")
    tmp.rename(d / f"{rid}.req")
    db.log(f"update.{action}", f"{name or 'everyone'}{' to ' + image if image else ''}{': ' + reason if reason else ''}")
    return rid


# ------------------------------------------------------------------ alerts (console/alerts.py, every round)
ALERT_ON = {"WAITING": "\U0001F7E1 Update {version} is waiting for your approval",
            "FAILED_EARLY": "\U0001F534 Update {version} failed on the demo: not rolled out",
            "DONE": "✅ Update {version} rolled out to everyone",
            "PARTLY": "\U0001F7E0 Update {version} rolled out with problems",
            "ROLLED_BACK": "\U0001F7E0 {name}: put back on its previous version",
            "FAILED": "\U0001F534 {name}: update failed"}


def new_events(db: DB) -> list[tuple[str, str]]:
    """(subject, body) for every log line since the last round worth telling the owner about."""
    p = folder() / "log"
    try:
        size = p.stat().st_size
    except OSError:
        return []
    pos = int(db.get("rollout_log_pos", -1))
    if pos < 0 or pos > size:                    # first look (or the log was cut): start from now, do not replay history
        db.put("rollout_log_pos", size)
        return []
    with p.open("rb") as f:
        f.seek(pos)
        chunk = f.read(200_000)
    db.put("rollout_log_pos", pos + len(chunk))
    out = []
    for line in chunk.decode("utf-8", errors="replace").splitlines():
        at, name, status, image, detail = (line.split("\t") + [""] * 5)[:5]
        tpl = ALERT_ON.get(status)
        if not tpl or (status == "ROLLED_BACK" and "by hand" in detail):
            continue
        out.append((tpl.format(version=version_of(image) or image, name=name), f"{detail}".strip() or status))
    return out
