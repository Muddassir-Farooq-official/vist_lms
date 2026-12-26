"""Certificate wording and the letterhead PDF (2.4.19): details filled in from the record, bold, missing ones left out."""
from __future__ import annotations

import uuid
from datetime import date

import pytest

from app.programs.models import Program
from app.records.pdf import _words, render_certificate_pdf
from app.records.service import RecordsService
from app.students.models import Student
from tests.integration.test_fees import _create_and_activate_student, _login_admin

pytestmark = pytest.mark.asyncio


async def _student(app_client, db_session, **set_):
    sid, _ = await _create_and_activate_student(app_client, cnic="79101-0000001-1")
    await _login_admin(app_client)
    pr = await app_client.post("/api/v1/programs", json={"code": "BSN", "name": "BS Nursing (Generic)", "duration_years": 4, "total_semesters": 8})
    assert pr.status_code == 201, pr.text
    s = await db_session.get(Student, uuid.UUID(sid))
    s.program_id = uuid.UUID(pr.json()["id"])
    for k, v in set_.items():
        setattr(s, k, v)
    await db_session.flush()
    return s


async def test_character_wording_has_every_detail_in_bold(app_client, admin_user, db_session):
    s = await _student(app_client, db_session, admission_session="Fall 2024", enrollment_date=date(2024, 9, 2))
    program = await db_session.get(Program, s.program_id)
    paras = await RecordsService(db_session).certificate_paragraphs(s.id, "CHARACTER")
    text = paras[0]
    assert text.startswith(f"This is to certify that **Miss {s.first_name} {s.last_name}**, daughter of **Guardian Payer**")
    assert "holding CNIC / B-Form No. **79101-0000001-1**" in text and "born on **1 January 2004**" in text
    assert f"in **{program.name}**, session **2024\u2013{2024 + program.duration_years}**" in text
    assert f"under Roll No. **{s.roll_number}**" in text and text.endswith("since **2 September 2024**.")
    assert "During her stay at the institute she has borne" in paras[1] and "I wish her every success" in paras[1]


async def test_missing_details_are_left_out_never_blank(app_client, admin_user, db_session):
    s = await _student(app_client, db_session, gender=None, date_of_birth=None, admission_session=None, enrollment_date=None)
    svc = RecordsService(db_session)
    for kind in ("BONAFIDE", "CHARACTER", "COMPLETION", "MIGRATION", "FEE_CLEARANCE"):
        paras = await svc.certificate_paragraphs(s.id, kind)
        joined = " ".join(paras)
        assert "None" not in joined and "****" not in joined and ", ," not in joined and " ." not in joined, (kind, joined)
        assert "born on" not in joined and "session" not in joined and "since" not in joined
    comp = await svc.certificate_paragraphs(s.id, "COMPLETION")
    assert len(comp) == 1                                        # no "awarded by" sentence until the program says who awards it
    program = await db_session.get(Program, s.program_id)
    program.degree_awarded_by = "Khyber Medical University, Peshawar"
    await db_session.flush()
    comp = await svc.certificate_paragraphs(s.id, "COMPLETION")
    assert comp[1] == "The student's degree will be awarded by **Khyber Medical University, Peshawar**."


async def test_program_page_saves_who_awards_the_degree(app_client, admin_user, db_session):
    s = await _student(app_client, db_session)
    r = await app_client.patch(f"/api/v1/programs/{s.program_id}", json={"degree_awarded_by": "  Hazara  University "})
    assert r.status_code == 200, r.text
    assert r.json()["degree_awarded_by"] == "Hazara University"
    assert (await app_client.patch(f"/api/v1/programs/{s.program_id}", json={"degree_awarded_by": ""})).json()["degree_awarded_by"] is None


async def test_letterhead_pdf_draws_bold_parts_and_old_plain_text():
    assert _words("of **Muhammad Ahmad**, holding") == [[("of", False)], [("Muhammad", True)], [("Ahmad", True), (",", False)], [("holding", False)]]
    for paras in (["This is to certify that **Mr. A**, son of **B**."], ["An older certificate, saved as plain text."]):
        pdf = render_certificate_pdf(institute="Vertex Institute", kind="CHARACTER", reference="CH-2026-00001", code="ABCDEFGHJK",
                                     verify_url="https://portal.example/verify/ABCDEFGHJK", paragraphs=paras, issued_on=date(2026, 12, 25))
        assert pdf.startswith(b"%PDF") and len(pdf) > 2000
    many = ["word " * 400] * 3                                       # very long wording still fits on the one page
    assert render_certificate_pdf(institute="X", kind="MIGRATION", reference="R", code="C", verify_url="https://x/verify/C", paragraphs=many,
                                  issued_on=date(2026, 12, 25)).count(b"/Type /Page\n") <= 1
