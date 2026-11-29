"""Add from this server: link an institute that runs on the console's own server with one click.

The server lists its portals every minute (rollout/portals.txt, no secrets). "Link" leaves a request; the server makes the
institute's key (sites.sh console-link-auto) and hands it over in rollout/links/<name>.env, a file only the console's
user can read. The console then checks the key, adds (or re-links) the institute and deletes the file. The key is never
shown to anyone.
"""
from __future__ import annotations

from console import service, updates
from console.db import DB, now


def portals(db: DB) -> list[dict]:
    linked = {i["slug"]: i for i in db.all("SELECT id, slug, name FROM institutes")}
    out = []
    try:
        lines = (updates.folder() / "portals.txt").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    asked = {r.get("name") for r in updates.requests_list() if r.get("action") == "link" and r.get("result") in ("QUEUED", "RUNNING")}
    for line in lines:
        p = (line.split("\t") + [""] * 6)[:6]
        if not updates.NAME_RE.match(p[0]):
            continue
        out.append({"name": p[0], "title": p[1] or p[0], "domain": p[2] or None, "port": p[3] or None, "enabled": p[4] != "0",
                    "demo": p[5] == "1", "linked": p[0] in linked, "institute_id": linked[p[0]]["id"] if p[0] in linked else None,
                    "linking": p[0] in asked})
    return out


def ask(db: DB, name: str) -> str:
    if not any(p["name"] == name for p in portals(db)):
        raise updates.UpdateError("That portal is not on this server.")
    return updates.ask(db, "link", name=name)


async def pickup(db: DB) -> list[str]:
    """Add every institute whose key the server has handed over. Returns the names added or re-linked."""
    d = updates.folder() / "links"
    done = []
    if not d.is_dir():
        return done
    for f in sorted(d.glob("*.env")):
        v = updates.read_kv(f)
        name, token, port = v.get("NAME", ""), v.get("TOKEN", ""), v.get("PORT", "")
        try:
            if not (updates.NAME_RE.match(name) and len(token) >= 32 and port.isdigit()):
                db.log("link.failed", f"{f.name}: incomplete hand-over")
                continue
            url = f"http://127.0.0.1:{int(port)}"
            try:
                status = await service.call({"id": 0, "url": url, "token": token}, "GET", "/internal/console/status")
            except service.InstituteError as e:
                db.log("link.failed", f"{name}: {e}")
                continue
            t = now()
            old = db.one("SELECT * FROM institutes WHERE slug = ?", name)
            if old:
                db.run("UPDATE institutes SET url = ?, token = ?, updated_at = ? WHERE id = ?", url, token, t, old["id"])
                db.log("institute.relinked", f"{name}: new key from the server", old["id"])
            else:
                title = (v.get("TITLE") or status.get("institute_name") or name)[:160]
                public = status.get("public_url") or (f"https://{v['DOMAIN']}" if v.get("DOMAIN") else None)
                iid = db.run("""INSERT INTO institutes (name, slug, url, public_url, token, extra_modules, created_at, updated_at)
                                VALUES (?, ?, ?, ?, ?, '[]', ?, ?)""", title, name, url, public, token, t, t)
                service.import_licence(db, iid, status.get("licence") or {})
                db.log("institute.added", f"{title} ({name}), added from this server", iid)
            done.append(name)
        finally:
            f.unlink(missing_ok=True)                 # the key lives on in the console's database only
    for name in done:
        inst = db.one("SELECT * FROM institutes WHERE slug = ?", name)
        if inst:
            await service.refresh(db, inst)
    return done
