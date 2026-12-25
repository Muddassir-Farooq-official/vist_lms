"""The public check page, design D (2.4.19): every state, the holder's photo, the code form and the "too many checks" screen."""
from __future__ import annotations

import io

import pytest

from tests.integration.test_fees import _create_and_activate_student, _login_admin

pytestmark = pytest.mark.asyncio


def _jpeg() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (300, 400), (200, 180, 150)).save(buf, "JPEG")
    return buf.getvalue()


async def _issued(client, sid):
    return (await client.get(f"/api/v1/records/students/{sid}/issued")).json()


async def test_genuine_card_shows_photo_roll_number_and_validity(app_client, admin_user):
    sid, _ = await _create_and_activate_student(app_client, cnic="79201-0000001-1")
    await _login_admin(app_client)
    assert (await app_client.post(f"/api/v1/students/{sid}/photo", files={"file": ("me.jpg", _jpeg(), "image/jpeg")})).status_code == 200
    assert (await app_client.post("/api/v1/records/id-cards", json={"student_ids": [sid]})).status_code == 200
    card = [d for d in await _issued(app_client, sid) if d["kind"] == "CARD"][0]
    roll = (await app_client.get(f"/api/v1/students/{sid}")).json()["roll_number"]
    page = await app_client.get(f"/verify/{card['code'].lower()}")
    assert page.status_code == 200
    html = page.text
    assert "This card is genuine" in html and "MATCHES RECORDS" in html and "STUDENT ID CARD" in html
    assert roll in html and "Validity" in html and "days left" in html and "Checked " in html
    assert f'/verify/{card["code"]}/photo' in html
    photo = await app_client.get(f"/verify/{card['code']}/photo")
    assert photo.status_code == 200 and photo.headers["content-type"] == "image/jpeg" and photo.content[:2] == b"\xff\xd8"
    data = (await app_client.get(f"/api/v1/records/verify/{card['code']}")).json()
    assert data["id_label"] == "Roll number" and data["id_value"] == roll and data["has_photo"] is True


async def test_cancelled_certificate_and_no_photo(app_client, admin_user):
    sid, _ = await _create_and_activate_student(app_client, cnic="79201-0000002-1")
    await _login_admin(app_client)
    assert (await app_client.post(f"/api/v1/records/students/{sid}/certificates/bonafide")).status_code == 200
    doc = (await _issued(app_client, sid))[0]
    html = (await app_client.get(f"/verify/{doc['code']}")).text
    assert "This certificate is genuine" in html and "Valid, not cancelled" in html and "/photo" not in html
    assert (await app_client.get(f"/verify/{doc['code']}/photo")).status_code == 404
    assert (await app_client.post(f"/api/v1/records/issued/{doc['id']}/revoke", json={"reason": "Spelling mistake in the name"})).status_code == 200
    html = (await app_client.get(f"/verify/{doc['code']}")).text
    assert "This certificate was cancelled" in html and "Do not accept it" in html and "Reason: Spelling mistake in the name" in html


async def test_not_found_has_a_form_and_the_form_goes_to_the_code(app_client):
    r = await app_client.get("/verify/K7QP2M0X4R")
    assert r.status_code == 404 and "We could not find this" in r.text and 'action="/verify"' in r.text and "K7QP2M0X4R" in r.text
    go = await app_client.get("/verify", params={"code": " k7qp-2m8x4r "}, follow_redirects=False)
    assert go.status_code == 303 and go.headers["location"] == "/verify/K7QP2M8X4R"
    empty = await app_client.get("/verify")
    assert empty.status_code == 200 and "Check a certificate or ID card" in empty.text


async def test_too_many_wrong_codes_shows_when_to_try_again(app_client, monkeypatch):
    import app.records.service as rs

    monkeypatch.setattr(rs, "VERIFY_MISSES_PER_HOUR", 2)
    for i in range(2):
        assert (await app_client.get(f"/verify/WRONGCODE{i}")).status_code == 404
    try:
        r = await app_client.get("/verify/ANYCODE99")
        assert r.status_code == 429 and "Too many checks" in r.text and "Try again" in r.text
    finally:
        from app.core.redis import get_redis

        for key in [k async for k in get_redis().scan_iter("ratelimit:verify:*")]:
            await get_redis().delete(key)
