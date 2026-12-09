"""Activity records: a coordinator proposes, the principal approves, it is held, evidence comes in, it is verified and
locked; a past activity is recorded straight as held; rights, settings and the pages."""
from __future__ import annotations

import io
import uuid
from datetime import timedelta

import pytest
from PIL import Image
from sqlalchemy import select

from app.activities.models import Activity
from app.activities.service import ActivityService
from app.core.clock import institute_today
from app.notifications.models import Notification
from tests.integration.test_access_control import A, _person
from tests.integration.test_fees import _create_and_activate_student, _login, _login_admin
from tests.integration.test_purchasing import _quiet  # noqa: F401  (autouse)

pytestmark = pytest.mark.asyncio
API = "/api/v1/activities"


def _png(color=(30, 90, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(buf, "PNG")
    return buf.getvalue()


def _pdf() -> bytes:
    return b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


async def _recorder(client, db, code, cnic):
    p = await _person(client, db, code, "STAFF", cnic)
    r = await client.put(f"{A}/people/{p['user_id']}/rights", json={"overrides": [{"code": "activity.record", "effect": "GRANT"}]})
    assert r.status_code == 200, r.text
    return p


async def _type(client, name):
    return next(t for t in (await client.get(f"{API}/meta")).json()["types"] if t["name"] == name)


async def test_propose_approve_hold_evidence_verify_and_lock(app_client, admin_user, db_session):
    await _login_admin(app_client)
    sid, _ = await _create_and_activate_student(app_client, cnic="71001-0000311-1")
    await _login_admin(app_client)
    roll = (await app_client.get(f"/api/v1/students/{sid}")).json()["roll_number"]
    co = await _recorder(app_client, db_session, "ACO", "35202-8400311-1")
    await _login_admin(app_client)
    seminar = await _type(app_client, "Seminar")
    today = institute_today()

    # the coordinator proposes a seminar for today
    await _login(app_client, co["username"], co["pw"])
    assert (await app_client.get(f"{API}/meta")).json()["can"] == {"record": True, "approve": False, "verify": False}
    r = await app_client.post(API, json={"title": "Infection Control in Clinical Practice", "type_id": seminar["id"], "start_date": str(today),
                                         "venue": "Main Hall", "department": "Nursing", "about": "Hand hygiene and PPE.", "submit": True,
                                         "guests": [{"name": "Dr. Amna Javed", "designation": "Infection Control Lead", "organisation": "Teaching Hospital"}]})
    assert r.status_code == 201, r.text
    aid, number = r.json()["id"], r.json()["number"]
    assert r.json()["status"] == "PROPOSED" and number == f"ACT-{today.year}-0001"
    told = (await db_session.execute(select(Notification).where(Notification.title.like("Activity to approve%")))).scalars().all()
    assert str(admin_user.id) in {str(n.user_id) for n in told}
    assert (await app_client.post(f"{API}/{aid}/decide", json={"approve": True})).status_code == 403     # not an approver
    assert (await app_client.post(f"{API}/{aid}/verify", json={})).status_code == 403

    # the principal (admin here) returns it, it comes back, and is approved
    await _login_admin(app_client)
    assert (await app_client.post(f"{API}/{aid}/decide", json={"approve": False, "note": "no"})).status_code == 422
    assert (await app_client.post(f"{API}/{aid}/decide", json={"approve": False, "note": "Add the resource person's phone"})).json()["status"] == "RETURNED"
    await _login(app_client, co["username"], co["pw"])
    assert (await app_client.post(f"{API}/{aid}/submit")).json()["status"] == "PROPOSED"
    await _login_admin(app_client)
    assert (await app_client.post(f"{API}/{aid}/decide", json={"approve": True})).json()["status"] == "PLANNED"

    # held; evidence comes in
    await _login(app_client, co["username"], co["pw"])
    assert (await app_client.post(f"{API}/{aid}/held")).json()["status"] == "HELD"
    d = (await app_client.get(f"{API}/{aid}")).json()
    assert d["evidence"]["complete"] is False and d["can"]["edit"] and not d["can"]["verify"]
    bad = await app_client.post(f"{API}/{aid}/photos", files={"file": ("x.png", b"not an image", "image/png")})
    assert bad.status_code == 422
    for i in range(3):
        assert (await app_client.post(f"{API}/{aid}/photos", files={"file": (f"p{i}.png", _png((i * 60, 90, 200)), "image/png")},
                                      data={"caption": f"Photo {i}"})).status_code == 201
    for kind in ("NOTIFICATION", "ATTENDANCE_SHEET", "FEEDBACK"):
        assert (await app_client.post(f"{API}/{aid}/files", data={"kind": kind}, files={"file": (f"{kind}.pdf", _pdf(), "application/pdf")})).status_code == 201
    assert (await app_client.post(f"{API}/{aid}/files", data={"kind": "NOPE"}, files={"file": ("x.pdf", _pdf(), "application/pdf")})).status_code == 422
    assert (await app_client.post(f"{API}/{aid}/links", json={"url": "javascript:alert(1)"})).status_code == 422
    assert (await app_client.post(f"{API}/{aid}/links", json={"url": "https://youtu.be/abc123", "label": "Highlights"})).status_code == 201
    m = (await app_client.post(f"{API}/match-rolls", json={"text": f"{roll}, NOPE-1"})).json()
    assert [s["id"] for s in m["students"]] == [sid] and m["not_found"] == ["NOPE-1"]
    assert (await app_client.put(f"{API}/{aid}/participants", json={"rows": [{"student_id": sid, "role": "PRESENTER"}]})).json()["count"] == 1
    d = (await app_client.get(f"{API}/{aid}")).json()
    assert d["evidence"]["missing"] == ["Report"] and d["photos"][0]["is_cover"] is True
    assert (await app_client.patch(f"{API}/{aid}", json={"report": "Post-test average rose from 54% to 86%."})).status_code == 200
    d = (await app_client.get(f"{API}/{aid}")).json()
    assert d["evidence"]["complete"] is True and d["status_label"] == "Report complete"
    photo = d["photos"][1]["id"]
    img = await app_client.get(f"{API}/photos/{photo}")
    assert img.status_code == 200 and img.headers["content-type"] == "image/png"

    # verified and locked
    await _login_admin(app_client)
    assert (await app_client.post(f"{API}/{aid}/verify", json={})).json()["status"] == "VERIFIED"
    await _login(app_client, co["username"], co["pw"])
    assert (await app_client.patch(f"{API}/{aid}", json={"title": "Changed"})).status_code == 403
    assert (await app_client.delete(f"{API}/photos/{photo}")).status_code == 403
    await _login_admin(app_client)
    assert (await app_client.patch(f"{API}/{aid}", json={"venue": "Hall B"})).status_code == 422             # a reason is needed
    assert (await app_client.patch(f"{API}/{aid}", json={"venue": "Hall B", "reason": "Venue was changed on the day"})).status_code == 200
    d = (await app_client.get(f"{API}/{aid}")).json()
    assert d["venue"] == "Hall B" and any("Venue was changed" in (h["detail"] or "") for h in d["history"])
    lst = (await app_client.get(API)).json()
    row = next(x for x in lst["items"] if x["id"] == aid)
    assert row["status"] == "VERIFIED" and row["cover_photo_id"] and lst["kpis"]["verified"] >= 1


async def test_a_past_activity_is_recorded_as_held_and_planned_ones_become_held_after_their_day(app_client, admin_user, db_session):
    await _login_admin(app_client)
    tour = await _type(app_client, "Study tour / trip")
    past = institute_today() - timedelta(days=5)
    r = await app_client.post(API, json={"title": "Visit to a Teaching Hospital", "type_id": tour["id"], "start_date": str(past), "off_campus": True,
                                         "venue": "Lahore", "parents_consent": True, "submit": True})
    assert r.json()["status"] == "HELD"
    # a planned activity whose day has passed counts as held
    r = await app_client.post(API, json={"title": "Careers in Imaging", "type_id": (await _type(app_client, "Guest lecture"))["id"],
                                         "start_date": str(institute_today() + timedelta(days=3)), "submit": True})
    later = r.json()["id"]
    assert r.json()["status"] == "PLANNED"
    a = await db_session.get(Activity, uuid.UUID(later))
    a.start_date = a.end_date = institute_today() - timedelta(days=1)
    await db_session.commit()
    assert await ActivityService(db_session).settle_dates() == 1
    await db_session.commit()
    assert (await app_client.get(f"{API}/{later}")).json()["status"] == "HELD"
    missing = (await app_client.get(API, params={"missing": "true"})).json()["items"]
    assert {x["id"] for x in missing} >= {later}
    # archived, not deleted
    assert (await app_client.post(f"{API}/{later}/archive", json={"reason": "Recorded twice"})).json()["status"] == "ARCHIVED"
    assert later not in {x["id"] for x in (await app_client.get(API)).json()["items"]}
    assert (await app_client.post(API, json={"title": "Bad", "type_id": tour["id"], "start_date": str(past), "end_date": str(past - timedelta(days=1))})).status_code == 422


async def test_rights_settings_and_pages(app_client, admin_user, db_session):
    plain = await _person(app_client, db_session, "APL", "STAFF", "35202-8400312-2")
    await _login(app_client, plain["username"], plain["pw"])
    assert (await app_client.get(API)).status_code == 403
    assert (await app_client.post(API, json={"title": "x"})).status_code == 403
    co = await _recorder(app_client, db_session, "AC2", "35202-8400313-3")
    await _login(app_client, co["username"], co["pw"])
    assert (await app_client.post(f"{API}/types", json={"name": "Debate"})).status_code == 403
    assert (await app_client.get("/dashboard/staff/activities")).status_code == 200

    await _login_admin(app_client)
    k = await app_client.post(f"{API}/kinds", json={"label": "Press clipping"})
    assert k.status_code == 201 and k.json()["code"] == "X_PRESS_CLIPPING"
    r = await app_client.post(f"{API}/types", json={"name": "Debate", "checklist": ["REPORT", "X_PRESS_CLIPPING", "BOGUS"], "min_photos": 2, "needs_approval": False})
    assert r.status_code == 201
    t = await _type(app_client, "Debate")
    assert t["checklist"] == ["REPORT", "X_PRESS_CLIPPING"] and t["needs_approval"] is False
    assert (await app_client.post(f"{API}/types", json={"name": "debate"})).status_code == 422
    # no approval needed: planned at once
    r = await app_client.post(API, json={"title": "Inter-college debate", "type_id": t["id"], "start_date": str(institute_today() + timedelta(days=2)),
                                         "submit": True, "on_calendar": True})
    assert r.json()["status"] == "PLANNED"
    d = (await app_client.get(f"{API}/{r.json()['id']}")).json()
    assert d["calendar_event_id"] and [i["label"] for i in d["evidence"]["items"]] == ["Report", "Press clipping", "At least 2 photos (0)"]
    for page in ("admin", "principal", "faculty"):
        assert (await app_client.get(f"/dashboard/{page}/activities")).status_code == 200
    assert (await app_client.get("/dashboard/student/activities")).status_code == 404
