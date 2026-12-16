"""Admission bot, the institute's side (Settings -> Admission bot): what the bot says, the application form, its look,
and the applications, call-backs, unanswered questions and chats it collects. Needs the "Admission bot" right.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.admission_bot import engine, service
from app.admission_bot.models import (APPLICATION_STATUSES, CALLBACK_STATUSES, ITEM_KINDS, THEMES, BotApplication, BotCallback,
                                      BotConversation, BotFormField, BotMenuItem, BotMessage, BotUnanswered)
from app.auth.permissions import Permissions
from app.auth.schemas import CurrentUser
from app.core.database import get_db
from app.core.dependencies import require_permission
from app.core.exceptions import ResourceNotFoundError as NotFoundError, ValidationAppError

router = APIRouter(prefix="/admission-bot/admin", tags=["admission bot (institute)"])
MANAGE = require_permission(Permissions.ADMISSION_BOT_MANAGE)
LOCKED_FIELDS = ("name", "phone")                  # every application needs a name and a number to call


async def _audit(db, user: CurrentUser, action: str, entity_id=None, meta: dict | None = None) -> None:
    from app.audit.service import AuditService

    await AuditService(db).log(actor_user_id=user.id, action="admission_bot." + action, entity_type="admission_bot",
                               entity_id=entity_id, metadata=meta or None)


def _when(dt) -> str | None:
    return dt.isoformat() if dt else None


# ------------------------------------------------------------------ settings
class SettingsIn(BaseModel):
    enabled: bool | None = None
    show_on_signin: bool | None = None
    public_link: bool | None = None
    bot_name: str | None = Field(default=None, min_length=2, max_length=60)
    greeting: str | None = Field(default=None, max_length=600)
    theme: Literal["classic", "whatsapp", "minimal", "dark"] | None = None
    view: Literal["whatsapp", "easy", "cards", "classic"] | None = None             # how the chat window looks first
    accent: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    launcher_text: str | None = Field(default=None, max_length=40)
    office_phone: str | None = Field(default=None, max_length=40)
    whatsapp: str | None = Field(default=None, max_length=30)      # "Continue on WhatsApp" opens this number; "" = no button
    after_submit: str | None = Field(default=None, max_length=600)
    public_program_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)
    public_fee_structure_ids: list[uuid.UUID] | None = Field(default=None, max_length=200)
    programs_mode: Literal["all", "chosen"] | None = None
    fees_mode: Literal["latest", "chosen", "none"] | None = None


async def _settings_out(db) -> dict:
    from app.fees.models import FeeStructure
    from app.programs.models import Program

    s = await service.get_settings(db)
    progs = (await db.execute(select(Program).where(Program.is_active.is_(True)).order_by(Program.name))).scalars().all()
    fees = (await db.execute(select(FeeStructure).order_by(FeeStructure.created_at.desc()).limit(300))).scalars().all()
    pub_p, pub_f = {str(x) for x in s.public_program_ids or []}, {str(x) for x in s.public_fee_structure_ids or []}
    shown_fees = {str(f.id) for f in await service.fee_rows(db, s)}
    look = s.look or {}
    items = (await db.execute(select(BotMenuItem).where(BotMenuItem.kind == "text").order_by(BotMenuItem.position))).scalars().all()
    return {
        "owner_enabled": s.owner_enabled, "enabled": s.enabled, "live": service.is_live(s),
        "show_on_signin": s.show_on_signin, "public_link": s.public_link, "ai_enabled": s.ai_enabled,
        "bot_name": s.bot_name, "greeting": s.greeting, "theme": s.theme, "themes": list(THEMES),
        "accent": look.get("accent") or "#1d4ed8", "launcher_text": look.get("launcher_text") or "Questions about admission?",
        "office_phone": s.office_phone, "after_submit": s.after_submit,
        "view": look.get("view") if look.get("view") in service.VIEWS else "whatsapp",
        "whatsapp": service.whatsapp_shown(look.get("whatsapp") or ""),
        "programs": [{"id": str(p.id), "name": p.name, "years": p.duration_years, "public": str(p.id) in pub_p} for p in progs],
        "fee_structures": [{"id": str(f.id), "name": f.name, "term": f.term_label, "amount": float(f.total_amount),
                            "instalments": f.installment_count, "public": str(f.id) in pub_f, "shown": str(f.id) in shown_fees} for f in fees],
        "programs_mode": service.programs_mode(s), "fees_mode": service.fees_mode(s),
        "blanks": [{"title": i.title, "blanks": b} for i in items if i.is_active and (b := service.blanks((i.answer or "").replace("[phone]", s.office_phone or "[phone]")))],
        "default_greeting": f"Assalam-o-Alaikum! Welcome to {service._institute()} admissions. How can I help you today?",
    }


@router.get("/settings")
async def get_settings(db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    return await _settings_out(db)


@router.put("/settings")
async def put_settings(body: SettingsIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    s = await service.get_settings(db)
    changed = body.model_dump(exclude_none=True)
    for k in ("enabled", "show_on_signin", "public_link", "bot_name", "theme", "office_phone"):
        if k in changed:
            setattr(s, k, changed[k].strip() if isinstance(changed[k], str) else changed[k])
    for k in ("greeting", "after_submit"):
        if k in changed:
            setattr(s, k, changed[k].strip())
    if "public_program_ids" in changed:
        s.public_program_ids = [str(x) for x in body.public_program_ids or []]
    if "public_fee_structure_ids" in changed:
        s.public_fee_structure_ids = [str(x) for x in body.public_fee_structure_ids or []]
    look = dict(s.look or {})
    if "whatsapp" in changed:
        wa = service.whatsapp_digits(changed["whatsapp"])
        if changed["whatsapp"].strip() and not wa:
            raise ValidationAppError("Please write the WhatsApp number like 0300-1234567 or +92 300 1234567.")
        look["whatsapp"] = wa
    for k in ("accent", "launcher_text", "programs_mode", "fees_mode", "view"):
        if k in changed:
            look[k] = changed[k].strip()
    s.look = look
    s.updated_by = user.id
    await db.flush()
    await _audit(db, user, "settings_changed", s.id, {"fields": sorted(changed)})
    return await _settings_out(db)


# ------------------------------------------------------------------ menu
class ItemIn(BaseModel):
    kind: Literal["text", "programs", "fees", "apply", "ai", "callback", "link", "merit", "calculator", "status", "visit", "human"] = "text"
    title: str = Field(min_length=2, max_length=120)
    answer: str = Field(default="", max_length=4000)
    url: str = Field(default="", max_length=500)
    is_active: bool = True


class OrderIn(BaseModel):
    ids: list[uuid.UUID] = Field(max_length=100)


def _item_out(i: BotMenuItem) -> dict:
    return {"id": str(i.id), "kind": i.kind, "title": i.title, "answer": i.answer, "url": (i.extra or {}).get("url", ""),
            "is_active": i.is_active, "position": i.position}


def _check_item(body: ItemIn) -> None:
    if body.kind not in ITEM_KINDS:
        raise ValidationAppError("Unknown kind of answer.")
    if body.kind == "link" and not re.match(r"^(https?://|/)", body.url or ""):
        raise ValidationAppError("A link needs an address starting with https:// (or a page of this portal starting with /).")


@router.get("/menu")
async def menu(db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    await service.get_settings(db)
    rows = (await db.execute(select(BotMenuItem).order_by(BotMenuItem.position, BotMenuItem.created_at))).scalars().all()
    return {"items": [_item_out(i) for i in rows], "kinds": list(ITEM_KINDS)}


@router.post("/menu", status_code=201)
async def add_item(body: ItemIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    _check_item(body)
    last = (await db.execute(select(func.max(BotMenuItem.position)))).scalar() or 0
    it = BotMenuItem(position=last + 1, kind=body.kind, title=body.title.strip(), answer=body.answer.strip(), is_active=body.is_active,
                     extra={"url": body.url.strip()} if body.url else {})
    db.add(it)
    await db.flush()
    await _audit(db, user, "menu_added", it.id, {"title": it.title})
    return _item_out(it)


@router.put("/menu/order")
async def order_items(body: OrderIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    rows = {r.id: r for r in (await db.execute(select(BotMenuItem))).scalars()}
    for n, i in enumerate(body.ids):
        if i in rows:
            rows[i].position = n
    await db.flush()
    return await menu(db, user)


@router.put("/menu/{item_id}")
async def edit_item(item_id: uuid.UUID, body: ItemIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    _check_item(body)
    it = await db.get(BotMenuItem, item_id)
    if it is None:
        raise NotFoundError("That menu question no longer exists.")
    it.kind, it.title, it.answer, it.is_active = body.kind, body.title.strip(), body.answer.strip(), body.is_active
    it.extra = {**(it.extra or {}), "url": body.url.strip()}
    await db.flush()
    await _audit(db, user, "menu_changed", it.id, {"title": it.title})
    return _item_out(it)


@router.delete("/menu/{item_id}", status_code=204)
async def delete_item(item_id: uuid.UUID, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> None:
    it = await db.get(BotMenuItem, item_id)
    if it is not None:
        await _audit(db, user, "menu_deleted", it.id, {"title": it.title})
        await db.delete(it)
        await db.flush()


# ------------------------------------------------------------------ application form
class FieldIn(BaseModel):
    label: str = Field(min_length=2, max_length=80)
    prompt: str = Field(min_length=3, max_length=300)
    type: Literal["text", "phone", "cnic", "email", "marks", "program", "choice", "number"] = "text"
    rule: Literal["required", "optional", "off"] = "required"
    choices: list[str] = Field(default_factory=list, max_length=20)


def _field_out(f: BotFormField) -> dict:
    return {"id": str(f.id), "key": f.key, "label": f.label, "prompt": f.prompt, "type": f.type, "rule": f.rule,
            "choices": list(f.choices or []), "locked": f.key in LOCKED_FIELDS,
            "custom": f.key not in {k for k, *_ in service.STARTER_FIELDS}}


def _clean_choices(body: FieldIn) -> list[str]:
    out = [c.strip()[:80] for c in body.choices if c and c.strip()]
    if body.type == "choice" and len(out) == 1:
        raise ValidationAppError("A question with choices needs at least two (or none, for the usual qualification list).")
    return out


@router.get("/form")
async def form(db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    await service.get_settings(db)
    rows = (await db.execute(select(BotFormField).order_by(BotFormField.position, BotFormField.created_at))).scalars().all()
    return {"fields": [_field_out(f) for f in rows], "default_choices": list(engine.QUALIFICATIONS)}


@router.post("/form", status_code=201)
async def add_field(body: FieldIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    base = re.sub(r"[^a-z0-9]+", "_", body.label.lower()).strip("_")[:30] or "question"
    key, n = base, 1
    while (await db.execute(select(BotFormField.id).where(BotFormField.key == key))).first():
        n += 1
        key = f"{base}_{n}"
    last = (await db.execute(select(func.max(BotFormField.position)))).scalar() or 0
    f = BotFormField(position=last + 1, key=key, label=body.label.strip(), prompt=body.prompt.strip(), type=body.type, rule=body.rule,
                     choices=_clean_choices(body))
    db.add(f)
    await db.flush()
    await _audit(db, user, "form_added", f.id, {"label": f.label})
    return _field_out(f)


@router.put("/form/order")
async def order_fields(body: OrderIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    rows = {r.id: r for r in (await db.execute(select(BotFormField))).scalars()}
    for n, i in enumerate(body.ids):
        if i in rows:
            rows[i].position = n
    await db.flush()
    return await form(db, user)


@router.put("/form/{field_id}")
async def edit_field(field_id: uuid.UUID, body: FieldIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    f = await db.get(BotFormField, field_id)
    if f is None:
        raise NotFoundError("That question no longer exists.")
    if f.key in LOCKED_FIELDS and body.rule != "required":
        raise ValidationAppError(f"“{f.label}” is always asked: the office needs a name and a number to call back.")
    f.label, f.prompt, f.type, f.rule, f.choices = body.label.strip(), body.prompt.strip(), body.type, body.rule, _clean_choices(body)
    if f.key == "phone":
        f.type = "phone"
    await db.flush()
    await _audit(db, user, "form_changed", f.id, {"label": f.label, "rule": f.rule})
    return _field_out(f)


@router.delete("/form/{field_id}", status_code=204)
async def delete_field(field_id: uuid.UUID, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> None:
    f = await db.get(BotFormField, field_id)
    if f is None:
        return
    if not _field_out(f)["custom"]:
        raise ValidationAppError("This is one of the standard questions: set it to Off instead of deleting it.")
    await _audit(db, user, "form_deleted", f.id, {"label": f.label})
    await db.delete(f)
    await db.flush()


# ------------------------------------------------------------------ applications and call-backs
class StatusIn(BaseModel):
    status: str | None = Field(default=None, max_length=20)
    notes: str | None = Field(default=None, max_length=2000)


def _app_out(a: BotApplication, labels: dict[str, str]) -> dict:
    answers = [{"label": labels.get(k, k.replace("_", " ").capitalize()), "value": v} for k, v in (a.answers or {}).items()]
    return {"id": str(a.id), "ref": a.ref, "name": a.name, "phone": a.phone, "program": a.program, "status": a.status, "notes": a.notes,
            "channel": a.channel, "created_at": _when(a.created_at), "answers": answers, "email": a.email, "cnic": a.cnic, "source": a.source,
            "fee_due": a.fee_due, "payment_status": a.payment_status}


@router.get("/applications")
async def applications(status: str | None = Query(default=None, max_length=20), q: str | None = Query(default=None, max_length=80),
                       pay: str | None = Query(default=None, max_length=12), db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    stmt = select(BotApplication).order_by(BotApplication.created_at.desc()).limit(500)
    if status:
        stmt = stmt.where(BotApplication.status == status)
    if pay:
        stmt = stmt.where(BotApplication.payment_status == pay)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(BotApplication.name.ilike(like), BotApplication.phone.ilike(like), BotApplication.ref.ilike(like),
                              BotApplication.program.ilike(like), BotApplication.email.ilike(like), BotApplication.cnic.ilike(like)))
    labels = {f.key: f.label for f in (await db.execute(select(BotFormField))).scalars()}
    counts = dict((await db.execute(select(BotApplication.status, func.count()).group_by(BotApplication.status))).all())
    to_confirm = (await db.execute(select(func.count()).select_from(BotApplication).where(BotApplication.payment_status == "SUBMITTED"))).scalar()
    return {"applications": [_app_out(a, labels) for a in (await db.execute(stmt)).scalars()], "statuses": list(APPLICATION_STATUSES),
            "counts": counts, "to_confirm": to_confirm}


@router.patch("/applications/{app_id}")
async def update_application(app_id: uuid.UUID, body: StatusIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    a = await db.get(BotApplication, app_id)
    if a is None:
        raise NotFoundError("That application no longer exists.")
    before = a.status
    if body.status is not None:
        if body.status not in APPLICATION_STATUSES:
            raise ValidationAppError("Unknown status.")
        a.status = body.status
    if body.notes is not None:
        a.notes = body.notes.strip()
    a.updated_by = user.id
    await db.flush()
    await _audit(db, user, "application_updated", a.id, {"ref": a.ref, "from": before, "to": a.status})
    if a.status != before and a.email:
        from app.admission_bot import applicant

        await applicant.mail_status(db, a)
    labels = {f.key: f.label for f in (await db.execute(select(BotFormField))).scalars()}
    return _app_out(a, labels)


@router.get("/callbacks")
async def callbacks(status: str | None = Query(default=None, max_length=20), db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    stmt = select(BotCallback).order_by(BotCallback.created_at.desc()).limit(500)
    if status:
        stmt = stmt.where(BotCallback.status == status)
    rows = (await db.execute(stmt)).scalars().all()
    return {"callbacks": [_cb_out(c) for c in rows], "statuses": list(CALLBACK_STATUSES)}


def _cb_out(c: BotCallback) -> dict:
    return {"id": str(c.id), "name": c.name, "phone": c.phone, "program": c.program, "status": c.status, "channel": c.channel,
            "notes": c.notes, "created_at": _when(c.created_at)}


@router.patch("/callbacks/{cb_id}")
async def update_callback(cb_id: uuid.UUID, body: StatusIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    c = await db.get(BotCallback, cb_id)
    if c is None:
        raise NotFoundError("That call-back request no longer exists.")
    if body.status is not None:
        if body.status not in CALLBACK_STATUSES:
            raise ValidationAppError("Unknown status.")
        c.status = body.status
    if body.notes is not None:
        c.notes = body.notes.strip()
    c.updated_by = user.id
    await db.flush()
    await _audit(db, user, "callback_updated", c.id, {"to": c.status})
    return _cb_out(c)


# ------------------------------------------------------------------ Excel exports (the same lists, every column)
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STATUS_WORDS = {"NEW": "New", "CALLED": "Called", "DOCUMENTS": "Documents pending", "INTERVIEW": "Interview / test", "ADMITTED": "Admitted", "NOT_ADMITTED": "Not admitted",
                "WITHDRAWN": "Withdrawn", "CONTACTED": "Contacted", "NOT_INTERESTED": "Not interested"}


def _xlsx(title: str, header: list[str], rows: list[list], filename: str) -> Response:
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in rows:
        # text cells stay text (phone numbers keep their leading 0); openpyxl would store text starting with "=" as a
        # formula, so what a visitor typed never runs in the office's Excel
        ws.append([("'" + v if isinstance(v, str) and v.startswith("=") else v) for v in r])
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(48, max(10, *(len(str(c.value or "")) + 2 for c in col)))
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.number_format = "@"
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return Response(content=buf.getvalue(), media_type=_XLSX, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/applications/export.xlsx", response_class=Response)
async def export_applications(status: str | None = Query(default=None, max_length=20), db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> Response:
    stmt = select(BotApplication).order_by(BotApplication.created_at.desc())
    if status:
        stmt = stmt.where(BotApplication.status == status)
    apps = (await db.execute(stmt)).scalars().all()
    fields = (await db.execute(select(BotFormField).order_by(BotFormField.position, BotFormField.created_at))).scalars().all()
    skip = {"name", "phone", "program", "email", "cnic"}
    extra = [f for f in fields if f.key not in skip]
    known = {f.key for f in fields}
    others = sorted({k for a in apps for k in (a.answers or {}) if k not in known and k not in skip})
    pay_words = {"NONE": "", "DUE": "Not paid", "SUBMITTED": "To confirm", "PAID": "Paid", "REJECTED": "Not confirmed"}
    header = ["Reference", "Received", "Name", "Phone", "Email", "CNIC / B-form", "Program", *[f.label for f in extra],
              *[k.replace("_", " ").capitalize() for k in others], "Status", "Processing fee", "Payment", "Notes", "From", "Campaign"]
    rows = [[a.ref, _local(a.created_at), a.name, a.phone, a.email or (a.answers or {}).get("email", ""), a.cnic or (a.answers or {}).get("cnic", ""),
             a.program, *[str((a.answers or {}).get(f.key, "")) for f in extra], *[str((a.answers or {}).get(k, "")) for k in others],
             STATUS_WORDS.get(a.status, a.status), a.fee_due or "", pay_words.get(a.payment_status, a.payment_status), a.notes,
             "Public link" if a.channel == "link" else "Sign-in page" if a.channel == "web" else a.channel, a.source] for a in apps]
    await _audit(db, user, "applications_exported", None, {"rows": len(rows), "status": status})
    return _xlsx("Applications", header, rows, f"admission-applications-{_now_stamp()}.xlsx")


@router.get("/callbacks/export.xlsx", response_class=Response)
async def export_callbacks(status: str | None = Query(default=None, max_length=20), db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> Response:
    stmt = select(BotCallback).order_by(BotCallback.created_at.desc())
    if status:
        stmt = stmt.where(BotCallback.status == status)
    rows = [[_local(c.created_at), c.name, c.phone, c.program, STATUS_WORDS.get(c.status, c.status), c.notes,
             "Public link" if c.channel == "link" else "Sign-in page" if c.channel == "web" else c.channel] for c in (await db.execute(stmt)).scalars()]
    await _audit(db, user, "callbacks_exported", None, {"rows": len(rows), "status": status})
    return _xlsx("Call-backs", ["Received", "Name", "Phone", "Program", "Status", "Notes", "From"], rows, f"admission-call-backs-{_now_stamp()}.xlsx")


def _now_stamp() -> str:
    from app.core.clock import institute_now

    return institute_now().strftime("%Y-%m-%d")


def _local(dt) -> str:
    """For people: the institute's own clock, e.g. 2026-12-15 20:11."""
    from app.core.clock import _tz

    return dt.astimezone(_tz()).strftime("%Y-%m-%d %H:%M") if dt else ""


# ------------------------------------------------------------------ what it could not answer, and the chats
@router.get("/unanswered")
async def unanswered(db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    rows = (await db.execute(select(BotUnanswered).where(BotUnanswered.resolved.is_(False))
                             .order_by(BotUnanswered.times.desc(), BotUnanswered.updated_at.desc()).limit(300))).scalars().all()
    return {"questions": [{"id": str(u.id), "question": u.question, "times": u.times, "channel": u.channel, "last_at": _when(u.updated_at)} for u in rows]}


@router.delete("/unanswered/{q_id}", status_code=204)
async def resolve_unanswered(q_id: uuid.UUID, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> None:
    u = await db.get(BotUnanswered, q_id)
    if u is not None:
        u.resolved = True
        await db.flush()


@router.get("/chats")
async def chats(db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    rows = (await db.execute(select(BotConversation, func.count(BotMessage.id)).outerjoin(BotMessage, BotMessage.conversation_id == BotConversation.id)
                             .group_by(BotConversation.id).order_by(BotConversation.last_at.desc()).limit(100))).all()
    return {"chats": [{"id": str(c.id), "channel": c.channel, "name": (c.state or {}).get("name") or "", "messages": n,
                       "started_at": _when(c.created_at), "last_at": _when(c.last_at)} for c, n in rows], "kept_days": service.KEEP_MESSAGES.days}


@router.get("/chats/{chat_id}")
async def chat_messages(chat_id: uuid.UUID, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    rows = (await db.execute(select(BotMessage).where(BotMessage.conversation_id == chat_id).order_by(BotMessage.id))).scalars().all()
    return {"messages": [{"from_bot": m.from_bot, "text": m.text, "at": _when(m.created_at)} for m in rows]}


# ------------------------------------------------------------------ try it (nothing is saved)
class TryIn(BaseModel):
    state: dict | None = None
    text: str | None = Field(default=None, max_length=500)
    choice: int | None = Field(default=None, ge=1, le=30)


@router.post("/try")
async def try_it(body: TryIn, db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    """The bot as people will see it, even before it is switched on. Applications and call-backs are NOT saved."""
    s = await service.get_settings(db)
    k = await service.knowledge(db, s)
    if body.state is None or (body.text is None and body.choice is None):
        turn = engine.start(k)
    else:
        turn = engine.respond(k, body.state, text=body.text, choice=body.choice)
    notes = {"application": "In the real chat an application would be saved here, with a reference number, and emailed to the applicant.",
             "callback": "In the real chat a call-back request would be saved here.",
             "unanswered": "In the real chat this question would go to Unanswered.",
             "send_code": "In the real chat a 6-digit code is emailed. Here, type 000000.",
             "status_lookup": "In the real chat the application is looked up and a code is emailed to the applicant. Try it stops here.",
             "payment": "In the real chat the payment would be saved for you to confirm, and the applicant emailed.",
             "visit": "In the real chat the visit would be booked and emailed.",
             "live_start": "In the real chat an admission officer would be alerted to reply here (Live chat tab).",
             "live_msg": "In the real chat this goes to the admission officer."}
    st = turn.state
    for e in turn.effects:
        if e.kind == "send_code":                     # a stand-in code, so the whole form can be tried without email
            from app.admission_bot import flows

            st["salt"] = st.get("salt") or "try"
            st["vc"] = {"h": flows.code_hash(st["salt"], "000000"), "exp": 4_000_000_000, "tries": 0}
        if e.kind == "application":
            st["app"] = {**(st.get("app") or {}), "ref": "ADM-TEST-0001"}
    return {"state": st, "messages": [{"text": m.text.replace("{ref}", "ADM-TEST-0001"), "options": [o.label for o in m.options],
                                       "upload": m.upload} for m in turn.messages],
            "notes": [notes[e.kind] for e in turn.effects if e.kind in notes]}


from app.admission_bot import admin_portal as _portal_routes  # noqa: E402,F401 - the portal's routes, on this router


# ------------------------------------------------------------------ report: where people stop in the chat
def _range(start: date | None, end: date | None) -> tuple[date, date]:
    from app.admission_bot import report

    end = end or datetime.now(timezone.utc).date()
    start = start or end - timedelta(days=29)
    if start > end:
        raise ValidationAppError("The start date is after the end date.")
    if (end - start).days >= report.MAX_DAYS:
        raise ValidationAppError("Please choose at most one year.")
    return start, end


@router.get("/report")
async def drop_off_report(start: date | None = Query(default=None, alias="from"), end: date | None = Query(default=None, alias="to"),
                          db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> dict:
    from app.admission_bot import report

    a, b = _range(start, end)
    return await report.funnel(db, a, b)


@router.get("/report/export.xlsx", response_class=Response)
async def export_report(start: date | None = Query(default=None, alias="from"), end: date | None = Query(default=None, alias="to"),
                        db=Depends(get_db), user: CurrentUser = Depends(MANAGE)) -> Response:
    from app.admission_bot import report

    a, b = _range(start, end)
    r = await report.funnel(db, a, b)
    rows = [[s["label"], s["count"], f"{s['of_start']}%", s["lost"] or "", f"{s['lost_pct']}%" if s["lost"] else ""] for s in r["steps"]]
    if r["stopped_at"]:
        rows += [["", "", "", "", ""], ["Stopped at this question", "Chats", "", "", ""]] + [[x["label"], x["count"], "", "", ""] for x in r["stopped_at"]]
    await _audit(db, user, "report_exported", None, {"from": r["from"], "to": r["to"]})
    return _xlsx("Drop-off", ["Step", "Chats", "Of all chats", "Lost here", "Lost %"], rows, f"admission-chat-report-{r['from']}-to-{r['to']}.xlsx")
