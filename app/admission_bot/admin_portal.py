"""Admission bot -> the admission portal, the institute's side: its setup, an application's documents and payments
(confirm or not, with an email to the applicant), campus visits, live chat replies, and campaign links with QR codes.
Needs the "Admission bot" right, like the rest of the bot's admin page.
"""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.admission_bot import applicant, service
from app.admission_bot import portal as P
from app.admission_bot.admin_router import MANAGE, _audit, _when, router
from app.admission_bot.models import (VISIT_STATUSES, BotApplication, BotConversation, BotDocument, BotFormField, BotMessage, BotPayment,
                                      BotVisit)
from app.auth.schemas import CurrentUser
from app.core.database import get_db
from app.core.exceptions import ResourceNotFoundError as NotFoundError, ValidationAppError

HM = r"^([01]\d|2[0-3]):[0-5]\d$"


class AccountIn(BaseModel):
    number: str = Field(default="", max_length=40)
    title: str = Field(default="", max_length=80)


class BankIn(BaseModel):
    bank: str = Field(default="", max_length=80)
    title: str = Field(default="", max_length=80)
    account: str = Field(default="", max_length=40)
    iban: str = Field(default="", max_length=40)


class AccountsIn(BaseModel):
    jazzcash: AccountIn = AccountIn()
    easypaisa: AccountIn = AccountIn()
    bank: BankIn = BankIn()


class RuleIn(BaseModel):
    min_matric: float = Field(default=0, ge=0, le=100)
    min_inter: float = Field(default=0, ge=0, le=100)
    w_matric: float = Field(default=0, ge=0, le=100)
    w_inter: float = Field(default=100, ge=0, le=100)
    w_test: float = Field(default=0, ge=0, le=100)
    subjects: str = Field(default="", max_length=120)
    fee: int | None = Field(default=None, ge=0, le=10_000_000)


class ScholarshipsIn(BaseModel):
    merit: list[tuple[float, float]] = Field(default_factory=list, max_length=10)
    hafiz: float = Field(default=0, ge=0, le=100)
    sibling: float = Field(default=0, ge=0, le=100)
    employee: float = Field(default=0, ge=0, le=100)
    need_note: str = Field(default="", max_length=300)
    applies_to: Literal["tuition", "total"] = "tuition"
    combine: Literal["largest", "add"] = "largest"


class DocIn(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,29}$")
    label: str = Field(min_length=2, max_length=80)
    required: bool = True


class LiveIn(BaseModel):
    on: bool = False
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5], max_length=7)
    from_: str = Field(default="09:00", alias="from", pattern=HM)
    to: str = Field(default="16:00", pattern=HM)

    model_config = {"populate_by_name": True}


class VisitsIn(BaseModel):
    on: bool = False
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5], max_length=7)
    times: list[str] = Field(default_factory=lambda: ["10:00", "12:00"], max_length=12)
    per_slot: int = Field(default=5, ge=1, le=200)
    ahead: int = Field(default=14, ge=1, le=60)


class CampaignIn(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,38}$")
    name: str = Field(min_length=2, max_length=60)


class PortalIn(BaseModel):
    on: bool = False
    deadline: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    fee: int = Field(default=0, ge=0, le=10_000_000)
    accounts: AccountsIn = AccountsIn()
    programs: dict[str, RuleIn] = Field(default_factory=dict)
    scholarships: ScholarshipsIn = ScholarshipsIn()
    documents: list[DocIn] = Field(default_factory=list, max_length=15)
    live: LiveIn = LiveIn()
    visits: VisitsIn = VisitsIn()
    campaigns: list[CampaignIn] = Field(default_factory=list, max_length=30)


def _public(path: str) -> str:
    from app.core.config import settings

    return (settings.public_url or "").rstrip("/") + path


@router.get("/portal")
async def get_portal(db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    from app.notifications.email_service import load_config

    s = await service.get_settings(db)
    progs = await service.program_rows(db, s)
    cfg = await load_config(db)
    su = applicant.setup_of(s)
    return {"portal": su, "programs": [{"id": str(p.id), "label": service._program_label(p)} for p in progs],
            "email_ready": bool(cfg.ready), "link": _public("/admissions-chat"),
            "embed": f'<script src="{_public("/static/js/admission-embed.js")}" async></script>', "hours": P.hours_text(su["live"])}


@router.put("/portal")
async def put_portal(body: PortalIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    from app.notifications.email_service import load_config

    s = await service.get_settings(db)
    data = body.model_dump(by_alias=True)
    if body.on and not (await load_config(db, fresh=True)).ready:
        raise ValidationAppError("Set up email first (Settings → Email): the admission portal emails every applicant a code and every update.")
    keys = [d["key"] for d in data["documents"]]
    if len(set(keys)) != len(keys):
        raise ValidationAppError("Two documents have the same key.")
    slugs = [c["slug"] for c in data["campaigns"]]
    if len(set(slugs)) != len(slugs) or "website" in slugs:
        raise ValidationAppError("Each campaign needs its own short name (and \"website\" is kept for the embedded chat).")
    for d in data["live"]["days"] + data["visits"]["days"]:
        if not 0 <= int(d) <= 6:
            raise ValidationAppError("Days are Monday (0) to Sunday (6).")
    import re as _re

    if any(not _re.fullmatch(HM, t) for t in data["visits"]["times"]):
        raise ValidationAppError("Visit times look like 10:00 or 14:30.")
    for pid, r in data["programs"].items():
        if r["w_matric"] + r["w_inter"] + r["w_test"] not in (0, 100):
            raise ValidationAppError("For each program, the Matric, Inter and test weights must add up to 100%.")
    s.admission = data
    s.updated_by = user.id
    added = await service.ensure_portal_items(db) if body.on else 0
    await db.flush()
    await _audit(db, user, "portal_saved", s.id, {"on": body.on, "menu_items_added": added})
    return await get_portal(db, user)


# ------------------------------------------------------------------ one application: documents and payments
@router.get("/applications/{app_id}/detail")
async def application_detail(app_id: uuid.UUID, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    a = await db.get(BotApplication, app_id)
    if a is None:
        raise NotFoundError("That application no longer exists.")
    docs = (await db.execute(select(BotDocument).where(BotDocument.application_id == a.id).order_by(BotDocument.created_at))).scalars().all()
    pays = (await db.execute(select(BotPayment).where(BotPayment.application_id == a.id).order_by(BotPayment.created_at))).scalars().all()
    labels = {f.key: f.label for f in (await db.execute(select(BotFormField))).scalars()}
    return {"id": str(a.id), "ref": a.ref, "name": a.name, "email": a.email, "email_verified": a.email_verified, "cnic": a.cnic, "phone": a.phone,
            "program": a.program, "status": a.status, "notes": a.notes, "source": a.source, "fee_due": a.fee_due, "payment_status": a.payment_status,
            "merit": a.merit, "receipt": applicant.receipt_url(a), "created_at": _when(a.created_at),
            "answers": [{"label": labels.get(k, k.replace("_", " ").capitalize()), "value": v} for k, v in (a.answers or {}).items()],
            "documents": [{"id": str(d.id), "kind": d.kind, "label": d.label, "filename": d.filename, "type": d.content_type, "size": d.size,
                           "status": d.status, "note": d.note, "created_at": _when(d.created_at),
                           "url": f"/api/v1/admission-bot/admin/documents/{d.id}/file"} for d in docs],
            "payments": [{"id": str(p.id), "amount": p.amount, "method": p.method, "txn_id": p.txn_id, "status": p.status, "note": p.note,
                          "created_at": _when(p.created_at), "decided_at": _when(p.decided_at),
                          "screenshot": f"/api/v1/admission-bot/admin/payments/{p.id}/screenshot" if p.screenshot_key else ""} for p in pays]}


def _file(key: str, name: str, ctype: str) -> FileResponse:
    from app.core.storage import get_file_path

    path = get_file_path(key)
    if path is None:
        raise NotFoundError("The file is missing.")
    return FileResponse(path, media_type=ctype, filename=name, content_disposition_type="inline", headers={"Cache-Control": "private, no-store"})


@router.get("/documents/{doc_id}/file", response_class=FileResponse)
async def document_file(doc_id: uuid.UUID, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> FileResponse:
    d = await db.get(BotDocument, doc_id)
    if d is None:
        raise NotFoundError("That document no longer exists.")
    return _file(d.storage_key, d.filename, d.content_type)


@router.get("/payments/{pay_id}/screenshot", response_class=FileResponse)
async def payment_shot(pay_id: uuid.UUID, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> FileResponse:
    p = await db.get(BotPayment, pay_id)
    if p is None or not p.screenshot_key:
        raise NotFoundError("No screenshot.")
    return _file(p.screenshot_key, p.screenshot_name or "payment", p.screenshot_type or "image/png")


class DecisionIn(BaseModel):
    status: str = Field(max_length=12)
    note: str = Field(default="", max_length=500)


@router.patch("/documents/{doc_id}")
async def decide_document(doc_id: uuid.UUID, body: DecisionIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    d = await db.get(BotDocument, doc_id)
    if d is None:
        raise NotFoundError("That document no longer exists.")
    if body.status not in ("PENDING", "ACCEPTED", "REJECTED"):
        raise ValidationAppError("Unknown status.")
    if body.status == "REJECTED" and not body.note.strip():
        raise ValidationAppError("Say why, so the applicant knows what to send (e.g. \"the photo is blurred\").")
    before = d.status
    d.status, d.note, d.decided_by = body.status, body.note.strip(), user.id
    await db.flush()
    if body.status == "REJECTED" and before != "REJECTED":
        a = await db.get(BotApplication, d.application_id)
        if a:
            await applicant.mail_document(db, a, d)
    await _audit(db, user, "document_" + body.status.lower(), d.id, {"kind": d.kind})
    return {"id": str(d.id), "status": d.status, "note": d.note}


@router.patch("/payments/{pay_id}")
async def decide_payment(pay_id: uuid.UUID, body: DecisionIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    p = await db.get(BotPayment, pay_id)
    if p is None:
        raise NotFoundError("That payment no longer exists.")
    if body.status not in ("CONFIRMED", "REJECTED"):
        raise ValidationAppError("Choose Paid or Not paid.")
    if body.status == "REJECTED" and not body.note.strip():
        raise ValidationAppError("Say why, so the applicant can fix it (e.g. \"no payment with this transaction ID\").")
    a = await db.get(BotApplication, p.application_id)
    changed = p.status != body.status
    p.status, p.note, p.decided_by, p.decided_at = body.status, body.note.strip(), user.id, datetime.now(timezone.utc)
    if a:
        a.payment_status = "PAID" if body.status == "CONFIRMED" else "REJECTED"
    await db.flush()
    if changed and a:
        await applicant.mail_payment(db, a, p, body.status)
    await _audit(db, user, "payment_" + body.status.lower(), p.id, {"ref": a.ref if a else "", "txn": p.txn_id, "amount": p.amount})
    return {"id": str(p.id), "status": p.status, "payment_status": a.payment_status if a else ""}


# ------------------------------------------------------------------ campus visits
@router.get("/visits")
async def visits(when: Literal["upcoming", "past"] = "upcoming", db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    from app.core.clock import institute_now

    today = institute_now().date()
    stmt = select(BotVisit)
    stmt = stmt.where(BotVisit.day >= today).order_by(BotVisit.day, BotVisit.time) if when == "upcoming" else \
        stmt.where(BotVisit.day < today).order_by(BotVisit.day.desc(), BotVisit.time).limit(300)
    rows = (await db.execute(stmt)).scalars().all()
    return {"visits": [{"id": str(v.id), "name": v.name, "phone": v.phone, "email": v.email, "day": v.day.isoformat(), "time": v.time,
                        "label": f"{v.day.strftime('%a %d %b')}, {P.nice_time(v.time)}", "status": v.status, "notes": v.notes, "source": v.source}
                       for v in rows], "statuses": list(VISIT_STATUSES),
            "today": sum(1 for v in rows if v.day == today and v.status == "BOOKED")}


class VisitIn(BaseModel):
    status: str | None = Field(default=None, max_length=12)
    notes: str | None = Field(default=None, max_length=2000)


@router.patch("/visits/{visit_id}")
async def update_visit(visit_id: uuid.UUID, body: VisitIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    v = await db.get(BotVisit, visit_id)
    if v is None:
        raise NotFoundError("That visit no longer exists.")
    if body.status is not None:
        if body.status not in VISIT_STATUSES:
            raise ValidationAppError("Unknown status.")
        v.status = body.status
    if body.notes is not None:
        v.notes = body.notes.strip()
    v.updated_by = user.id
    await db.flush()
    return {"id": str(v.id), "status": v.status, "notes": v.notes}


# ------------------------------------------------------------------ live chat
def _who(conv: BotConversation) -> str:
    return ((conv.state or {}).get("name") or "Visitor").split(" ")[0]


@router.get("/live")
async def live_list(db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    cut = datetime.now(timezone.utc) - timedelta(hours=6)
    rows = (await db.execute(select(BotConversation).where(BotConversation.live.in_(("WAITING", "ACTIVE", "ENDED")), BotConversation.live_at >= cut)
                             .order_by(BotConversation.live_at.desc()).limit(50))).scalars().all()
    out = []
    for c in rows:
        last = (await db.execute(select(BotMessage).where(BotMessage.conversation_id == c.id).order_by(BotMessage.id.desc()).limit(1))).scalar_one_or_none()
        out.append({"id": str(c.id), "who": _who(c), "live": c.live, "since": applicant.ago(c.live_at), "channel": c.channel, "source": c.source,
                    "last": (last.text[:120] if last else ""), "waiting": c.live == "WAITING"})
    return {"chats": out, "waiting": sum(1 for c in out if c["waiting"])}


@router.get("/live/{conv_id}")
async def live_messages(conv_id: uuid.UUID, after: int = Query(0, ge=0), db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    c = await db.get(BotConversation, conv_id)
    if c is None:
        raise NotFoundError("That chat has ended.")
    rows = (await db.execute(select(BotMessage).where(BotMessage.conversation_id == c.id, BotMessage.id > after).order_by(BotMessage.id).limit(300))).scalars().all()
    return {"id": str(c.id), "who": _who(c), "live": c.live,
            "messages": [{"id": m.id, "from": "staff" if m.staff_id else "bot" if m.from_bot else "visitor", "text": m.text, "at": _when(m.created_at)}
                         for m in rows]}


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@router.post("/live/{conv_id}")
async def live_reply(conv_id: uuid.UUID, body: ReplyIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    c = await db.get(BotConversation, conv_id)
    if c is None or c.live not in ("WAITING", "ACTIVE"):
        raise ValidationAppError("This chat has ended.")
    now = datetime.now(timezone.utc)
    m = BotMessage(conversation_id=c.id, from_bot=True, text=body.text.strip(), created_at=now, staff_id=user.id)
    db.add(m)
    c.live, c.live_at, c.last_at = "ACTIVE", now, now
    await db.flush()
    return {"id": m.id, "live": c.live}


@router.post("/live/{conv_id}/end")
async def live_end(conv_id: uuid.UUID, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    c = await db.get(BotConversation, conv_id)
    if c is None:
        raise NotFoundError("That chat has ended.")
    now = datetime.now(timezone.utc)
    if c.live in ("WAITING", "ACTIVE"):
        db.add(BotMessage(conversation_id=c.id, from_bot=True, text="The admission officer has ended the chat. Thank you! Type “menu” to see "
                          "what else I can help with.", created_at=now, staff_id=user.id))
    c.live, c.live_at = "ENDED", now
    await db.flush()
    return {"id": str(c.id), "live": c.live}


# ------------------------------------------------------------------ campaigns
@router.get("/campaigns")
async def campaigns(db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    s = await service.get_settings(db)
    su = applicant.setup_of(s)
    chats = dict((await db.execute(select(BotConversation.source, func.count()).group_by(BotConversation.source))).all())
    apps = dict((await db.execute(select(BotApplication.source, func.count()).group_by(BotApplication.source))).all())
    admitted = dict((await db.execute(select(BotApplication.source, func.count()).where(BotApplication.status == "ADMITTED")
                                      .group_by(BotApplication.source))).all())
    vis = dict((await db.execute(select(BotVisit.source, func.count()).group_by(BotVisit.source))).all())
    rows = [{"slug": c["slug"], "name": c["name"], "link": _public(f"/admissions-chat?src={c['slug']}"),
             "qr": f"/api/v1/admission-bot/admin/campaigns/{c['slug']}/qr.png"} for c in su.get("campaigns") or []]
    rows.append({"slug": "website", "name": "Your website (embedded chat)", "link": "", "qr": ""})
    rows.append({"slug": "", "name": "Sign-in page and the plain link", "link": _public("/admissions-chat"), "qr": ""})
    for r in rows:
        r.update(chats=chats.get(r["slug"], 0), applications=apps.get(r["slug"], 0), admitted=admitted.get(r["slug"], 0), visits=vis.get(r["slug"], 0))
    return {"campaigns": rows}


@router.get("/campaigns/{slug}/qr.png", response_class=Response)
async def campaign_qr(slug: str, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> Response:
    import segno

    s = await service.get_settings(db)
    if not any(c.get("slug") == slug for c in applicant.setup_of(s).get("campaigns") or []):
        raise NotFoundError("No such campaign.")
    buf = io.BytesIO()
    segno.make(_public(f"/admissions-chat?src={slug}"), error="m").save(buf, kind="png", scale=12, border=2)
    return Response(content=buf.getvalue(), media_type="image/png", headers={"Content-Disposition": f'attachment; filename="admissions-qr-{slug}.png"'})
