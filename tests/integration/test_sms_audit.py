"""SMS and WhatsApp audit: no ordinary messages in the quiet hours (security alerts, password resets and receipts still
go), a daily limit so a mistake can't cost a fortune, the same text to the same number twice within minutes is dropped,
and "Retry failed" re-sends only recent messages (not weeks-old reminders logged before the SMS company was set up)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.core.config import settings
from app.sms import service as sms_service
from app.sms.models import SmsMessage, SmsStatus
from app.sms.service import SmsService

pytestmark = pytest.mark.asyncio


def _ok_client():
    return httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text="OK")))


def _q(db, event="FEE_REMINDER", number="0300-1234567", body="Your fee is due", **kw):
    m = SmsMessage(to_number=number, recipient="STUDENT", body=body, event=event, status=kw.pop("status", SmsStatus.QUEUED), **kw)
    db.add(m)
    return m


@pytest.fixture(autouse=True)
def _provider(monkeypatch):
    monkeypatch.setattr(settings, "sms_provider_url", "https://sms.example.pk/send?to={to}&text={message}")


def test_quiet_hours_wrap_round_midnight(monkeypatch):
    monkeypatch.setattr(settings, "sms_quiet_from_hour", 21)
    monkeypatch.setattr(settings, "sms_quiet_to_hour", 8)
    at = lambda h: datetime(2026, 12, 10, h, 30)  # noqa: E731
    assert sms_service.quiet_now(at(23)) and sms_service.quiet_now(at(2)) and sms_service.quiet_now(at(7))
    assert not sms_service.quiet_now(at(8)) and not sms_service.quiet_now(at(14)) and not sms_service.quiet_now(at(20))
    monkeypatch.setattr(settings, "sms_quiet_to_hour", 21)
    assert not sms_service.quiet_now(at(23))                      # same hour = no quiet time


async def test_at_night_only_urgent_messages_go(db_session, monkeypatch):
    monkeypatch.setattr(sms_service, "quiet_now", lambda now_local=None: True)
    reminder = _q(db_session)
    alert = _q(db_session, event="SECURITY", body="Many failed sign-ins")
    await db_session.flush()
    async with _ok_client() as c:
        out = await SmsService(db_session).send_pending(client=c)
    assert out["sent"] == 1 and alert.status == SmsStatus.SENT and reminder.status == SmsStatus.QUEUED
    monkeypatch.setattr(sms_service, "quiet_now", lambda now_local=None: False)
    async with _ok_client() as c:
        await SmsService(db_session).send_pending(client=c)
    assert reminder.status == SmsStatus.SENT                     # in the morning


async def test_the_daily_limit_holds_the_rest_for_tomorrow(db_session, monkeypatch):
    monkeypatch.setattr(settings, "sms_daily_limit", 2)
    msgs = [_q(db_session, number=f"0300-12345{n:02d}", body=f"Message {n}") for n in range(4)]
    await db_session.flush()
    async with _ok_client() as c:
        await SmsService(db_session).send_pending(client=c)
        await SmsService(db_session).send_pending(client=c)
    assert [m.status for m in msgs].count(SmsStatus.SENT) == 2 and [m.status for m in msgs].count(SmsStatus.QUEUED) == 2


async def test_the_same_text_twice_within_minutes_goes_once(db_session):
    from types import SimpleNamespace

    emp = SimpleNamespace(contact_no="0300-7654321")               # only the employee's mobile is used
    svc = SmsService(db_session)
    assert await svc.queue_to_number("0300-5550001", event="REG_NO", body="Your registration number is ready") == 1
    assert await svc.queue_to_number("03005550001", event="REG_NO", body="Your registration number is ready") == 0     # same number, other format
    assert await svc.queue_to_number("0300-5550001", event="REG_NO", body="Something else") == 1
    assert await svc.queue_to_staff(emp, event="EXAM_DUTY", body="Exam duty tomorrow") == 1
    assert await svc.queue_to_staff(emp, event="EXAM_DUTY", body="Exam duty tomorrow") == 0


async def test_retry_failed_resends_only_recent_messages(db_session):
    fresh = _q(db_session, status=SmsStatus.FAILED, body="Fresh")
    old = _q(db_session, status=SmsStatus.LOGGED, body="Old reminder")
    await db_session.flush()
    old.created_at = datetime.now(timezone.utc) - timedelta(days=40)
    await db_session.flush()
    assert await SmsService(db_session).retry_failed() == 1
    assert fresh.status == SmsStatus.QUEUED and old.status == SmsStatus.LOGGED
