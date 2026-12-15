"""Admission bot, public side: the chat window (sign-in page, public link) asks for its look and sends each message here.

No sign-in: anyone may chat, so every reply comes only from what the institute made public, messages are short, and
each network address may send a limited number of messages a minute.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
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
    return await service.chat(db, channel=body.channel, token=body.session, text=body.text, choice=body.choice)
