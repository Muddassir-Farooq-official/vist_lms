"""Owner console: how each institute uses its portal. The institute counts each module's pages, look-ups, changes and
tries of locked modules; the console reads them and gives hints (not used, upsell, going quiet)."""
from __future__ import annotations

import re

from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.clock import institute_today
from app.licence import usage
from console import usage as cusage
from tests.integration.test_console_business import _add
from tests.integration.test_fees import _login_admin
from tests.integration.test_owner_console import _signed_in, console  # noqa: F401  (fixture)

pytestmark = pytest.mark.asyncio


async def test_which_module_a_request_belongs_to():
    assert usage.module_for("/api/v1/fees/plans") == "fees"
    assert usage.module_for("/api/v1/library/books/1") == "library"
    assert usage.module_for("/dashboard/library") == "library"                     # the library's own portal
    assert usage.module_for("/dashboard/admin/payroll") == "payroll"
    assert usage.module_for("/dashboard/admin/students") == "core"
    assert usage.module_for("/api/v1/students") == "core"
    assert usage.module_for("/api/v1/auth/me") is None and usage.module_for("/static/js/x.js") is None


async def test_usage_is_counted_read_and_turned_into_hints(console, app_client, admin_user, db_session):  # noqa: F811
    c = await _signed_in(console)
    db = console.state.db
    iid = await _add(c, "usage")
    # Basic plan (no payroll, no library): people keep trying payroll
    end = institute_today() + timedelta(days=200)
    assert (await c.put(f"/api/institutes/{iid}/licence", json={"plan_code": "basic", "expires_on": str(end)})).status_code == 200
    await usage.flush(db_session)                                                 # start from nothing counted
    await _login_admin(app_client)
    for _ in range(3):
        assert (await app_client.get("/api/v1/payroll/runs")).status_code == 403
    await app_client.get("/api/v1/fees/plans")
    await app_client.post("/api/v1/fees/plans", json={})                         # a change (refused or not, it was tried)
    await app_client.get("/dashboard/admin/students")
    assert await usage.flush(db_session) >= 3

    u = await cusage.fetch(db, db.one("SELECT * FROM institutes WHERE id = ?", iid), force=True)
    assert "error" not in u, u
    mods = u["modules"]
    assert mods["payroll"]["blocked"] >= 3 and mods["fees"]["writes"] >= 1 and mods["fees"]["reads"] >= 1 and mods["core"]["reads"] >= 1
    assert u["signins"] and sum(x["n"] for x in u["signins"]) >= 1 and u["active_by_role"].get("ADMIN", 0) >= 1 and u["admin_last_sign_in"]

    r = (await c.get("/api/usage")).json()
    row = next(x for x in r["institutes"] if x["id"] == iid)
    kinds = {h["kind"] for h in row["hints"]}
    # at least the 3 tries above (other tests in the same CI shard can add more)
    assert "UPSELL" in kinds and any(re.search(r"HR & payroll \((\d+) times\)", h["text"]) and
                                     int(re.search(r"\((\d+) times\)", h["text"]).group(1)) >= 3 for h in row["hints"])
    assert "UNUSED" not in kinds                                                    # counting has only just started
    assert r["totals"]["upsell"] >= 1 and (await c.get("/usage")).status_code == 200
    pay = next(m for m in row["modules"] if m["key"] == "payroll")
    assert not pay["on"] and next(m for m in row["modules"] if m["key"] == "fees")["on"]

    # weeks later: modules on the plan with nothing for 30 days, fewer sign-ins, no administrator for 3 weeks
    old = (date.today() - timedelta(days=60)).isoformat()
    sig = [{"day": (date.today() - timedelta(days=59 - i)).isoformat(), "n": 4 if i < 30 else 1} for i in range(60)]
    fake = {"fetched_at": datetime.now(timezone.utc).isoformat(), "tracked_from": old, "signins": sig, "active_by_role": {"ADMIN": 1},
            "admin_last_sign_in": (datetime.now(timezone.utc) - timedelta(days=21)).isoformat(),
            "modules": {"core": {"reads": 100, "writes": 10, "reads_before": 900, "writes_before": 300}, "fees": {"reads": 300, "writes": 60}}}
    db.put(f"usage:{iid}", fake)
    row = next(x for x in (await c.get("/api/usage")).json()["institutes"] if x["id"] == iid)
    text = " ".join(h["text"] for h in row["hints"])
    assert "Paying for but not using" in text and "Exams office" in text and "Fees" not in text.split("Paying for but not using")[1].split(".")[0]
    assert "Going quiet: 30 sign-ins" in text and "Much less work recorded" in text and "No administrator has signed in for 21 days" in text
    assert "Used most: Fees & accounts" in text
    # the round reads again only after an hour
    assert (await cusage.fetch(db, db.one("SELECT * FROM institutes WHERE id = ?", iid)))["tracked_from"] == old
