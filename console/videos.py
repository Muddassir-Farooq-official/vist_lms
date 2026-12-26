"""Training videos (unlisted YouTube links) you make available to every institute. Each institute's administrators choose
which roles see each one (app/videos); they always see all. The list is sent to every institute when it changes, and
again every round until it arrives."""
from __future__ import annotations

import hashlib
import json
import re

from console import schools, service
from console.db import DB, now

YT_RE = re.compile(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:.*&)?v=|embed/|shorts/|live/|v/))([A-Za-z0-9_-]{11})")


class VideoError(Exception):
    pass


def youtube_id(url: str) -> str:
    url = (url or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url):
        return url
    m = YT_RE.search(url)
    if not m:
        raise VideoError("Paste a YouTube link (youtube.com/watch?v=… or youtu.be/…).")
    return m.group(1)


def listing(db: DB) -> list[dict]:
    return db.all("SELECT * FROM videos ORDER BY position, id")


def save(db: DB, body: dict, vid: int | None = None) -> dict:
    title = (body.get("title") or "").strip()[:160]
    if not title:
        raise VideoError("Give it a title.")
    yid = youtube_id(body.get("url") or body.get("youtube_id") or "")
    desc = (body.get("description") or "").strip()[:2000] or None
    t = now()
    if vid:
        if not db.one("SELECT id FROM videos WHERE id = ?", vid):
            raise VideoError("No such video.")
        db.run("UPDATE videos SET title = ?, description = ?, youtube_id = ?, updated_at = ? WHERE id = ?", title, desc, yid, t, vid)
    else:
        pos = (db.one("SELECT max(position) AS p FROM videos") or {}).get("p") or 0
        vid = db.run("INSERT INTO videos (title, description, youtube_id, position, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                     title, desc, yid, pos + 1, t, t)
    db.log("video.saved", title)
    return db.one("SELECT * FROM videos WHERE id = ?", vid)


def delete(db: DB, vid: int) -> None:
    v = db.one("SELECT * FROM videos WHERE id = ?", vid)
    if v:
        db.run("DELETE FROM videos WHERE id = ?", vid)
        db.log("video.deleted", v["title"])


def move(db: DB, vid: int, step: int) -> None:
    rows = listing(db)
    ids = [r["id"] for r in rows]
    if vid not in ids:
        return
    i = ids.index(vid)
    j = max(0, min(len(ids) - 1, i + step))
    ids.insert(j, ids.pop(i))
    for pos, x in enumerate(ids, 1):
        db.run("UPDATE videos SET position = ? WHERE id = ?", pos, x)


def body(db: DB) -> dict:
    return {"videos": [{"id": v["id"], "title": v["title"], "description": v["description"], "youtube_id": v["youtube_id"],
                        "position": v["position"]} for v in listing(db)]}


async def push_all(db: DB, force: bool = False) -> int:
    b = body(db)
    h = hashlib.sha256(json.dumps(b, sort_keys=True).encode()).hexdigest()
    sent = 0
    for inst in schools.lms_only(db.all("SELECT * FROM institutes")):                   # schools have no training videos yet
        key = f"videos_hash:{inst['id']}"
        if not force and db.get(key) == h:
            continue
        if not b["videos"] and db.get(key) is None:
            continue
        try:
            await service.call(inst, "PUT", "/internal/console/videos", b)
            db.put(key, h)
            sent += 1
        except service.InstituteError:
            pass                                                  # again next round
    return sent
