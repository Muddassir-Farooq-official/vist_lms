"""Sign-in page design B (owner console → Designs → Sign-in page): classic unless switched on; when on, the
"I am: Student / Parent / Staff" choice is there, and every element login.js needs is still on the page."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import designs

pytestmark = pytest.mark.asyncio
LOGIN_IDS = ('id="login-form"', 'id="username"', 'id="password"', 'id="pw-toggle"', 'id="submit-btn"', 'id="submit-label"',
             'id="login-error"', 'id="tfa-code-form"', 'id="tfa-setup-form"', 'id="auth-title"')


async def test_classic_by_default(app_client, db_session):
    designs._cache.clear()
    page = (await app_client.get("/?reauth=1")).text
    assert 'class="signin-body"' in page and "signin-who" not in page and "login-who.js" not in page
    assert all(i in page for i in LOGIN_IDS)


async def test_new_design_when_the_owner_switches_it_on(app_client, db_session):
    await designs.set_choice(db_session, "signin", "new")
    page = (await app_client.get("/?reauth=1")).text
    assert "signin-v2" in page and 'id="signin-who"' in page and "/static/js/login-who.js" in page
    for v in ("student", "parent", "staff"):
        assert f'name="who" value="{v}"' in page
    assert all(i in page for i in LOGIN_IDS)                  # the sign-in and two-step forms still work the same way
    await designs.set_choice(db_session, "signin", "classic")
    assert "signin-who" not in (await app_client.get("/?reauth=1")).text      # back at once


async def test_the_script_and_its_words_are_served_and_translated(app_client):
    r = await app_client.get("/static/js/login-who.js")
    assert r.status_code == 200 and "signin-who" in r.text
    ur = json.loads(Path("static/i18n/ur.json").read_text(encoding="utf-8"))
    for words in ("Roll number", "Your CNIC", "Employee code", "Sign in as a student", "Sign in as a parent", "Sign in as staff", "I am"):
        assert words in ur
