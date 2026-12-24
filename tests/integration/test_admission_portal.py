"""The admission portal inside the bot, as an applicant uses it: merit check, fee calculator with scholarships, applying
with a confirmed email, documents, the processing fee, the receipt, checking the application later, a campus visit and
live chat."""
from __future__ import annotations

import re
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.admission_bot import applicant, service
from app.admission_bot.models import BotApplication, BotConversation, BotDocument, BotPayment, BotVisit
from app.core.clock import institute_today
from app.notifications.email_models import EmailOutbox
from tests.integration.test_admission_bot import CHAT, _live

pytestmark = pytest.mark.asyncio
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8"
       b"\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82")
CODES: list[tuple[str, str]] = []


@pytest.fixture(autouse=True)
def _mail(monkeypatch):
    CODES.clear()

    async def fake_now(db, to, title, message, *, footer=None):
        CODES.append((to, re.search(r"\d{6}", title).group(0)))
        return None
    monkeypatch.setattr(applicant, "email_now", fake_now)


async def _programs(db):
    from app.programs.models import Program

    bsn = Program(code="BSN", name="BS Nursing", duration_years=4, total_semesters=8)
    bba = Program(code="BBA", name="Bachelor of Business Administration", duration_years=4, total_semesters=8)
    db.add_all([bsn, bba])
    await db.flush()
    return bsn, bba


async def _fees(db, bsn):
    from app.fees.models import FeeStructure, FeeStructureProgram, FeeStructureStatus, FeeType

    adm, tui = FeeType(code="ADM", name="Admission"), FeeType(code="TUI", name="Tuition")
    db.add_all([adm, tui])
    await db.flush()
    a = FeeStructure(fee_type_id=adm.id, name="Admission Fall 2026", term_label="Fall 2026", total_amount=10000, installment_count=1,
                     effective_from=date(2026, 9, 1), status=FeeStructureStatus.ACTIVE)
    t = FeeStructure(fee_type_id=tui.id, name="Tuition BSN", term_label="Fall 2026", total_amount=90000, installment_count=1,
                     effective_from=date(2026, 9, 1), status=FeeStructureStatus.ACTIVE)
    db.add_all([a, t])
    await db.flush()
    db.add(FeeStructureProgram(fee_structure_id=t.id, program_id=bsn.id))
    await db.flush()


async def _portal(db, bsn, bba, **extra):
    s = await _live(db)
    s.admission = {"on": True, "fee": 1500, "deadline": (institute_today() + timedelta(days=20)).isoformat(),
                   "accounts": {"jazzcash": {"number": "0300-1112223", "title": "Vertex Institute"}, "bank": {"bank": "Meezan Bank", "title": "Vertex",
                                                                                                             "account": "0101-123", "iban": "PK00MEZN0001"}},
                   "programs": {str(bsn.id): {"min_matric": 60, "min_inter": 60, "w_matric": 10, "w_inter": 40, "w_test": 50, "subjects": "Pre-Medical",
                                              "fee": 2000},
                                str(bba.id): {"min_inter": 45, "w_inter": 100}},
                   "scholarships": {"merit": [[80, 25], [90, 50]], "hafiz": 10, "sibling": 15, "need_note": "Apply at the accounts office.",
                                    "applies_to": "tuition", "combine": "largest"},
                   "documents": [{"key": "photo", "label": "Passport-size photo", "required": True},
                                 {"key": "cnic", "label": "CNIC / B-form", "required": True}],
                   "visits": {"on": True, "days": [0, 1, 2, 3, 4, 5, 6], "times": ["10:00"], "per_slot": 1, "ahead": 7},
                   "live": {"on": True, "days": [0, 1, 2, 3, 4, 5, 6], "from": "00:00", "to": "23:59"}, **extra}
    await service.ensure_starters(db)
    await service.ensure_portal_items(db)
    await db.flush()
    return s


async def say(client, sid, **body):
    r = await client.post(CHAT, json={"session": sid, **body})
    assert r.status_code == 200, r.text
    return r.json()


def pick(r, label):
    opts = r["messages"][-1]["options"]
    hit = [i for i, o in enumerate(opts) if label.lower() in o.lower()]
    assert hit, f"{label!r} not in {opts}"
    return hit[0] + 1


async def test_merit_then_fee_calculator_with_scholarship(app_client, db_session):
    bsn, bba = await _programs(db_session)
    await _fees(db_session, bsn)
    await _portal(db_session, bsn, bba)
    r = await say(app_client, None)
    sid = r["session"]
    menu = r["messages"][0]["options"]
    assert {"Check eligibility and merit", "Fee calculator and scholarships", "Check my application", "Book a campus visit",
            "Talk to an admission officer"} <= set(menu)
    r = await say(app_client, sid, choice=pick(r, "eligibility"))
    r = await say(app_client, sid, choice=pick(r, "BS Nursing"))
    assert "Matric" in r["messages"][0]["text"]
    r = await say(app_client, sid, text="950/1100")
    r = await say(app_client, sid, text="85")                     # a percentage, not option 85
    assert "entry test counts 50%" in r["messages"][0]["text"]
    r = await say(app_client, sid, choice=pick(r, "Not taken yet"))
    text = r["messages"][0]["text"]
    assert "✓ You are eligible" in text and "Your aggregate so far: 42.64% out of 50%" in text and "20 days left" in text

    r = await say(app_client, sid, choice=pick(r, "fee and scholarship"))
    r = await say(app_client, sid, choice=pick(r, "BS Nursing"))          # marks already known: straight to Hafiz
    assert "Hafiz" in r["messages"][0]["text"]
    r = await say(app_client, sid, choice=pick(r, "Yes"))
    r = await say(app_client, sid, choice=pick(r, "None of these"))
    text = r["messages"][0]["text"]
    assert "Tuition fee: Rs 90,000  − Rs 22,500" in text and "Only the largest one applies: 25%" in text
    assert "You would pay: Rs 77,500 (you save Rs 22,500)" in text and "processing fee is Rs 2,000" in text
    assert "Apply at the accounts office." in text


async def test_apply_with_email_code_documents_payment_receipt_and_status(app_client, db_session, admin_user):
    bsn, bba = await _programs(db_session)
    await _portal(db_session, bsn, bba)
    from app.admission_bot.models import BotFormField

    for f in (await db_session.execute(select(BotFormField))).scalars():
        f.rule = "required" if f.key in ("name", "program", "phone", "email", "cnic") else "off"
    await db_session.flush()

    r = await say(app_client, None, src="facebook")
    sid = r["session"]
    r = await say(app_client, sid, text="apply")
    r = await say(app_client, sid, text="hamza tariq")
    r = await say(app_client, sid, choice=pick(r, "BS Nursing"))
    r = await say(app_client, sid, text="+92 345 1234567")
    r = await say(app_client, sid, text="3520212345671")
    r = await say(app_client, sid, text="Hamza.Tariq@GMIAL.com")
    assert "6-digit code to ha" in r["messages"][0]["text"] and CODES[-1][0] == "hamza.tariq@gmail.com"     # typo fixed, lower-case
    r = await say(app_client, sid, text="000000")
    assert "isn't right" in r["messages"][0]["text"] and "4 tries left" in r["messages"][0]["text"]
    r = await say(app_client, sid, text=CODES[-1][1])
    assert r["messages"][0]["text"].startswith("Email confirmed ✓") and "Matric" in r["messages"][0]["text"]   # merit lists need both marks
    assert r["messages"][0]["input"] == "marks"
    r = await say(app_client, sid, text="950/1100")
    r = await say(app_client, sid, text="801/1100")
    text = r["messages"][0]["text"]
    assert "Hamza Tariq" in text and "0345-1234567" in text and "35202-1234567-1" in text and "hamza.tariq@gmail.com" in text
    r = await say(app_client, sid, choice=pick(r, "submit"))
    m = r["messages"][0]
    app = (await db_session.execute(select(BotApplication))).scalar_one()
    assert app.ref in m["text"] and app.email_verified and app.fee_due == 2000 and app.payment_status == "DUE" and app.source == ""
    assert (app.matric_pct, app.inter_pct) == (86.36, 72.82)                         # saved as numbers for merit lists
    assert m["upload"]["kind"] == "photo"
    assert (await db_session.execute(select(EmailOutbox).where(EmailOutbox.to_email == "hamza.tariq@gmail.com"))).scalars().first().subject.startswith(
        f"Application received: {app.ref}")

    up = await app_client.post(CHAT + "/upload", data={"session": sid}, files={"file": ("me.png", PNG, "image/png")})
    assert up.status_code == 200, up.text
    assert up.json()["messages"][0]["upload"]["kind"] == "cnic"
    bad = await app_client.post(CHAT + "/upload", data={"session": sid}, files={"file": ("x.exe", b"MZ\x90\x00", "application/octet-stream")})
    assert bad.status_code == 422
    r = await say(app_client, sid, choice=pick(up.json(), "Upload later"))
    text = r["messages"][0]["text"]
    assert "processing fee of Rs 2,000" in text and "0300-1112223 (Vertex Institute)" in text and "IBAN: PK00MEZN0001" in text
    r = await say(app_client, sid, choice=pick(r, "JazzCash"))
    r = await say(app_client, sid, text="12 345")
    assert "6 to 30 letters or digits" in r["messages"][0]["text"]
    r = await say(app_client, sid, text="tid 9876543210")
    assert r["messages"][0]["upload"]["kind"] == "payment"
    up = await app_client.post(CHAT + "/upload", data={"session": sid}, files={"file": ("pay.png", PNG, "image/png")})
    m = up.json()["messages"][0]
    assert "You're all set" in m["text"]
    url = next(u for u in m["urls"] if u)
    assert url.startswith(f"/api/v1/admission-bot/receipt/{app.ref}.pdf?k=")
    pay = (await db_session.execute(select(BotPayment))).scalar_one()
    assert pay.txn_id == "TID9876543210" and pay.method == "JAZZCASH" and pay.amount == 2000 and pay.screenshot_key
    await db_session.refresh(app)
    assert app.payment_status == "SUBMITTED"
    assert [d.kind for d in (await db_session.execute(select(BotDocument))).scalars()] == ["photo"]

    pdf = await app_client.get(url)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert (await app_client.get(url[:-4] + "0000")).status_code == 404               # a wrong key

    # later, from another device: reference + code to the email
    r = await say(app_client, None)
    sid2 = r["session"]
    r = await say(app_client, sid2, choice=pick(r, "Check my application"))
    r = await say(app_client, sid2, text=app.ref.lower())
    assert "sent a 6-digit code to ha" in r["messages"][0]["text"]
    r = await say(app_client, sid2, text=CODES[-1][1])
    m = r["messages"][0]
    assert "Status: Received, under review" in m["text"] and "Payment received, being checked" in m["text"]
    assert "• CNIC / B-form: missing" in m["text"] and "• Passport-size photo: received" in m["text"]
    r = await say(app_client, sid2, choice=pick(r, "Upload documents"))
    assert r["messages"][0]["upload"]["kind"] == "cnic"
    up = await app_client.post(CHAT + "/upload", data={"channel": "web", "session": sid2}, files={"file": ("cnic.pdf", b"%PDF-1.4\n%%EOF\n", "application/pdf")})
    assert up.status_code == 200, up.text
    assert sorted(d.kind for d in (await db_session.execute(select(BotDocument))).scalars()) == ["cnic", "photo"]


async def test_campaign_visit_and_live_chat(app_client, db_session):
    bsn, bba = await _programs(db_session)
    s = await _portal(db_session, bsn, bba, campaigns=[{"slug": "facebook", "name": "Facebook ads"}])
    r = await say(app_client, None, src="facebook")
    sid = r["session"]
    conv = (await db_session.execute(select(BotConversation))).scalar_one()
    assert conv.source == "facebook"
    r = await say(app_client, sid, choice=pick(r, "campus visit"))
    r = await say(app_client, sid, choice=1)
    r = await say(app_client, sid, choice=1)
    r = await say(app_client, sid, text="Ayesha Noor")
    r = await say(app_client, sid, text="03219998887")
    r = await say(app_client, sid, text="ayesha@example.com")
    assert "0321-9998887" in r["messages"][0]["text"]
    r = await say(app_client, sid, choice=pick(r, "Confirm"))
    assert r["messages"][0]["text"].startswith("Booked!")
    v = (await db_session.execute(select(BotVisit))).scalar_one()
    assert v.source == "facebook" and v.phone == "0321-9998887" and v.email == "ayesha@example.com"
    # per_slot 1: that slot is gone for the next person
    r2 = await say(app_client, None)
    r2 = await say(app_client, r2["session"], choice=pick(r2, "campus visit"))
    assert v.day.strftime("%a %d %b") not in r2["messages"][0]["options"]

    r = await say(app_client, sid, text="menu")
    r = await say(app_client, sid, choice=pick(r, "admission officer"))
    assert "Connecting you" in r["messages"][0]["text"]
    await db_session.refresh(conv)
    assert conv.live == "WAITING"
    r = await say(app_client, sid, text="Is hostel available for girls?")
    assert r["messages"] == []                                                       # no bot reply: the officer answers
    upd = await app_client.get(CHAT + "/updates", params={"session": sid})
    assert upd.json()["live"] == "WAITING" and upd.json()["messages"] == []
    s.admission = {**s.admission, "on": False}                                       # portal off: menu back to the simple bot
    await db_session.flush()
    r = await say(app_client, None)
    assert "Check my application" not in r["messages"][0]["options"]


# ------------------------------------------------------------------ the institute's side
API = "/api/v1/admission-bot/admin"


async def _ready_email(monkeypatch, ready=True):
    import app.notifications.email_service as es

    class Cfg:
        pass
    cfg = Cfg()
    cfg.ready = ready

    async def fake(db, fresh=False):
        return cfg
    monkeypatch.setattr(es, "load_config", fake)


async def test_setup_needs_email_and_adds_the_menu_items(app_client, db_session, admin_user, monkeypatch):
    from tests.integration.test_fees import _login_admin

    bsn, bba = await _programs(db_session)
    await _live(db_session)
    await _login_admin(app_client)
    await _ready_email(monkeypatch, ready=False)
    body = {"on": True, "fee": 1500, "programs": {str(bsn.id): {"min_inter": 60, "w_inter": 40, "w_matric": 10, "w_test": 50}},
            "documents": [{"key": "photo", "label": "Photo", "required": True}], "campaigns": [{"slug": "facebook", "name": "Facebook ads"}]}
    r = await app_client.put(API + "/portal", json=body)
    assert r.status_code == 422 and "Set up email first" in r.text
    await _ready_email(monkeypatch)
    bad = await app_client.put(API + "/portal", json={**body, "programs": {str(bsn.id): {"w_inter": 40, "w_matric": 10}}})
    assert bad.status_code == 422 and "add up to 100%" in bad.text
    r = await app_client.put(API + "/portal", json=body)
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["portal"]["on"] and got["portal"]["programs"][str(bsn.id)]["w_test"] == 50 and got["email_ready"]
    assert got["embed"].endswith('/static/js/admission-embed.js" async></script>') and {p["label"] for p in got["programs"]} >= {"BS Nursing (4 years)"}
    kinds = [i["kind"] for i in (await app_client.get(API + "/menu")).json()["items"]]
    assert kinds.index("merit") == kinds.index("fees") + 1 and "status" in kinds and "human" in kinds
    await app_client.put(API + "/portal", json=body)                                  # saving again adds nothing twice
    assert [i["kind"] for i in (await app_client.get(API + "/menu")).json()["items"]].count("merit") == 1
    cp = (await app_client.get(API + "/campaigns")).json()["campaigns"]
    assert cp[0]["slug"] == "facebook" and cp[0]["link"].endswith("/admissions-chat?src=facebook")
    qr = await app_client.get(API + "/campaigns/facebook/qr.png")
    assert qr.status_code == 200 and qr.content.startswith(b"\x89PNG")

    # Try it walks the whole form without real email: the stand-in code is 000000
    t = (await app_client.post(API + "/try", json={})).json()
    for step in ({"text": "apply"}, {"text": "Test Person"}, {"text": "Father"}, {"choice": 1}, {"text": "03001234567"}, {"text": "3520212345671"},
                 {"text": "test@example.com"}):
        t = (await app_client.post(API + "/try", json={"state": t["state"], **step})).json()
    assert any("type 000000" in n for n in t["notes"])
    t = (await app_client.post(API + "/try", json={"state": t["state"], "text": "000000"})).json()
    assert t["messages"][0]["text"].startswith("Email confirmed ✓")


async def test_office_checks_documents_and_payment_and_the_applicant_is_emailed(app_client, db_session, admin_user):
    from tests.integration.test_fees import _login_admin

    a = BotApplication(ref="ADM-2026-0007", name="Sara Ali", phone="0300-1234567", program="BS Nursing (4 years)", answers={}, channel="link",
                       status="NEW", notes="", email="sara@example.com", email_verified=True, fee_due=2000, payment_status="SUBMITTED")
    db_session.add(a)
    await db_session.flush()
    d = BotDocument(application_id=a.id, kind="photo", label="Passport-size photo", storage_key="x/none.png", filename="me.png", content_type="image/png",
                    size=10, status="PENDING", note="")
    p = BotPayment(application_id=a.id, amount=2000, method="EASYPAISA", txn_id="TID123456", status="SUBMITTED", note="")
    db_session.add_all([d, p])
    await db_session.flush()
    await _login_admin(app_client)
    det = (await app_client.get(f"{API}/applications/{a.id}/detail")).json()
    assert det["payments"][0]["txn_id"] == "TID123456" and det["documents"][0]["status"] == "PENDING" and det["receipt"].startswith("/api/v1/admission-bot/receipt/")
    assert (await app_client.get(API + "/applications?pay=SUBMITTED")).json()["to_confirm"] == 1

    r = await app_client.patch(f"{API}/documents/{d.id}", json={"status": "REJECTED"})
    assert r.status_code == 422                                                       # a reason is needed
    r = await app_client.patch(f"{API}/documents/{d.id}", json={"status": "REJECTED", "note": "The photo is blurred"})
    assert r.json()["status"] == "REJECTED"
    r = await app_client.patch(f"{API}/payments/{p.id}", json={"status": "CONFIRMED"})
    assert r.json()["payment_status"] == "PAID"
    r = await app_client.patch(f"{API}/applications/{a.id}", json={"status": "ADMITTED"})
    assert r.status_code == 200
    subjects = [m.subject for m in (await db_session.execute(select(EmailOutbox).where(EmailOutbox.to_email == "sara@example.com"))).scalars()]
    assert any(s.startswith("Please upload your Passport-size photo again") for s in subjects)
    assert any(s.startswith("Payment confirmed: ADM-2026-0007") for s in subjects)
    assert any(s.startswith("Application ADM-2026-0007: Admitted") for s in subjects)


async def test_live_chat_both_ways(app_client, db_session, admin_user):
    from tests.integration.test_fees import _login_admin

    bsn, bba = await _programs(db_session)
    await _portal(db_session, bsn, bba)
    r = await say(app_client, None)
    sid = r["session"]
    r = await say(app_client, sid, choice=pick(r, "admission officer"))
    r = await say(app_client, sid, text="Assalam o alaikum, is there a hostel?")      # "assalam" is a message here, not "menu"
    assert r["messages"] == [] and r["chat"]["mode"] == "live"
    first = (await app_client.get(CHAT + "/updates", params={"session": sid})).json()
    await _login_admin(app_client)
    chats = (await app_client.get(API + "/live")).json()
    assert chats["waiting"] == 1
    cid = chats["chats"][0]["id"]
    log = (await app_client.get(f"{API}/live/{cid}")).json()["messages"]
    assert log[-1] == {**log[-1], "from": "visitor", "text": "Assalam o alaikum, is there a hostel?"}
    assert (await app_client.post(f"{API}/live/{cid}", json={"text": "Yes, for girls and boys."})).json()["live"] == "ACTIVE"
    upd = (await app_client.get(CHAT + "/updates", params={"session": sid, "after": first["last"]})).json()
    assert [m["text"] for m in upd["messages"]] == ["Yes, for girls and boys."] and upd["live"] == "ACTIVE"
    await app_client.post(f"{API}/live/{cid}/end")
    upd = (await app_client.get(CHAT + "/updates", params={"session": sid, "after": upd["last"]})).json()
    assert upd["live"] == "ENDED" and "ended the chat" in upd["messages"][0]["text"]


async def test_embedded_chat_page_may_be_framed_only_with_embed(app_client, db_session):
    s = await _live(db_session)
    s.public_link = True
    await db_session.flush()
    plain = await app_client.get("/admissions-chat")
    assert plain.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in plain.headers["content-security-policy"]
    em = await app_client.get("/admissions-chat?embed=1")
    assert "x-frame-options" not in em.headers and "frame-ancestors *" in em.headers["content-security-policy"] and "x-embeddable" not in em.headers
    assert 'data-embed="1"' in em.text and "abc-embed-body" in em.text
    assert (await app_client.get("/")).headers["x-frame-options"] == "DENY"


async def test_codes_are_limited_so_nobody_floods_an_inbox(app_client, db_session):
    bsn, bba = await _programs(db_session)
    await _portal(db_session, bsn, bba)
    db_session.add(BotApplication(ref="ADM-2026-0042", name="Sara", phone="0300-1234567", program="", answers={}, channel="web", status="NEW", notes="",
                                  email="sara@example.com", email_verified=True))
    await db_session.flush()
    r = await say(app_client, None)
    sid = r["session"]
    r = await say(app_client, sid, choice=pick(r, "Check my application"))
    r = await say(app_client, sid, text="ADM-2026-0042")
    for _ in range(4):
        r = await say(app_client, sid, choice=pick(r, "Send the code again"))
    assert len(CODES) == 5
    r = await say(app_client, sid, choice=pick(r, "Send the code again"))
    assert len(CODES) == 5 and "Too many codes" in r["messages"][0]["text"]


async def test_bank_challan_in_the_portals_format_and_paid_at_the_bank(app_client, db_session):
    import io

    from pypdf import PdfReader

    bsn, bba = await _programs(db_session)
    await _portal(db_session, bsn, bba, challan_days=5)
    from app.admission_bot.models import BotFormField

    for f in (await db_session.execute(select(BotFormField))).scalars():
        f.rule = "required" if f.key in ("name", "program", "phone", "email") else "off"
    await db_session.flush()
    r = await say(app_client, None)
    sid = r["session"]
    r = await say(app_client, sid, text="apply")
    r = await say(app_client, sid, text="sana ali")
    r = await say(app_client, sid, choice=pick(r, "Business Administration"))
    r = await say(app_client, sid, text="0301-7654321")
    r = await say(app_client, sid, text="sana.ali@gmail.com")
    r = await say(app_client, sid, text=CODES[-1][1])
    for _ in range(3):                                              # marks the merit list needs
        if r["messages"][-1].get("input") != "marks":
            break
        r = await say(app_client, sid, text="800/1100")
    r = await say(app_client, sid, choice=pick(r, "submit"))
    app = (await db_session.execute(select(BotApplication))).scalar_one()
    mail = (await db_session.execute(select(EmailOutbox).where(EmailOutbox.to_email == "sana.ali@gmail.com", EmailOutbox.subject.like("Application received%")))).scalar_one()
    assert f"/api/v1/admission-bot/challan/{app.ref}.pdf?k=" in mail.body_text            # the challan link in the email
    while r["messages"][-1].get("upload"):                          # skip the documents for now
        r = await say(app_client, sid, choice=pick(r, "Upload later"))
    m = r["messages"][-1]
    assert "Bank challan: download it below" in m["text"]
    i = m["options"].index("Download fee challan (PDF)")
    url = m["urls"][i]
    assert url.startswith(f"/api/v1/admission-bot/challan/{app.ref}.pdf?k=")
    pdf = await app_client.get(url)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    text = PdfReader(io.BytesIO(pdf.content)).pages[0].extract_text()
    for want in ("FEE CHALLAN", "BANK COPY", "INSTITUTE COPY", "STUDENT COPY", app.ref, "Sana Ali", "Admission processing fee", "Rs. 1,500.00",
                 "Meezan Bank", "Account no.: 0101-123", "IBAN: PK00MEZN0001", (institute_today() + timedelta(days=5)).strftime("%d %b %Y"),
                 "Then send a photo of your stamped copy in the admissions chat."):
        assert want in text, want
    assert "1LINK" not in text                                     # it is not payable by consumer number through 1Bill
    assert (await app_client.get(url[:-4] + "0000")).status_code == 404
    r = await say(app_client, sid, choice=pick(r, "I paid the challan at the bank"))
    assert "stamped or wrote on your copy" in r["messages"][0]["text"]
    r = await say(app_client, sid, text="DS-0042-7781")
    assert r["messages"][0]["upload"] == {"kind": "payment", "label": "Stamped challan", "accept": "image/jpeg,image/png,application/pdf"}
    up = await app_client.post(CHAT + "/upload", data={"session": sid}, files={"file": ("challan.png", PNG, "image/png")})
    assert up.status_code == 200, up.text
    pay = (await db_session.execute(select(BotPayment))).scalar_one()
    assert (pay.method, pay.txn_id, pay.amount) == ("CHALLAN", "DS-0042-7781", 1500) and pay.screenshot_key


async def test_no_bank_account_means_no_challan(app_client, db_session):
    from app.admission_bot import receipt
    from app.core.config import settings

    bsn, bba = await _programs(db_session)
    s = await _portal(db_session, bsn, bba)
    s.admission = {**s.admission, "accounts": {"jazzcash": {"number": "0300-1112223", "title": "Vertex"}}}
    await db_session.flush()
    old = settings.bank_account_no, settings.bank_name
    settings.bank_account_no, settings.bank_name = "", ""
    try:
        from app.admission_bot import applicant

        assert receipt.challan_bank(applicant.setup_of(s)) == []
        a = BotApplication(ref="ADM-NB-1", name="X", phone="0300-1234567", program="BBA", answers={}, channel="web", status="NEW", notes="", fee_due=1500)
        db_session.add(a)
        await db_session.flush()
        r = await app_client.get(f"/api/v1/admission-bot/challan/{a.ref}.pdf?k={applicant.receipt_key(a.id)}")
        assert r.status_code == 404
    finally:
        settings.bank_account_no, settings.bank_name = old
