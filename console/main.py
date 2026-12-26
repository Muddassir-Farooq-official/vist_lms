"""The owner console's web app. Run: uvicorn console.main:create_app --factory (docker-compose.console.yml, docs/owner-console.md)."""
from __future__ import annotations

import asyncio
import re
import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field, field_validator

from app.licence.catalog import ALL
from console import alerts, auth, billing, control, documents, linking, schools, service, support, updates, videos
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

class BroadcastIn(BaseModel):
    who: str = Field(pattern="^(ALL|PLANS|CHOSEN)$")
    plans: list[str] = []
    institute_ids: list[int] = []
    message: str = Field(min_length=3, max_length=300)
    audience: str = Field(pattern="^(ADMINS|EVERYONE)$")
    days: int = Field(default=3, ge=1, le=60)
    tone: str = Field(default="blue", pattern="^(blue|green|orange|red|purple|teal|ink|yellow)$")
    notify_admins: bool = True


class NoticeIn(BaseModel):
    institute_ids: list[int] = Field(min_length=1, max_length=200)
    messages: dict[str, str] = {}
    tone: str = Field(default="red", pattern="^(red|orange|yellow|blue)$")
    popup: bool = True
    starts_on: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    ends_on: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    stop_on: str | None = Field(default=None, pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    invoice_id: int | None = None
    invoice_button: bool = True
    remove_when_paid: bool = True
    notify: bool = True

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
    def _known(cls, v):                       # LMS or school modules; set_licence keeps only those of the institute's kind
        from console import schools

        return sorted({m for m in v if m in ALL or m in schools.ALL})

class JobIn(BaseModel):
    kind: str = Field(pattern="^(BACKUP_NOW|VERIFY)$")

class CompanyIn(BaseModel):
    name: str = Field(default="", max_length=160)
    address: str = Field(default="", max_length=500)
    phone: str = Field(default="", max_length=60)
    email: str = Field(default="", max_length=160)
    bank_details: str = Field(default="", max_length=1000)
    footer: str = Field(default="", max_length=500)
    currency: str = Field(default="Rs", max_length=8)
    prefix: str = Field(default="INV", max_length=8)

class ProfileIn(BaseModel):
    amount: str = Field(max_length=20)
    cycle_months: int = 1
    next_period_start: date | None = None
    invoice_days_before: int = Field(default=15, ge=0, le=60)
    auto_invoice: bool = True
    description: str | None = Field(default=None, max_length=200)
    contact_name: str | None = Field(default=None, max_length=120)
    contact_email: str | None = Field(default=None, max_length=160)
    contact_phone: str | None = Field(default=None, max_length=40)
    remind_email: bool = True
    remind_whatsapp: bool = True
    note: str | None = Field(default=None, max_length=500)

class LineIn(BaseModel):
    description: str = Field(default="", max_length=200)
    amount: str = Field(default="0", max_length=20)

class InvoiceIn(BaseModel):
    lines: list[LineIn] = Field(min_length=1, max_length=20)
    issued_on: date | None = None
    due_on: date
    period_start: date | None = None
    period_end: date | None = None
    note: str | None = Field(default=None, max_length=500)

class PaymentIn(BaseModel):
    received_on: date
    amount: str = Field(max_length=20)
    method: str
    reference: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=300)

class CancelIn(BaseModel):
    reason: str = Field(max_length=300)

class AdminPasswordIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=10, max_length=256)
    password2: str = Field(min_length=10, max_length=256)
    end_sessions: bool = True
    reset_two_step: bool = False
    code: str = Field(max_length=12)

class TwoStepResetIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    code: str = Field(max_length=12)

class MessageIn(BaseModel):
    message: str = Field(min_length=3, max_length=300)
    audience: str = Field(pattern="^(ADMINS|EVERYONE)$")
    days: int = Field(default=3, ge=1, le=60)
    tone: str = Field(default="orange", pattern="^(blue|green|orange|red|purple|teal|ink|yellow)$")
    notify_admins: bool = True

class CodeIn(BaseModel):
    code: str = Field(max_length=12)


class ClosureIn(BaseModel):
    closed: bool
    title: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=2000)
    admins_may_enter: bool = False


class BotIn(BaseModel):
    enabled: bool


class DesignIn(BaseModel):
    key: str = Field(pattern="^[a-z]{2,20}$")
    value: str = Field(pattern="^(classic|new)$")

class ServerActionIn(BaseModel):
    action: str = Field(pattern="^(restart|off|on|logs)$")
    confirm: str | None = Field(default=None, max_length=40)

class CustomerIn(BaseModel):
    name: str = Field(default="", max_length=200)
    contact_person: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=60)
    email: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=300)

class DocLineIn(BaseModel):
    description: str = Field(default="", max_length=300)
    qty: str = Field(default="1", max_length=20)
    unit_price: str = Field(default="0", max_length=20)

class DocumentIn(BaseModel):
    kind: str = Field(pattern="^(INVOICE|QUOTATION|RECEIPT)$")
    customer: CustomerIn
    customer_id: int | None = None
    save_customer: bool = True
    issued_on: date | None = None
    until_on: date | None = None
    lines: list[DocLineIn] = Field(min_length=1, max_length=60)
    discount_type: str = Field(default="NONE", pattern="^(NONE|AMOUNT|PERCENT)$")
    discount_value: str = Field(default="0", max_length=20)
    tax_label: str | None = Field(default=None, max_length=30)
    tax_percent: str = Field(default="0", max_length=10)
    paid: str = Field(default="0", max_length=20)
    method: str | None = Field(default=None, max_length=20)
    reference: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=1000)

class DocPaymentIn(BaseModel):
    amount: str = Field(max_length=20)
    received_on: date
    method: str = Field(max_length=20)
    reference: str | None = Field(default=None, max_length=120)
    make_receipt: bool = True

class LogoIn(BaseModel):
    data_url: str | None = Field(default=None, max_length=450_000)

class TicketReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    close: bool = False

class VideoIn(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    url: str = Field(min_length=5, max_length=300)
    description: str | None = Field(default=None, max_length=2000)

class ApproveIn(BaseModel):
    image: str = Field(max_length=100)

class UpdateOneIn(BaseModel):
    image: str | None = Field(default=None, max_length=100)
    confirm: str | None = Field(default=None, max_length=40)
    reason: str | None = Field(default=None, max_length=200)

class PlanIn(BaseModel):
    code: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,29}$")
    name: str = Field(min_length=2, max_length=60)
    modules: list[str]
    price_note: str | None = Field(default=None, max_length=200)
    position: int = 0
    kind: str = Field(default="lms", pattern="^(lms|school)$")          # an LMS plan, or a school plan (school modules)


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
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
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
        return page("overview.html", request, kind=schools.LMS)

    @app.get("/schools", response_class=HTMLResponse)
    async def schools_page(request: Request):
        return templates.TemplateResponse(request, "overview.html", {"active": "schools", "kind": schools.SCHOOL})

    def one_page(request: Request, inst_id: int, kind: str):
        inst = db.one("SELECT id, kind FROM institutes WHERE id = ?", inst_id)
        if not inst:
            raise HTTPException(404)
        if schools.kind_of(inst) != kind:                      # a school opened as an institute, or the other way round
            return RedirectResponse(("/schools/" if schools.is_school(inst) else "/institutes/") + str(inst_id), status_code=303)
        return templates.TemplateResponse(request, "institute.html", {"active": "school" if kind == schools.SCHOOL else "institute",
                                                                     "inst_id": inst_id, "kind": kind})

    @app.get("/institutes/{inst_id}", response_class=HTMLResponse)
    async def institute_page(request: Request, inst_id: int):
        return one_page(request, inst_id, schools.LMS)

    @app.get("/schools/{inst_id}", response_class=HTMLResponse)
    async def school_page(request: Request, inst_id: int):
        return one_page(request, inst_id, schools.SCHOOL)

    @app.get("/plans", response_class=HTMLResponse)
    async def plans_page(request: Request, kind: str = schools.LMS):
        return page("plans.html", request, kind=schools.SCHOOL if kind == schools.SCHOOL else schools.LMS)

    @app.get("/billing", response_class=HTMLResponse)
    async def billing_page(request: Request):
        return page("billing.html", request)

    @app.get("/invoices/{inv_id}", response_class=HTMLResponse)
    async def invoice_page(inv_id: int):
        from app.licence.invoice import INVOICE_CSP, render

        inv = billing.invoice(db, inv_id)
        if inv is None:
            raise HTTPException(404)
        inst = inst_or_404(inv["institute_id"])
        body = billing.body_for_institute(db, inst)
        inv["payments"] = [{"received_on": p["received_on"], "amount": p["amount"], "method": p["method_text"], "reference": p.get("reference")}
                           for p in inv["payments"]]
        return HTMLResponse(render(inv, body["company"], body["customer"]), headers={"Content-Security-Policy": INVOICE_CSP})

    @app.get("/documents", response_class=HTMLResponse)
    async def documents_page(request: Request):
        return page("documents.html", request)

    @app.get("/documents/{doc_id}/print", response_class=HTMLResponse)
    async def document_print(doc_id: int):
        from app.licence.invoice import INVOICE_CSP

        d = documents.get(db, doc_id)
        if d is None:
            raise HTTPException(404)
        return HTMLResponse(documents.render(d, documents.company_with_logo(db)), headers={"Content-Security-Policy": INVOICE_CSP})

    @app.get("/videos", response_class=HTMLResponse)
    async def videos_page(request: Request):
        return page("videos.html", request)

    @app.get("/support", response_class=HTMLResponse)
    async def support_page(request: Request):
        return page("support.html", request)

    @app.get("/server", response_class=HTMLResponse)
    async def server_page(request: Request):
        return page("server.html", request)

    @app.get("/notices", response_class=HTMLResponse)
    async def notices_page(request: Request):
        return page("notices.html", request)

    @app.get("/api/notices")
    async def notices_state(institute_id: int | None = None) -> dict:
        from console import notices

        insts = schools.lms_only(db.all("SELECT id, name, slug, kind FROM institutes ORDER BY name"))    # payment notices: LMS portals (schools: later)
        for i in insts:
            inv = notices.open_invoice(db, i["id"])
            i["open_invoice"] = {"id": inv["id"], "number": inv["number"], "left": inv["left"], "due_on": inv["due_on"], "state": inv["state"]} if inv else None
        return {"notices": notices.listing(db, institute_id), "institutes": insts, "groups": notices.GROUPS, "templates": notices.TEMPLATES,
                "currency": billing.company(db)["currency"]}

    @app.post("/api/notices/preview")
    async def notices_preview(body: NoticeIn) -> dict:
        from console import notices

        return {"previews": notices.preview(db, body.institute_ids, body.messages, body.invoice_id, body.stop_on)}

    @app.post("/api/notices", status_code=201)
    async def notices_place(body: NoticeIn) -> dict:
        from console import notices

        try:
            return await notices.place(db, body.model_dump())
        except notices.NoticeError as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/api/notices/{notice_id}/remove")
    async def notices_remove(notice_id: int) -> dict:
        from console import notices

        try:
            return await notices.take_down(db, notice_id)
        except notices.NoticeError as e:
            raise HTTPException(404, str(e)) from e
        except service.InstituteError as e:
            raise HTTPException(502, f"The institute did not answer: {e} Try again in a few minutes.") from e

    @app.get("/api/broadcasts")
    async def broadcasts_state() -> dict:
        from console import broadcast

        plans = db.all("SELECT code, name FROM plans WHERE kind = 'lms' ORDER BY name")
        for p in plans:
            p["institutes"] = db.one("SELECT count(*) AS n FROM institutes WHERE plan_code = ?", p["code"])["n"]
        return {"broadcasts": broadcast.listing(db), "plans": plans,
                "institutes": schools.lms_only(db.all("SELECT id, name, plan_code, kind FROM institutes ORDER BY name"))}

    @app.post("/api/broadcasts", status_code=201)
    async def broadcasts_send(body: BroadcastIn) -> dict:
        from console import broadcast

        try:
            return await broadcast.send(db, body.model_dump())
        except broadcast.BroadcastError as e:
            raise HTTPException(422, str(e)) from e

    @app.post("/api/broadcasts/{bid}/remove")
    async def broadcasts_remove(bid: int) -> dict:
        from console import broadcast

        try:
            return await broadcast.take_down(db, bid)
        except broadcast.BroadcastError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/usage", response_class=HTMLResponse)
    async def usage_page(request: Request):
        return page("usage.html", request)

    @app.get("/api/usage")
    async def usage_state() -> dict:
        from console import usage

        return usage.overview(db)

    @app.post("/api/institutes/{inst_id}/usage/refresh")
    async def usage_refresh(inst_id: int) -> dict:
        from console import usage

        inst = inst_or_404(inst_id)
        u = await usage.fetch(db, inst, force=True)
        return usage.analyse(db, inst, u)

    @app.get("/business", response_class=HTMLResponse)
    async def business_page(request: Request):
        return page("business.html", request)

    @app.get("/api/business")
    async def business_state() -> dict:
        from console import business

        return business.overview(db)

    @app.get("/api/institutes/{inst_id}/trends")
    async def institute_trends(inst_id: int) -> dict:
        from console import trends

        inst_or_404(inst_id)
        return trends.for_institute(db, inst_id)

    @app.get("/downloads/{ticket}")
    async def download(ticket: str):
        t = control.use_ticket(ticket)
        if t is None:
            raise HTTPException(404, "This download link has expired. Ask for it again (each link works once, for 5 minutes).")
        inst = inst_or_404(t["inst"])
        try:
            client, r = await control.open_download(inst, t["job"])
        except control.ControlError as e:
            raise HTTPException(404, str(e)) from e
        db.log("package.downloaded", f"complete package {t['job']} ({r.headers.get('content-length', '?')} bytes)", inst["id"])

        async def body():
            try:
                async for chunk in r.aiter_bytes(1 << 20):
                    yield chunk
            finally:
                await r.aclose()
                await client.aclose()
        cd = r.headers.get("content-disposition") or f'attachment; filename="{inst["slug"]}-complete.zip"'
        headers = {"Content-Disposition": cd, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        if r.headers.get("content-length"):
            headers["Content-Length"] = r.headers["content-length"]
        return StreamingResponse(body(), media_type="application/zip", headers=headers)

    @app.get("/updates", response_class=HTMLResponse)
    async def updates_page(request: Request):
        return page("updates.html", request)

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
    async def overview(kind: str = schools.LMS) -> dict:
        kind = schools.SCHOOL if kind == schools.SCHOOL else schools.LMS
        rows = [service.summary(db, i) for i in db.all("SELECT * FROM institutes ORDER BY name") if schools.kind_of(i) == kind]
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
        kind = schools.SCHOOL if status.get("kind") == schools.SCHOOL else schools.LMS
        # a school goes read-only the day after its licence ends (owner's decision, December 2026): grace 0 to start with
        inst_id = db.run("""INSERT INTO institutes (name, slug, url, public_url, token, contact_person, contact_phone, contact_email, price,
                            billing_notes, notes, extra_modules, created_at, updated_at, kind, grace_days)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?)""",
                         body.name, body.slug, body.url.rstrip("/"), body.public_url or status.get("public_url"), body.token, body.contact_person,
                         body.contact_phone, body.contact_email, body.price, body.billing_notes, body.notes, t, t, kind,
                         0 if kind == schools.SCHOOL else 14)
        service.import_licence(db, inst_id, status.get("licence") or {})
        db.log("institute.added", f"{body.name} ({body.slug}) at {body.url}" + (" (a school)" if kind == schools.SCHOOL else ""), inst_id)
        await service.refresh(db, inst_or_404(inst_id))
        return {"id": inst_id, "kind": kind, "page": ("/schools/" if kind == schools.SCHOOL else "/institutes/") + str(inst_id)}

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
        if db.one("SELECT id FROM invoices WHERE institute_id = ? LIMIT 1", inst_id):
            raise HTTPException(422, "It has invoices in Billing, which would be lost with it. It stays in the console.")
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
        kind = schools.kind_of(inst)
        plan_row = db.one("SELECT code, kind FROM plans WHERE code = ?", body.plan_code) if body.plan_code else None
        if body.plan_code and (plan_row is None or schools.kind_of(plan_row) != kind):
            raise HTTPException(422, "No such plan" + (" for schools." if kind == schools.SCHOOL else "."))
        body.extra_modules = sorted(m for m in body.extra_modules if m in service.catalog(kind))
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

    # ------------------------------------------------------------------ API: billing
    def bad(e: Exception):
        return HTTPException(422, str(e))

    async def after_change(inst_id: int) -> dict:
        """Reminders for anything new (the invoice email/WhatsApp, the portal's notification), and the institute updated."""
        return await alerts.billing_round(db, cfg.public_url, only=inst_id)

    def portal_closed(inst_id: int) -> bool | None:
        """From the latest status: True / False, or None when not known (no status yet, or an institute not updated)."""
        snap = service.snapshot(db, inst_id)
        c = ((snap or {}).get("data") or {}).get("closure") or {}
        return c.get("closed")

    @app.get("/api/billing")
    async def billing_overview() -> dict:
        owes = billing.owes(db)
        for r in owes["institutes"]:
            r["portal_closed"] = portal_closed(r["id"])
        return {**owes, "company": billing.company(db), "logo": db.get("company_logo") or None, "methods": [{"key": k, "label": billing.METHOD_TEXT[k]} for k in billing.METHODS],
                "cycles": [{"months": k, "label": v} for k, v in billing.CYCLES.items()]}

    @app.put("/api/billing/company")
    async def save_company(body: CompanyIn) -> dict:
        c = billing.save_company(db, body.model_dump())
        db.log("billing.company", "your details on invoices changed")
        for inst in db.all("SELECT * FROM institutes"):
            await service.push_billing(db, inst)
        return {"company": c}

    @app.get("/api/institutes/{inst_id}/billing")
    async def institute_billing(inst_id: int) -> dict:
        inst_or_404(inst_id)
        return {"profile": billing.profile(db, inst_id), "invoices": billing.invoices_for(db, inst_id), "company": billing.company(db),
                "methods": [{"key": k, "label": billing.METHOD_TEXT[k]} for k in billing.METHODS],
                "cycles": [{"months": k, "label": v} for k, v in billing.CYCLES.items()]}

    @app.put("/api/institutes/{inst_id}/billing")
    async def save_billing(inst_id: int, body: ProfileIn) -> dict:
        inst_or_404(inst_id)
        try:
            p = billing.save_profile(db, inst_id, body.model_dump())
        except billing.BillingError as e:
            raise bad(e) from e
        out = await after_change(inst_id)
        return {"profile": billing.profile(db, inst_id), "round": out, "made": p}

    @app.post("/api/institutes/{inst_id}/invoices", status_code=201)
    async def make_invoice(inst_id: int, body: InvoiceIn) -> dict:
        inst = inst_or_404(inst_id)
        try:
            inv_id = billing.create_invoice(db, inst, lines=[l.model_dump() for l in body.lines], due_on=body.due_on, issued_on=body.issued_on,
                                            period_start=body.period_start, period_end_=body.period_end, note=body.note)
        except billing.BillingError as e:
            raise bad(e) from e
        await after_change(inst_id)
        return billing.invoice(db, inv_id)

    @app.post("/api/invoices/{inv_id}/payments")
    async def pay(inv_id: int, body: PaymentIn) -> dict:
        try:
            inv = billing.record_payment(db, inv_id, received_on=body.received_on, amount=body.amount, method=body.method,
                                         reference=body.reference, note=body.note)
        except billing.BillingError as e:
            raise bad(e) from e
        inst = inst_or_404(inv["institute_id"])
        extended = None
        if inv["status"] == "PAID":
            new_end = billing.extension_for(db, inst, inv)
            inst = billing.apply_extension(db, inst, inv)
            extended = {"expires_on": inst.get("expires_on"), "moved": new_end is not None, "sent": False}
            if new_end is not None:
                try:
                    await service.push_licence(db, inst)
                    db.put(f"licence_pending:{inst['id']}", False)
                    extended["sent"] = True
                except service.InstituteError as e:
                    extended["error"] = f"{e} It will be sent again every few minutes until it arrives."
        await service.push_billing(db, inst, force=True)
        taken = 0
        if inv["status"] == "PAID":
            from console import notices

            taken = await notices.after_payment(db, inv_id)
        still_overdue = sum(1 for i in billing.invoices_for(db, inst["id"]) if i["status"] in ("ISSUED", "PART_PAID") and i["state"] == "OVERDUE")
        return {"invoice": billing.invoice(db, inv_id), "licence": extended, "notices_removed": taken,
                "portal_closed": portal_closed(inst["id"]), "still_overdue": still_overdue}

    @app.post("/api/payments/{payment_id}/undo")
    async def undo(payment_id: int) -> dict:
        try:
            inv = billing.undo_payment(db, payment_id)
        except billing.BillingError as e:
            raise bad(e) from e
        await service.push_billing(db, inst_or_404(inv["institute_id"]), force=True)
        return {"invoice": inv}

    @app.post("/api/invoices/{inv_id}/cancel")
    async def cancel(inv_id: int, body: CancelIn) -> dict:
        try:
            inv = billing.cancel_invoice(db, inv_id, body.reason)
        except billing.BillingError as e:
            raise bad(e) from e
        await service.push_billing(db, inst_or_404(inv["institute_id"]), force=True)
        return {"invoice": inv}

    # ------------------------------------------------------------------ API: safe updates
    def asked(action: str, **kw) -> dict:
        try:
            rid = updates.ask(db, action, **kw)
        except updates.UpdateError as e:
            raise HTTPException(422, str(e)) from e
        return {"id": rid, "note": "Asked. The server starts it within a minute; this page shows the result."}

    @app.get("/api/updates")
    async def updates_state() -> dict:
        return updates.state(db)

    @app.post("/api/updates/approve")
    async def approve(body: ApproveIn) -> dict:
        st = updates.state(db)
        p = (st.get("pending") or {})
        if p.get("IMAGE") != body.image or p.get("STAGE") != "WAITING":
            raise HTTPException(422, "That update is not the one waiting for approval any more. Reload the page.")
        return asked("approve", image=body.image)

    @app.post("/api/updates/{name}/{action}")
    async def update_one(name: str, action: str, body: UpdateOneIn) -> dict:
        if action not in ("update", "rollback", "hold", "release"):
            raise HTTPException(404)
        if action == "rollback" and body.confirm != name:
            raise HTTPException(422, f"Type {name} to put it back on its previous version.")
        if action == "hold" and len((body.reason or "").strip()) < 3:
            raise HTTPException(422, "Say why it is on hold (e.g. exams until 15 December).")
        return asked(action, name=name, image=body.image if action == "update" else None, reason=body.reason)

    # ------------------------------------------------------------------ API: training videos
    @app.get("/api/videos")
    async def video_list() -> dict:
        return {"items": videos.listing(db)}

    async def _vsave(fn):
        try:
            out = fn()
        except videos.VideoError as e:
            raise HTTPException(422, str(e)) from e
        sent = await videos.push_all(db)
        return {"video": out, "sent_to": sent}

    @app.post("/api/videos", status_code=201)
    async def video_add(body: VideoIn) -> dict:
        return await _vsave(lambda: videos.save(db, body.model_dump()))

    @app.put("/api/videos/{vid}")
    async def video_edit(vid: int, body: VideoIn) -> dict:
        return await _vsave(lambda: videos.save(db, body.model_dump(), vid))

    @app.delete("/api/videos/{vid}")
    async def video_delete(vid: int) -> dict:
        return await _vsave(lambda: videos.delete(db, vid))

    @app.post("/api/videos/{vid}/move")
    async def video_move(vid: int, step: int = 1) -> dict:
        return await _vsave(lambda: videos.move(db, vid, max(-1, min(1, step))))

    # ------------------------------------------------------------------ API: support tickets
    @app.get("/api/support")
    async def support_list(refresh: bool = False, open_only: bool = False) -> dict:
        if refresh:
            await support.sync_all(db)
        items = support.listing(db, open_only)
        return {"items": items, "waiting": sum(1 for t in items if t["status"] == "OPEN")}

    @app.get("/api/support/{tid}")
    async def support_get(tid: int) -> dict:
        t = support.get(db, tid)
        if t is None:
            raise HTTPException(404)
        return t

    @app.post("/api/support/{tid}/reply")
    async def support_reply(tid: int, body: TicketReplyIn) -> dict:
        try:
            return await support.reply(db, tid, body.text.strip(), body.close)
        except service.InstituteError as e:
            raise HTTPException(502, f"The institute did not answer: {e}") from e
    # ------------------------------------------------------------------ API: add from this server
    @app.get("/api/server-portals")
    async def server_portals() -> dict:
        added = await linking.pickup(db)
        return {"ready": (updates.folder() / "portals.txt").is_file(), "portals": linking.portals(db), "added": added}

    @app.post("/api/server-portals/{name}/link")
    async def link_portal(name: str) -> dict:
        try:
            rid = linking.ask(db, name)
        except updates.UpdateError as e:
            raise HTTPException(422, str(e)) from e
        return {"id": rid}

    # ------------------------------------------------------------------ API: control of one institute
    async def via(fn, *a, **kw):
        try:
            return await fn(*a, **kw)
        except service.InstituteError as e:
            raise HTTPException(502, f"The institute did not answer: {e}") from e
        except control.ControlError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/institutes/{inst_id}/admins")
    async def inst_admins(inst_id: int) -> dict:
        return await via(control.admins, inst_or_404(inst_id))

    @app.put("/api/institutes/{inst_id}/admin-password")
    async def inst_admin_password(inst_id: int, body: AdminPasswordIn) -> dict:
        inst = inst_or_404(inst_id)
        if body.password != body.password2:
            raise HTTPException(422, "The two passwords are not the same.")
        try:
            control.check_code(db, cfg.totp_secret, body.code)
        except control.ControlError as e:
            raise HTTPException(422, str(e)) from e
        return await via(control.set_admin_password, db, inst, username=body.username, password=body.password,
                         end_sessions=body.end_sessions, reset_two_step=body.reset_two_step)

    @app.post("/api/institutes/{inst_id}/admin-two-step-reset")
    async def inst_admin_two_step_reset(inst_id: int, body: TwoStepResetIn) -> dict:
        inst = inst_or_404(inst_id)
        try:
            control.check_code(db, cfg.totp_secret, body.code)
        except control.ControlError as e:
            raise HTTPException(422, str(e)) from e
        return await via(control.reset_admin_two_step, db, inst, username=body.username)

    @app.get("/api/institutes/{inst_id}/activity")
    async def inst_activity(inst_id: int) -> dict:
        return await via(control.activity, inst_or_404(inst_id))

    @app.get("/api/institutes/{inst_id}/messages")
    async def inst_messages(inst_id: int) -> dict:
        return await via(control.messages, inst_or_404(inst_id))

    @app.post("/api/institutes/{inst_id}/messages", status_code=201)
    async def inst_send_message(inst_id: int, body: MessageIn) -> dict:
        return await via(control.send_message, db, inst_or_404(inst_id), body.model_dump())

    @app.delete("/api/institutes/{inst_id}/messages/{message_id}")
    async def inst_remove_message(inst_id: int, message_id: str) -> dict:
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", message_id):
            raise HTTPException(404)
        return await via(control.remove_message, db, inst_or_404(inst_id), message_id)

    @app.get("/api/institutes/{inst_id}/closure")
    async def inst_closure(inst_id: int) -> dict:
        return await via(control.closure, inst_or_404(inst_id))

    @app.put("/api/institutes/{inst_id}/closure")
    async def inst_set_closure(inst_id: int, body: ClosureIn) -> dict:
        return await via(control.set_closure, db, inst_or_404(inst_id), body.model_dump())

    @app.get("/api/institutes/{inst_id}/admission-bot")
    async def inst_admission_bot(inst_id: int) -> dict:
        return await via(control.admission_bot, inst_or_404(inst_id))

    @app.put("/api/institutes/{inst_id}/admission-bot")
    async def inst_set_admission_bot(inst_id: int, body: BotIn) -> dict:
        return await via(control.set_admission_bot, db, inst_or_404(inst_id), body.enabled)

    @app.get("/api/institutes/{inst_id}/designs")
    async def inst_designs(inst_id: int) -> dict:
        return await via(control.designs, inst_or_404(inst_id))

    @app.put("/api/institutes/{inst_id}/designs")
    async def inst_set_design(inst_id: int, body: DesignIn) -> dict:
        return await via(control.set_design, db, inst_or_404(inst_id), body.key, body.value)

    @app.get("/api/institutes/{inst_id}/package")
    async def inst_package(inst_id: int) -> dict:
        return {"package": await control.package(db, inst_or_404(inst_id))}

    @app.post("/api/institutes/{inst_id}/package")
    async def inst_ask_package(inst_id: int) -> dict:
        return await via(control.ask_package, db, inst_or_404(inst_id))

    @app.post("/api/institutes/{inst_id}/package/unlock")
    async def inst_unlock_package(inst_id: int, body: CodeIn) -> dict:
        inst = inst_or_404(inst_id)
        p = await control.package(db, inst)
        if not p or not p.get("ready"):
            raise HTTPException(422, "The package is not ready (or has expired). Prepare it again.")
        try:
            control.check_code(db, cfg.totp_secret, body.code)
        except control.ControlError as e:
            raise HTTPException(422, str(e)) from e
        return {"url": f"/downloads/{control.new_ticket(inst['id'], str(p['id']))}"}

    @app.post("/api/institutes/{inst_id}/server-action")
    async def inst_server_action(inst_id: int, body: ServerActionIn) -> dict:
        inst = inst_or_404(inst_id)
        if body.action in ("off", "restart") and body.confirm != inst["slug"]:
            raise HTTPException(422, f"Type {inst['slug']} to confirm.")
        try:
            rid = control.server_action(db, inst, body.action)
        except control.ControlError as e:
            raise HTTPException(422, str(e)) from e
        return {"id": rid, "note": "Asked. The server does it within a minute."}

    @app.get("/api/institutes/{inst_id}/logs")
    async def inst_logs(inst_id: int) -> dict:
        return control.logs(inst_or_404(inst_id))

    @app.get("/api/server")
    async def server_state() -> dict:
        from console import trends

        return {**control.server(db), "requests": updates.requests_list()[:10] if updates.folder().is_dir() else [], "disk_trend": trends.disk(db)}

    # ------------------------------------------------------------------ API: documents (invoices, quotations, receipts)
    def doc_or(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except billing.BillingError as e:
            raise HTTPException(422, str(e)) from e

    @app.get("/api/documents")
    async def doc_list(kind: str | None = None, q: str | None = None) -> dict:
        items = documents.listing(db, kind, q)
        return {"items": items, "currency": billing.company(db)["currency"], "kinds": documents.KINDS,
                "methods": [{"key": k, "label": v} for k, v in documents.METHODS.items()], "has_logo": bool(db.get("company_logo"))}

    @app.get("/api/documents/{doc_id}")
    async def doc_get(doc_id: int) -> dict:
        d = documents.get(db, doc_id)
        if d is None:
            raise HTTPException(404)
        return d

    @app.post("/api/documents", status_code=201)
    async def doc_create(body: DocumentIn) -> dict:
        b = body.model_dump(mode="json")
        return doc_or(documents.create, db, b, save_cust=body.save_customer)

    @app.put("/api/documents/{doc_id}")
    async def doc_update(doc_id: int, body: DocumentIn) -> dict:
        return doc_or(documents.update, db, doc_id, body.model_dump(mode="json"), save_cust=body.save_customer)

    @app.post("/api/documents/{doc_id}/cancel")
    async def doc_cancel(doc_id: int, body: CancelIn) -> dict:
        return doc_or(documents.cancel, db, doc_id, body.reason)

    @app.post("/api/documents/{doc_id}/duplicate", status_code=201)
    async def doc_duplicate(doc_id: int) -> dict:
        return doc_or(documents.duplicate, db, doc_id)

    @app.post("/api/documents/{doc_id}/invoice", status_code=201)
    async def doc_to_invoice(doc_id: int) -> dict:
        return doc_or(documents.to_invoice, db, doc_id)

    @app.post("/api/documents/{doc_id}/payment")
    async def doc_payment(doc_id: int, body: DocPaymentIn) -> dict:
        return doc_or(documents.record_payment, db, doc_id, amount=body.amount, received_on=body.received_on, method=body.method,
                      reference=body.reference, make_receipt=body.make_receipt)

    @app.get("/api/customers")
    async def cust_list(q: str | None = None) -> dict:
        return {"items": documents.customers(db, q)}

    @app.put("/api/customers/{cid}")
    async def cust_save(cid: int, body: CustomerIn) -> dict:
        return {"id": doc_or(documents.save_customer, db, body.model_dump(), cid)}

    @app.delete("/api/customers/{cid}")
    async def cust_delete(cid: int) -> dict:
        documents.delete_customer(db, cid)
        return {"ok": True}

    @app.put("/api/billing/logo")
    async def logo(body: LogoIn) -> dict:
        doc_or(documents.set_logo, db, body.data_url)
        db.log("billing.logo", "logo changed" if body.data_url else "logo removed")
        for inst in db.all("SELECT * FROM institutes"):
            await service.push_billing(db, inst)
        return {"has_logo": bool(body.data_url)}

    # ------------------------------------------------------------------ API: plans
    @app.get("/api/plans")
    async def plans(kind: str = schools.LMS) -> dict:
        kind = schools.SCHOOL if kind == schools.SCHOOL else schools.LMS
        rows = [r for r in db.all("SELECT * FROM plans ORDER BY position, name") if schools.kind_of(r) == kind]
        used = {r["plan_code"]: r["n"] for r in db.all("SELECT plan_code, count(*) AS n FROM institutes GROUP BY plan_code")}
        for r in rows:
            r["modules"] = json.loads(r["modules"])
            r["institutes"] = used.get(r["code"], 0)
        return {"plans": rows, "modules": service.module_list(kind), "kind": kind}


    @app.put("/api/plans/{code}")
    async def save_plan(code: str, body: PlanIn) -> dict:
        if body.code != code:
            raise HTTPException(422, "The code cannot be changed.")
        have = db.one("SELECT kind FROM plans WHERE code = ?", code)
        if have is not None and schools.kind_of(have) != body.kind:
            raise HTTPException(422, f"The code {code} is already used by " + ("a school plan." if schools.kind_of(have) == schools.SCHOOL else "an LMS plan."))
        mods = sorted({m for m in body.modules if m in service.catalog(body.kind)})
        db.run("""INSERT INTO plans (code, name, modules, price_note, position, kind) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(code) DO UPDATE SET
                  name = excluded.name, modules = excluded.modules, price_note = excluded.price_note, position = excluded.position""",
               code, body.name, json.dumps(mods), body.price_note, body.position, body.kind)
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
