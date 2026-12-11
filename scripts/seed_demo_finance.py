"""Add sample FEES, FINANCE (expenses, income, budgets), PAYROLL and STORE data to a DEMO site that already has students
and staff -- for example a demo whose programs and students were typed in by hand -- so the accounts office, finance
reports, payroll and store pages have something to show.

    python scripts/seed_demo_finance.py

On a server:  docker compose -p <site> exec -T app python scripts/seed_demo_finance.py

* Runs only where APP_ENV is not production, or on a demo site (DEMO_SITE=true).
* Only ADDS: nothing already there is changed or deleted. A part that already has data of its own is skipped (fees when
  any fee is charged, finance when any expense is recorded, payroll when any payroll exists, store when any store item
  exists), so running it twice adds nothing the second time.
* Staff with no salary yet get one (teachers Rs 85,000, others Rs 45,000) so payroll has something to work out.
* No SMS or email leaves the site: messages this script would queue (fee receipts, payslips) are never sent.
* Everything goes through the same API the screens use, signed in as a temporary administrator that is switched off at
  the end (the real administrator's password is never touched).
NEVER run against a real institute.
"""
from __future__ import annotations

import asyncio
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select

from app.accounts.models import Expense
from app.core.clock import institute_today
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.employees.models import Employee, EmployeeStatus
from app.fees.models import FeeAssignment
from app.inventory.models import StockItem
from app.main import app
from app.payroll.models import PayrollRun
from app.students.models import Student, StudentStatus

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seed_demo_data import BOT, DEMO_URL, _ok, _switch_off_bot  # noqa: E402

F = "/api/v1/fees"
AC = "/api/v1/accounts"
PO = "/api/v1/purchases"
INV = "/api/v1/inventory"


def _rows(body):
    return body["items"] if isinstance(body, dict) and "items" in body else body


def _months_back(d: date, n: int) -> date:
    y, m = d.year, d.month - n
    while m <= 0:
        y, m = y - 1, m + 12
    return date(y, m, 1)


async def _count(model) -> int:
    async with AsyncSessionLocal() as s:
        return (await s.execute(select(func.count()).select_from(model))).scalar_one()


# ---------------------------------------------------------------------------------------------------------------- fees
async def fees(c: AsyncClient, today: date) -> None:
    if await _count(FeeAssignment):
        print("Fees: already has fees -- skipped")
        return
    async with AsyncSessionLocal() as s:
        n_students = (await s.execute(select(func.count()).select_from(Student).where(Student.status == StudentStatus.ACTIVE))).scalar_one()
    if not n_students:
        print("Fees: no students yet -- skipped")
        return
    terms = _rows((await c.get("/api/v1/academics/academic-terms")).json())
    current = [t for t in terms if t.get("start_date") and t["start_date"] <= str(today)]
    term = (max(current, key=lambda t: t["start_date"]) if current else (terms[0] if terms else None))
    label = term["label"] if term else f"Fall {today.year}"
    start = date.fromisoformat(term["start_date"]) if term and term.get("start_date") else _months_back(today, 2)
    print(f"Fees for {n_students} students, term {label}")

    types = {t["code"]: t["id"] for t in _rows((await c.get(f"{F}/types")).json())}
    for code, name in (("TUITION", "Tuition fee"), ("ADMISSION", "Admission fee"), ("EXAM", "Examination fee")):
        if code not in types:
            r = await c.post(f"{F}/types", json={"code": code, "name": name})
            if _ok(r, f"fee type {code}"):
                types[code] = r.json()["id"]
    # tuition in 3 monthly instalments from the start of the term (the first ones are due/overdue now); one-off exam fee
    made: dict[str, str] = {}
    plans = [("TUITION", f"Tuition fee - {label}", 90000, 3, start), ("EXAM", f"Examination fee - {label}", 5000, 1, _months_back(today, 0))]
    for code, name, total, count, frm in plans:
        if code not in types:
            continue
        r = await c.post(f"{F}/structures", json={"fee_type_id": types[code], "name": name, "term_label": label, "total_amount": total,
                                                  "installment_count": count, "installment_interval_months": 1, "effective_from": str(frm),
                                                  "late_fee_per_day": 50 if code == "TUITION" else None})
        if _ok(r, name) and _ok(await c.post(f"{F}/structures/{r.json()['id']}/activate"), f"activate {name}"):
            made[code] = r.json()["id"]

    async with AsyncSessionLocal() as s:
        rows = (await s.execute(select(FeeAssignment.id, FeeAssignment.fee_structure_id).order_by(FeeAssignment.id))).all()
    assignments = [{"id": str(i), "structure": str(sid)} for i, sid in rows]
    tuition = [a for a in assignments if a["structure"] == made.get("TUITION")]
    exams = [a for a in assignments if a["structure"] == made.get("EXAM")]
    methods = ["CASH", "BANK_DEPOSIT", "ONLINE_TRANSFER", "CASH"]
    paid = 0
    for i, a in enumerate(tuition):
        share = i % 10
        amount = 90000 if share < 3 else 60000 if share < 5 else 30000 if share < 7 else 15000 if share < 8 else 0   # all / two / one / part / nothing
        if amount:
            r = await c.post(f"{F}/assignments/{a['id']}/payments",
                             json={"amount": amount, "description": "Paid at the accounts office", "method": methods[i % len(methods)],
                                   "reference": None if methods[i % len(methods)] == "CASH" else f"HBL-{400000 + i * 7}"})
            paid += _ok(r, "tuition payment")
    for i, a in enumerate(exams):
        if i % 2 == 0:
            paid += _ok(await c.post(f"{F}/assignments/{a['id']}/payments", json={"amount": 5000, "description": "Exam fee", "method": "CASH"}), "exam payment")
    print(f"  {len(assignments)} fees charged, {paid} payments recorded; the rest are due or overdue")


# ------------------------------------------------------------------------------------------------------------- finance
EXPENSES = [  # category, title, amount, days ago, method, vendor
    ("Utilities (electricity, gas, water)", "Electricity bill (LESCO)", 148500, 70, "BANK_TRANSFER", None),
    ("Utilities (electricity, gas, water)", "Gas bill (SNGPL)", 18400, 68, "BANK_TRANSFER", None),
    ("Rent", "Building rent", 350000, 66, "CHEQUE", None),
    ("IT and internet", "Internet - 100 Mbps fibre", 24000, 60, "BANK_TRANSFER", "Nayatel Business"),
    ("Stationery and supplies", "Printer paper and toner", 32750, 55, "CASH", "Al-Noor Stationers"),
    ("Repairs and maintenance", "AC servicing (12 units)", 42000, 48, "CASH", "Cool Tech Services"),
    ("Utilities (electricity, gas, water)", "Electricity bill (LESCO)", 162300, 40, "BANK_TRANSFER", None),
    ("Rent", "Building rent", 350000, 36, "CHEQUE", None),
    ("Events and activities", "Orientation day refreshments", 56000, 30, "CASH", None),
    ("Transport and fuel", "Van fuel", 38500, 25, "CASH", None),
    ("Marketing and advertising", "Admissions banners and newspaper ad", 85000, 21, "BANK_TRANSFER", None),
    ("Books and library", "Reference books for the library", 64200, 15, "CHEQUE", "Ilmi Book House"),
    ("Utilities (electricity, gas, water)", "Electricity bill (LESCO)", 155900, 10, "BANK_TRANSFER", None),
    ("Rent", "Building rent", 350000, 6, "CHEQUE", None),
    ("Repairs and maintenance", "Plumbing - washrooms", 12800, 3, "CASH", None),
]
INCOME = [("Canteen and cafeteria", "Canteen contractor - monthly rent", 60000, 62, "BANK_TRANSFER"),
          ("Donations and grants", "Alumni association - scholarship fund", 250000, 45, "CHEQUE"),
          ("Canteen and cafeteria", "Canteen contractor - monthly rent", 60000, 32, "BANK_TRANSFER"),
          ("Exam and other fees", "Transcript and certificate fees", 18500, 20, "CASH"),
          ("Canteen and cafeteria", "Canteen contractor - monthly rent", 60000, 2, "BANK_TRANSFER")]
BUDGETS = {"Utilities (electricity, gas, water)": 1800000, "Rent": 4200000, "Repairs and maintenance": 300000, "Stationery and supplies": 250000,
           "IT and internet": 300000, "Marketing and advertising": 500000, "Events and activities": 400000, "Books and library": 350000}
VENDORS = ["Nayatel Business", "Al-Noor Stationers", "Cool Tech Services", "Ilmi Book House", "Zeeshan Furniture", "Hi-Tech Computers"]


async def _vendors(c: AsyncClient) -> dict[str, str]:
    have = {v["name"]: v["id"] for v in _rows((await c.get(f"{AC}/vendors")).json())}
    for name in VENDORS:
        if name not in have:
            r = await c.post(f"{AC}/vendors", json={"name": name, "phone": "042-35000000", "address": "Lahore"})
            if _ok(r, f"vendor {name}"):
                have[name] = r.json()["id"]
    return have


async def finance(c: AsyncClient, today: date, vendors: dict[str, str]) -> None:
    if await _count(Expense):
        print("Finance: already has expenses -- skipped")
        return
    print("Finance: expenses, other income and this year's budgets")
    cats = {(x["kind"], x["name"]): x["id"] for x in (await c.get(f"{AC}/categories")).json()}
    n = 0
    for cat, title, amount, ago, method, vendor in EXPENSES:
        cid = cats.get(("EXPENSE", cat))
        if not cid:
            continue
        data = {"category_id": cid, "title": title, "amount": str(amount), "expense_date": str(today - timedelta(days=ago)), "payment_method": method}
        if method != "CASH":
            data["reference_no"] = f"{'CHQ' if method == 'CHEQUE' else 'TRX'}-{100000 + ago * 37 + amount % 997}"
        if vendor and vendors.get(vendor):
            data["vendor_id"] = vendors[vendor]
        n += _ok(await c.post(f"{AC}/expenses", data=data), f"expense {title}")
    for cat, who, amount, ago, method in INCOME:
        cid = cats.get(("INCOME", cat))
        if cid:
            n += _ok(await c.post(f"{AC}/income", json={"category_id": cid, "received_from": who, "amount": amount,
                                                        "income_date": str(today - timedelta(days=ago)), "payment_method": method,
                                                        "reference_no": None if method == "CASH" else f"REF-{200000 + ago * 41}"}), f"income {who}")
    fy = today.year if today.month >= 7 else today.year - 1
    for cat, amount in BUDGETS.items():
        cid = cats.get(("EXPENSE", cat))
        if cid:
            n += _ok(await c.put(f"{AC}/budgets", json={"fy": fy, "category_id": cid, "amount": amount, "note": "Sample budget"}), f"budget {cat}")
    print(f"  {n} entries")


# ------------------------------------------------------------------------------------------------------------- payroll
async def payroll(c: AsyncClient, today: date) -> None:
    if await _count(PayrollRun):
        print("Payroll: already has payroll -- skipped")
        return
    async with AsyncSessionLocal() as s:
        from app.employees.models import EmployeeSalaryHistory, JobRole

        paid = set((await s.execute(select(EmployeeSalaryHistory.employee_id).where(EmployeeSalaryHistory.effective_to.is_(None),
                                                                                    EmployeeSalaryHistory.base_salary > 0))).scalars().all())
        staff = [(e.id, 1 if e.id in paid else 0, title or "") for e, title in (await s.execute(
            select(Employee, JobRole.title).join(JobRole, JobRole.id == Employee.job_role_id).where(Employee.status == EmployeeStatus.ACTIVE))).all()]
    if not staff:
        print("Payroll: no staff yet -- skipped")
        return
    print(f"Payroll for {len(staff)} staff")
    set_from = _months_back(today, 3)
    for emp_id, salary, title in staff:
        if not salary or float(salary) <= 0:
            amount = 85000 if any(w in title.lower() for w in ("lectur", "teacher", "professor", "instructor")) else 45000
            _ok(await c.post(f"/api/v1/employees/{emp_id}/salary", json={"amount": amount, "effective_from": str(set_from),
                                                                         "reason": "Sample salary for the demo"}), "salary")
    last = _months_back(today, 1)
    r = await c.post("/api/v1/payroll/runs", json={"month": str(last)})
    if _ok(r, f"payroll {last:%B %Y}"):
        run = r.json()["id"] if "id" in r.json() else r.json()["run"]["id"]
        done = (_ok(await c.post(f"/api/v1/payroll/runs/{run}/submit"), "submit") and _ok(await c.post(f"/api/v1/payroll/runs/{run}/approve"), "approve")
                and _ok(await c.post(f"/api/v1/payroll/runs/{run}/pay", json={"payment_method": "BANK_TRANSFER", "paid_date": str(today.replace(day=1)),
                                                                              "reference_no": "Salary transfer"}), "pay"))
        print(f"  {last:%B %Y}: " + ("paid" if done else "prepared"))
    r = await c.post("/api/v1/payroll/runs", json={"month": str(today.replace(day=1))})
    if _ok(r, f"payroll {today:%B %Y}"):
        print(f"  {today:%B %Y}: draft, ready to check and submit")


# --------------------------------------------------------------------------------------------------------------- store
ITEMS = [  # code, name, category, unit, sale price, reorder level, opening qty, unit cost
    ("ST-001", "A4 paper (ream)", "Stationery", "ream", None, 20, 85, 1250),
    ("ST-002", "Whiteboard marker", "Stationery", "piece", None, 50, 240, 110),
    ("ST-003", "Register (200 pages)", "Stationery", "piece", 350, 15, 60, 220),
    ("ST-004", "Printer toner 85A", "Stationery", "piece", None, 5, 4, 6500),
    ("LB-001", "Lab coat", "Uniform", "piece", 1500, 20, 45, 950),
    ("LB-002", "Disposable gloves (box of 100)", "Lab", "box", None, 10, 32, 1100),
    ("LB-003", "Dissection kit", "Lab", "kit", 2800, 10, 18, 1900),
    ("CL-001", "Hand sanitizer (500 ml)", "Cleaning", "bottle", None, 12, 9, 480),
    ("CL-002", "Floor cleaner (5 L)", "Cleaning", "can", None, 6, 14, 1350),
    ("IT-001", "USB keyboard", "IT", "piece", None, 5, 12, 1800),
]
ISSUES = [("ST-001", 25, "Administration office"), ("ST-002", 80, "Faculty room"), ("LB-002", 10, "Anatomy lab"),
          ("CL-001", 6, "Reception"), ("ST-004", 2, "Accounts office"), ("CL-002", 4, "Housekeeping")]


async def store(c: AsyncClient, today: date, vendors: dict[str, str]) -> None:
    if await _count(StockItem):
        print("Store: already has items -- skipped")
        return
    print("Store: items with stock, purchases at each stage, items issued")
    ids: dict[str, str] = {}
    for code, name, cat, unit, price, reorder, qty, cost in ITEMS:
        r = await c.post(f"{INV}/items", json={"code": code, "name": name, "category": cat, "unit": unit, "sale_price": price,
                                              "reorder_level": reorder, "is_returnable": False, "opening_quantity": qty, "opening_unit_cost": cost})
        if _ok(r, f"item {name}"):
            ids[code] = r.json()["id"]
    for code, qty, dept in ISSUES:
        if ids.get(code):
            _ok(await c.post(f"{INV}/issue", json={"item_id": ids[code], "quantity": qty, "party_type": "DEPARTMENT", "department": dept,
                                                   "charge_mode": "FREE", "reason": "Monthly supply"}), f"issue {code}")
    async with AsyncSessionLocal() as s:
        st = (await s.execute(select(Student.id).where(Student.status == StudentStatus.ACTIVE).order_by(Student.roll_number).limit(3))).scalars().all()
    for i, sid in enumerate(st):
        code = ("LB-001", "ST-003", "LB-003")[i]
        if ids.get(code):
            mode = "PAID_NOW" if i != 1 else "ADD_TO_DUES"
            body = {"item_id": ids[code], "quantity": 1, "party_type": "STUDENT", "party_id": str(sid), "charge_mode": mode, "reason": "Bought from the store"}
            if mode == "PAID_NOW":
                body["payment_method"] = "CASH"
            _ok(await c.post(f"{INV}/issue", json=body), f"sale {code}")

    purchases = [  # title, items, how far, vendor
        ("Toner for office printers", [("Printer toner 85A", 10, 6500)], "stocked", "Hi-Tech Computers"),
        ("Hand sanitizer for all floors", [("Hand sanitizer (500 ml)", 48, 470)], "received", "Al-Noor Stationers"),
        ("Chairs for classroom 4", [("Student chair with writing pad", 40, 6800)], "ordered", "Zeeshan Furniture"),
        ("Projector for the seminar hall", [("Multimedia projector", 1, 165000), ("Projector screen", 1, 18000)], "requested", None),
    ]
    for title, lines, stage, vendor in purchases:
        r = await c.post(PO, json={"title": title, "justification": "Needed for day-to-day work this term.", "needed_by": str(today + timedelta(days=14)),
                                   "items": [{"description": d, "quantity": q, "estimated_unit_price": p} for d, q, p in lines]})
        if not _ok(r, f"purchase {title}"):
            continue
        po = r.json()
        if stage == "requested":
            continue
        if not _ok(await c.post(f"{PO}/{po['id']}/approve"), "approve purchase") or not vendors.get(vendor):
            continue
        if not _ok(await c.post(f"{PO}/{po['id']}/order", json={"vendor_id": vendors[vendor], "expected_delivery": str(today + timedelta(days=7))}), "order"):
            continue
        if stage == "ordered":
            continue
        items = (await c.get(f"{PO}/{po['id']}")).json()["items"]
        got = [{"item_id": it["id"], "received_quantity": it["quantity"], "actual_unit_price": it["estimated_unit_price"]} for it in items]
        if not _ok(await c.post(f"{PO}/{po['id']}/receive", json={"invoice_no": f"INV-{today:%y%m}-{len(title)}", "lines": got}), "receive"):
            continue
        _ok(await c.post(f"{PO}/{po['id']}/pay", data={"payment_method": "CHEQUE", "reference_no": f"CHQ-{len(title):04d}", "paid_date": str(today)}), "pay purchase")
        if stage == "stocked":
            stock = {"lines": [{"purchase_item_id": it["id"], "stock_item_id": ids.get("ST-004")} for it in items]}
            _ok(await c.post(f"{INV}/purchases/{po['id']}/receive", json=stock), "into stock")


# ---------------------------------------------------------------------------------------------------------------- main
async def _bot_account() -> str:
    """A temporary administrator for this script only (switched off at the end); adds nothing else."""
    import secrets

    from app.auth.models import Role, User, UserRole
    from app.auth.permissions import Roles
    from app.core.security import hash_password

    pw = secrets.token_urlsafe(18) + "Aa1!"
    async with AsyncSessionLocal() as s:
        role = (await s.execute(select(Role).where(Role.code == Roles.ADMIN))).scalar_one()
        bot = (await s.execute(select(User).where(User.username == BOT))).scalar_one_or_none()
        if bot is None:
            bot = User(username=BOT, password_hash=hash_password(pw), must_change_password=False, is_active=True)
            s.add(bot)
            await s.flush()
            s.add(UserRole(user_id=bot.id, role_id=role.id))
        else:
            bot.password_hash, bot.is_active, bot.must_change_password = hash_password(pw), True, False
        await s.commit()
    return pw


def _no_messages() -> None:
    """Nothing this script does may text or email anyone (a demo's people may have real numbers)."""
    from app.sms.service import SmsService

    async def _none(*_a, **_k):
        return None
    for name in dir(SmsService):
        if name.startswith("queue"):
            setattr(SmsService, name, _none)
    import app.notifications.email_service as es
    es.queue_for_notification = _none
    es.queue_admin_copies = _none


async def _drop_queued(since: datetime) -> None:
    """Belt and braces: anything queued anyway while this script ran is removed before the sender picks it up."""
    from app.notifications.email_models import EmailOutbox
    from app.sms.models import SmsMessage, SmsStatus

    async with AsyncSessionLocal() as s:
        a = (await s.execute(delete(SmsMessage).where(SmsMessage.created_at >= since, SmsMessage.status == SmsStatus.QUEUED))).rowcount
        b = (await s.execute(delete(EmailOutbox).where(EmailOutbox.created_at >= since, EmailOutbox.status == "PENDING"))).rowcount
        await s.commit()
    if a or b:
        print(f"({a} SMS and {b} emails this would have sent were removed)")


async def main() -> None:
    import logging

    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.disable(logging.WARNING)          # the app's own warnings for refused steps: this script prints its own "!!" line
    if settings.app_env == "production" and not settings.demo_site:
        raise SystemExit("Refusing to add sample data to a real institute (APP_ENV=production and DEMO_SITE is not true).")
    settings.two_factor_required_for_admins = 0
    _no_messages()
    since = datetime.now(timezone.utc) - timedelta(seconds=5)
    bot_pw = await _bot_account()
    today = institute_today()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url=DEMO_URL, timeout=120) as c:
            r = await c.post("/api/v1/auth/login", json={"username": BOT, "password": bot_pw})
            assert r.status_code == 200, r.text
            await fees(c, today)
            vendors = await _vendors(c)
            await finance(c, today, vendors)
            await payroll(c, today)
            await store(c, today, vendors)
    finally:
        await _switch_off_bot()
        await _drop_queued(since)
    print("\nDone. Open Accounts, Finance reports, Payroll and Store to see the sample data.")


if __name__ == "__main__":
    asyncio.run(main())
