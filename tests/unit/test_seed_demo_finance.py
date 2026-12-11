"""scripts/seed_demo_finance.py refuses a real institute, and stops SMS/email from being queued while it runs."""
from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest

from app.core.config import settings


def _script():
    path = Path(__file__).resolve().parents[2] / "scripts" / "seed_demo_finance.py"
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("seed_demo_finance", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_refuses_a_real_institute(monkeypatch):
    mod = _script()
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "demo_site", False)
    with pytest.raises(SystemExit, match="real institute"):
        asyncio.run(mod.main())


def test_no_sms_or_email_is_queued(monkeypatch):
    import app.notifications.email_service as es
    from app.sms.service import SmsService

    for name in [n for n in dir(SmsService) if n.startswith("queue")]:
        monkeypatch.setattr(SmsService, name, getattr(SmsService, name))
    monkeypatch.setattr(es, "queue_for_notification", es.queue_for_notification)
    monkeypatch.setattr(es, "queue_admin_copies", es.queue_admin_copies)
    _script()._no_messages()
    assert asyncio.run(SmsService.queue_for_student(None, None, "x")) is None
    assert asyncio.run(es.queue_for_notification(None, None)) is None
