"""The owner console's web app. Run: uvicorn console.main:create_app --factory (docker-compose.console.yml, docs/owner-console.md)."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator

from app.licence.catalog import ALL
from console import alerts, auth, service
from console.config import ConsoleSettings
from console.db import DB, now

HERE = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(HERE / "templates"))


class InstituteIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str = Field(pattern=r"^[a-z][a-z0-9]{1,19}$")
    url: str = Field(pattern=r"^https?://[A-Za-z0-9.\-]+(:[0-9]{2,5})?/?$")
    public_url: str | None = Field(default=None, max_length=200)
    token: str | None = Field(default=None, min_length=32, max_length=200)
    contact_person: str | None = Field(default=None, max_length=120)
    contact_phone: str | None = Field(default=None, max_length=40)
    contact_email: str | None = Field(default=None, max_length=160)
    price: str | None = Field(default=None, max_length=120)
    billing_notes: str | None = Field(default=None, max_length=1000)
    notes: str | None = Field(default=None, max_length=2000)

class RemoveIn(BaseModel):
    confirm: str

class LicenceIn(BaseModel):
    plan_code: str | None = None
    extra_modules: list[str] = []
    expires_on: date | None = None
    warn_days: int = Field(default=15, ge=0, le=90)
    grace_days: int = Field(default=14, ge=0, le=90)
    read_only: bool = False
    read_only_reason: str | None = Field(default=None, max_length=300)
    licence_contact: str | None = Field(default=None, max_length=200)

    @field_validator("extra_modules")
    @classmethod
    def _known(cls, v):
        return sorted({m for m in v if m in ALL})

class JobIn(BaseModel):
    kind: str = Field(pattern="^(BACKUP_NOW|VERIFY)$")

class PlanIn(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,29}$")
    name: str = Field(min_length=2, max_length=60)
    modules: list[str]
    price_note: str | None = Field(default=None, max_length=200)
    position: int = 0


def create_app(cfg: ConsoleSettings | None = None) -> FastAPI:
    cfg = cfg or ConsoleSettings.from_env()
    bad = cfg.problems()
    if bad and not cfg.dev:
        raise SystemExit("The owner console will not start until its settings are fixed:\n  - " + "\n  - ".join(bad))
    db = DB(cfg.db_path)

    @asynccontextmanager
    async def lifespan(_app):
        task = None if cfg.dev else asyncio.create_task(alerts.loop(db, cfg.poll_seconds, cfg.public_url))
        yield
        if task:
            task.cancel()

    app = FastAPI(title="Owner console", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.db, app.state.cfg = db, cfg
    app.mount("/console-static", StaticFiles(directory=str(HERE / "static")), name="console-static")

    # ------------------------------------------------------------------ every request
    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        open_paths = path in ("/login", "/health", "/favicon.ico") or path.startswith("/console-static/")
        user = auth.read_session(cfg.session_secret, request.cookies.get(auth.COOKIE))
        if user != cfg.owner_username:
            user = None
        if not open_paths and user is None:
            if path.startswith("/api/"):
                return JSONResponse({"detail": "Sign in again."}, status_code=401)
            return RedirectResponse("/login", status_code=303)
        # changes only from the console's own pages (fetch with this header; the cookie is SameSite=Strict as well)
        if path.startswith("/api/") and request.method not in ("GET", "HEAD") and request.headers.get("x-console-request") != "1":
            return JSONResponse({"detail": "Refused."}, status_code=403)
        request.state.user = user
        resp = await call_next(request)
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                                                   "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return resp

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon() -> Response:
        return Response(status_code=204)

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "last_round": db.get("last_round")}

    # ------------------------------------------------------------------ sign in / out
    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        return templates.TemplateResponse(request, "login.html", {"error": None, "locked": auth.locked_for()})

    @app.post("/login", response_class=HTMLResponse)
    async def login(request: Request):
        form = await request.form()
        wait = auth.locked_for()
        if wait:
            return templates.TemplateResponse(request, "login.html", {"error": f"Too many wrong tries. Wait {wait // 60 + 1} minutes.", "locked": wait},
                                              status_code=429)
        username, password, code = str(form.get("username", "")), str(form.get("password", "")), str(form.get("code", ""))
        step = auth.matching_step(cfg.totp_secret, code) if cfg.totp_secret else None
        last = db.get("totp_last_step", 0)
        good = (username == cfg.owner_username and auth.password_ok(cfg.owner_password_hash, password) and step is not None and step > last)
        if not good:
            auth.failed()
            db.log("login.failed", f"username={username[:40]} ip={request.client.host if request.client else '?'}")
            await asyncio.sleep(1)
            return templates.TemplateResponse(request, "login.html", {"error": "Those details are not right.", "locked": 0}, status_code=401)
        db.put("totp_last_step", step)
        auth.reset_failures()
        db.log("login", f"ip={request.client.host if request.client else '?'}")
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(auth.COOKIE, auth.make_session(cfg.session_secret, username), max_age=auth.SESSION_SECONDS, httponly=True,
                        secure=cfg.secure_cookies and not cfg.dev, samesite="strict", path="/")
        return resp

    @app.post("/logout")
    async def logout():
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(auth.COOKIE, path="/")
        return resp

    # ------------------------------------------------------------------ pages (filled by console.js from the API)
    def page(name: str, request: Request, **ctx):
        return templates.TemplateResponse(request, name, {"active": name.split(".")[0], **ctx})

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request):
        return page("overview.html", request)

    @app.get("/institutes/{inst_id}", response_class=HTMLResponse)
    async def institute_page(request: Request, inst_id: int):
        if not db.one("SELECT id FROM institutes WHERE id = ?", inst_id):
            raise HTTPException(404)
        return page("institute.html", request, inst_id=inst_id)

    @app.get("/plans", response_class=HTMLResponse)
    async def plans_page(request: Request):
        return page("plans.html", request)

    @app.get("/alerts", response_class=HTMLResponse)
    async def alerts_page(request: Request):
        return page("alerts.html", request)

    # ------------------------------------------------------------------ API: institutes
    def inst_or_404(inst_id: int) -> dict:
        inst = db.one("SELECT * FROM institutes WHERE id = ?", inst_id)
        if not inst:
            raise HTTPException(404, "No such institute.")
        return inst

    @app.get("/api/overview")
    async def overview() -> dict:
        rows = [service.summary(db, i) for i in db.all("SELECT * FROM institutes ORDER BY name")]
        return {"institutes": rows, "last_round": db.get("last_round"), "poll_seconds": cfg.poll_seconds,
                "totals": {"institutes": len(rows), "up": sum(1 for r in rows if r["up"]),
                           "students": sum((r["counts"] or {}).get("students") or 0 for r in rows),
                           "staff": sum((r["counts"] or {}).get("staff") or 0 for r in rows),
                           "problems": sum(len(r["problems"]) for r in rows)}}


    @app.post("/api/institutes", status_code=201)
    async def add_institute(body: InstituteIn) -> dict:
        if not body.token:
            raise HTTPException(422, "Paste the key that sites.sh console-link showed for this institute.")
        if db.one("SELECT id FROM institutes WHERE slug = ?", body.slug):
            raise HTTPException(422, f"'{body.slug}' is already in the console.")
        probe = {"id": 0, "url": body.url, "token": body.token}
        try:
            status = await service.call(probe, "GET", "/internal/console/status")
        except service.InstituteError as e:
            raise HTTPException(422, f"Not added. {e}") from e
        t = now()
        inst_id = db.run("""INSERT INTO institutes (name, slug, url, public_url, token, contact_person, contact_phone, contact_email, price,
                            billing_notes, notes, extra_modules, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?)""",
                         body.name, body.slug, body.url.rstrip("/"), body.public_url or status.get("public_url"), body.token, body.contact_person,
                         body.contact_phone, body.contact_email, body.price, body.billing_notes, body.notes, t, t)
        service.import_licence(db, inst_id, status.get("licence") or {})
        db.log("institute.added", f"{body.name} ({body.slug}) at {body.url}", inst_id)
        await service.refresh(db, inst_or_404(inst_id))
        return {"id": inst_id}

    @app.get("/api/institutes/{inst_id}")
    async def institute(inst_id: int) -> dict:
        inst = inst_or_404(inst_id)
        snap = service.snapshot(db, inst_id)
        safe = {k: v for k, v in inst.items() if k != "token"}
        safe["extra_modules"] = json.loads(inst.get("extra_modules") or "[]")
        safe["token_set"] = bool(inst.get("token"))
        return {"institute": safe, "summary": service.summary(db, inst), "status": (snap or {}).get("data"),
                "licence_would_send": service.licence_body(db, inst),
                "history": db.all("SELECT at, action, detail FROM history WHERE institute_id = ? ORDER BY id DESC LIMIT 40", inst_id)}

    @app.put("/api/institutes/{inst_id}")
    async def edit_institute(inst_id: int, body: InstituteIn) -> dict:
        inst = inst_or_404(inst_id)
        if body.slug != inst["slug"] and db.one("SELECT id FROM institutes WHERE slug = ?", body.slug):
            raise HTTPException(422, f"'{body.slug}' is already in the console.")
        token = body.token or inst["token"]
        if body.token or body.url.rstrip("/") != inst["url"]:
            try:
                await service.call({"id": inst_id, "url": body.url, "token": token}, "GET", "/internal/console/status")
            except service.InstituteError as e:
                raise HTTPException(422, f"Not saved. {e}") from e
        db.run("""UPDATE institutes SET name = ?, slug = ?, url = ?, public_url = ?, token = ?, contact_person = ?, contact_phone = ?,
                  contact_email = ?, price = ?, billing_notes = ?, notes = ?, updated_at = ? WHERE id = ?""",
               body.name, body.slug, body.url.rstrip("/"), body.public_url, token, body.contact_person, body.contact_phone, body.contact_email,
               body.price, body.billing_notes, body.notes, now(), inst_id)
        db.log("institute.edited", "details" + (" and a new key" if body.token else ""), inst_id)
        return {"ok": True}


    @app.post("/api/institutes/{inst_id}/remove")
    async def remove_institute(inst_id: int, body: RemoveIn) -> dict:
        inst = inst_or_404(inst_id)
        if body.confirm != inst["slug"]:
            raise HTTPException(422, f"Type {inst['slug']} to remove it from the console.")
        db.run("DELETE FROM institutes WHERE id = ?", inst_id)
        db.run("DELETE FROM issues WHERE institute_id = ?", inst_id)
        db.log("institute.removed", f"{inst['name']} ({inst['slug']}) removed from the console; the institute itself was not touched")
        return {"ok": True}

    @app.post("/api/institutes/{inst_id}/refresh")
    async def refresh(inst_id: int) -> dict:
        await service.refresh(db, inst_or_404(inst_id))
        return service.summary(db, inst_or_404(inst_id))


    @app.put("/api/institutes/{inst_id}/licence")
    async def set_licence(inst_id: int, body: LicenceIn) -> dict:
        inst = inst_or_404(inst_id)
        if body.plan_code and not db.one("SELECT code FROM plans WHERE code = ?", body.plan_code):
            raise HTTPException(422, "No such plan.")
        if body.read_only and not (body.read_only_reason or "").strip():
            raise HTTPException(422, "Say why it is read-only; everyone at the institute sees it.")
        before = service.licence_body(db, inst)
        new = {**inst, "plan_code": body.plan_code, "extra_modules": json.dumps(body.extra_modules),
               "expires_on": body.expires_on.isoformat() if body.expires_on else None, "warn_days": body.warn_days, "grace_days": body.grace_days,
               "read_only": 1 if body.read_only else 0, "read_only_reason": (body.read_only_reason or "").strip() or None,
               "licence_contact": (body.licence_contact or "").strip() or None}
        try:
            applied = await service.push_licence(db, new)        # the institute first: if it cannot be reached nothing is saved
        except service.InstituteError as e:
            raise HTTPException(502, f"Not changed. {e}") from e
        db.run("""UPDATE institutes SET plan_code = ?, extra_modules = ?, expires_on = ?, warn_days = ?, grace_days = ?, read_only = ?,
                  read_only_reason = ?, licence_contact = ?, licence_pushed_at = ?, updated_at = ? WHERE id = ?""",
               new["plan_code"], new["extra_modules"], new["expires_on"], new["warn_days"], new["grace_days"], new["read_only"],
               new["read_only_reason"], new["licence_contact"], now(), now(), inst_id)
        after = service.licence_body(db, new)
        changed = {k: [before.get(k), after.get(k)] for k in after if before.get(k) != after.get(k)}
        db.log("licence.set", json.dumps(changed, default=str), inst_id)
        await service.refresh(db, inst_or_404(inst_id))
        return {"applied": applied}


    @app.post("/api/institutes/{inst_id}/jobs")
    async def job(inst_id: int, body: JobIn) -> dict:
        inst = inst_or_404(inst_id)
        try:
            out = await service.call(inst, "POST", "/internal/console/jobs", {"kind": body.kind})
        except service.InstituteError as e:
            raise HTTPException(502, str(e)) from e
        db.log("server.asked", f"{body.kind}{' (already waiting)' if out.get('already') else ''}", inst_id)
        await service.refresh(db, inst)                          # so the request shows on the page at once
        return out

    # ------------------------------------------------------------------ API: plans
    @app.get("/api/plans")
    async def plans() -> dict:
        rows = db.all("SELECT * FROM plans ORDER BY position, name")
        used = {r["plan_code"]: r["n"] for r in db.all("SELECT plan_code, count(*) AS n FROM institutes GROUP BY plan_code")}
        for r in rows:
            r["modules"] = json.loads(r["modules"])
            r["institutes"] = used.get(r["code"], 0)
        return {"plans": rows, "modules": service.module_list()}


    @app.put("/api/plans/{code}")
    async def save_plan(code: str, body: PlanIn) -> dict:
        if body.code != code:
            raise HTTPException(422, "The code cannot be changed.")
        mods = sorted({m for m in body.modules if m in ALL})
        db.run("""INSERT INTO plans (code, name, modules, price_note, position) VALUES (?, ?, ?, ?, ?) ON CONFLICT(code) DO UPDATE SET
                  name = excluded.name, modules = excluded.modules, price_note = excluded.price_note, position = excluded.position""",
               code, body.name, json.dumps(mods), body.price_note, body.position)
        db.log("plan.saved", f"{code}: {', '.join(mods)}")
        users = db.all("SELECT * FROM institutes WHERE plan_code = ?", code)
        failed = []
        for inst in users:                                       # institutes on this plan get the change at once
            try:
                await service.push_licence(db, inst)
                db.log("licence.set", f"plan {code} changed", inst["id"])
            except service.InstituteError as e:
                failed.append(f"{inst['name']}: {e}")
        return {"ok": True, "institutes_updated": len(users) - len(failed), "failed": failed}

    @app.delete("/api/plans/{code}")
    async def delete_plan(code: str) -> dict:
        if db.one("SELECT id FROM institutes WHERE plan_code = ?", code):
            raise HTTPException(422, "Institutes are on this plan. Move them to another plan first.")
        db.run("DELETE FROM plans WHERE code = ?", code)
        db.log("plan.deleted", code)
        return {"ok": True}

    # ------------------------------------------------------------------ API: alerts
    @app.get("/api/alerts")
    async def alert_settings() -> dict:
        issues = db.all("""SELECT i.*, s.name AS institute FROM issues i LEFT JOIN institutes s ON s.id = i.institute_id
                           ORDER BY (i.resolved_at IS NULL) DESC, i.last_seen DESC LIMIT 100""")
        return {"settings": alerts.public_settings(db), "issues": issues,
                "sent": db.all("SELECT at, detail FROM history WHERE action = 'alert.sent' ORDER BY id DESC LIMIT 30"),
                "logins": db.all("SELECT at, action, detail FROM history WHERE action LIKE 'login%' ORDER BY id DESC LIMIT 20")}

    @app.put("/api/alerts")
    async def save_alerts(request: Request) -> dict:
        body = await request.json()
        if not isinstance(body, dict):
            raise HTTPException(422, "Bad settings.")
        alerts.save_settings(db, body)
        db.log("alerts.saved", "alert settings changed")
        return {"settings": alerts.public_settings(db)}

    @app.post("/api/alerts/test")
    async def test_alert() -> dict:
        out = await alerts.send_all(db, "✅ Owner console: test", "If you can read this, alerts reach you.")
        return {"result": out or ["No channel is switched on."]}

    @app.post("/api/round")
    async def run_round() -> dict:
        return await alerts.round_once(db, cfg.public_url)

    return app


# Run with: uvicorn console.main:create_app --factory (no app is built just by importing this module)
