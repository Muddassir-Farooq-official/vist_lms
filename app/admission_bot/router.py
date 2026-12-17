"""Admission bot, public side: the chat window (sign-in page, public link) asks for its look and sends each message here.

No sign-in: anyone may chat, so every reply comes only from what the institute made public, messages are short, and
each network address may send a limited number of messages a minute.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.admission_bot import models as _models  # noqa: F401 - the tables, known from start-up
from app.core.database import get_db
from app.core.exceptions import RateLimitedError
from app.core.net import client_ip

public_router = APIRouter(prefix="/admission-bot", tags=["admission bot (public)"])
PER_MINUTE = 30


class ChatIn(BaseModel):
    session: str | None = Field(default=None, max_length=80)
    text: str | None = Field(default=None, max_length=500)
    choice: int | None = Field(default=None, ge=1, le=30)
    channel: str = Field(default="web", pattern="^(web|link)$")
    src: str | None = Field(default=None, max_length=40)          # campaign: ?src=facebook on the public link
    form: dict[str, str] | None = Field(default=None, max_length=40)  # the application form's answers, from its sheet
    forms: bool | None = None                                     # this window shows the application form as one sheet


async def _limit(request: Request) -> None:
    from app.core.redis import get_redis

    try:
        r, key = get_redis(), f"ratelimit:admission-bot:{client_ip(request) or 'unknown'}"
        n = await r.incr(key)
        if n == 1:
            await r.expire(key, 60)
    except Exception:  # noqa: BLE001 - Redis down: the length limit still applies
        return
    if n > PER_MINUTE:
        raise RateLimitedError("Too many messages. Please wait a minute and try again.")


@public_router.get("/config")
async def config(db=Depends(get_db)) -> dict:
    from app.admission_bot import service

    return service.public_config(await service.get_settings(db, create=False))


@public_router.post("/chat")
async def chat(body: ChatIn, request: Request, db=Depends(get_db)) -> dict:
    from app.admission_bot import service

    await _limit(request)
    form = {str(k)[:40]: str(v)[:200] for k, v in body.form.items()} if body.form is not None else None
    return await service.chat(db, channel=body.channel, token=body.session, text=body.text, choice=body.choice, src=body.src,
                              form=form, forms=body.forms)


MAX_FILES_PER_APPLICATION = 40


@public_router.post("/chat/upload")
async def upload(request: Request, session: str = Form(..., max_length=80), channel: str = Form("web", pattern="^(web|link)$"),
                 file: UploadFile = File(...), db=Depends(get_db)) -> dict:
    """A file the chat asked for (a document, or the payment screenshot). The chat's own state says which one."""
    import uuid as _uuid

    from sqlalchemy import func, select

    from app.admission_bot import applicant, service
    from app.admission_bot import portal as P
    from app.admission_bot.models import BotConversation, BotDocument
    from app.core.exceptions import ValidationAppError

    await _limit(request)
    conv = (await db.execute(select(BotConversation).where(BotConversation.token == service._token_hash(channel, session)))).scalar_one_or_none()
    st = (conv.state if conv else None) or {}
    mode = st.get("mode")
    if conv is None or mode not in ("docs", "pay_shot") or not (st.get("app") or {}).get("id"):
        raise ValidationAppError("The chat isn't waiting for a file right now.")
    app_id = _uuid.UUID(st["app"]["id"])
    if (await db.execute(select(func.count()).select_from(BotDocument).where(BotDocument.application_id == app_id))).scalar() >= MAX_FILES_PER_APPLICATION:
        raise ValidationAppError("Too many files for one application. Please contact the admissions office.")
    content = await file.read(P.UPLOAD_MAX + 1)
    kind = "payment" if mode == "pay_shot" else (list(st.get("need") or []) + [""])[int(st.get("di") or 0)]
    try:
        shot = await applicant.save_upload(db, conv, kind, content, file.filename or "file", (file.content_type or "").split(";")[0])
    except ValueError as exc:
        raise ValidationAppError(str(exc) or "That file can't be used. Please send a JPG, PNG or PDF up to 5 MB.") from exc
    except Exception as exc:  # storage errors: unsupported type, too large, bytes not matching the type
        raise ValidationAppError(str(exc) or "That file can't be used. Please send a JPG, PNG or PDF up to 5 MB.") from exc
    return await service.chat(db, channel=channel, token=session, action={"t": "uploaded"}, shot=shot or None)


@public_router.get("/chat/updates")
async def updates(session: str = Query(..., max_length=80), channel: str = Query("web", pattern="^(web|link)$"),
                  after: int = Query(0, ge=0), db=Depends(get_db)) -> dict:
    """Live chat: the admission officer's replies since `after` (the chat window asks every few seconds while live)."""
    from sqlalchemy import select

    from app.admission_bot import service
    from app.admission_bot.models import BotConversation, BotMessage

    conv = (await db.execute(select(BotConversation).where(BotConversation.token == service._token_hash(channel, session)))).scalar_one_or_none()
    if conv is None:
        return {"messages": [], "live": "", "last": after}
    rows = (await db.execute(select(BotMessage).where(BotMessage.conversation_id == conv.id, BotMessage.id > after, BotMessage.staff_id.is_not(None))
                             .order_by(BotMessage.id).limit(50))).scalars().all()
    last = max([after] + [r.id for r in rows])
    if after == 0:                                   # first ask: start after the newest message, show nothing old
        last = (await db.execute(select(BotMessage.id).where(BotMessage.conversation_id == conv.id).order_by(BotMessage.id.desc()).limit(1))).scalar() or 0
        rows = []
    return {"messages": [{"id": r.id, "text": r.text} for r in rows], "live": conv.live, "last": last}


@public_router.get("/receipt/{ref}.pdf")
async def receipt(ref: str, k: str = Query(..., max_length=64), db=Depends(get_db)) -> Response:
    """The applicant's receipt. No sign-in: the link carries a key only given to the applicant (in the chat after the
    email code, and in their emails)."""
    import hmac as _hmac

    from app.admission_bot import applicant, receipt as receipt_pdf
    from app.core.exceptions import ResourceNotFoundError

    app = await applicant.find(db, ref.upper()[:30])
    if app is None or not _hmac.compare_digest(applicant.receipt_key(app.id), k):
        raise ResourceNotFoundError("Receipt not found.")
    pdf = await receipt_pdf.build(db, app)
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{app.ref}.pdf"',
                                                                        "Cache-Control": "no-store", "X-Robots-Tag": "noindex"})



@public_router.get("/challan/{ref}.pdf")
async def fee_challan(ref: str, k: str = Query(..., max_length=64), db=Depends(get_db)) -> Response:
    """The applicant's processing fee challan, to pay at a bank counter (same key as the receipt)."""
    import hmac as _hmac

    from app.admission_bot import applicant, receipt as receipt_pdf
    from app.admission_bot.service import get_settings
    from app.core.exceptions import ResourceNotFoundError

    app = await applicant.find(db, ref.upper()[:30])
    if app is None or not app.fee_due or not _hmac.compare_digest(applicant.receipt_key(app.id), k) \
            or not receipt_pdf.challan_bank(applicant.setup_of(await get_settings(db))):
        raise ResourceNotFoundError("Challan not found.")
    pdf = await receipt_pdf.build_challan(db, app)
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="challan-{app.ref}.pdf"',
                                                                        "Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@public_router.get("/slip/{ref}.pdf")
async def roll_slip(ref: str, k: str = Query(..., max_length=64), db=Depends(get_db)) -> Response:
    """The applicant's roll number slip (same key as the receipt)."""
    import hmac as _hmac

    from app.admission_bot import applicant, receipt as receipt_pdf
    from app.core.exceptions import ResourceNotFoundError

    app = await applicant.find(db, ref.upper()[:30])
    if app is None or not app.roll_no or not _hmac.compare_digest(applicant.receipt_key(app.id), k):
        raise ResourceNotFoundError("Slip not found.")
    pdf = await receipt_pdf.build_slip(db, app)
    return Response(content=pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{app.roll_no}.pdf"',
                                                                        "Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
