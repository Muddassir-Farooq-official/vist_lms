"""Accounts office reports (Report centre, groups "Accounts" and "Fees"):

  * Collections by fee type   money received per fee type (and hostel / transport / fines) by month, day, program or method
  * Bank book                 every non-cash receipt and payment (bank deposit, online, cheque, 1Bill) with a running total
  * Receipt register          every fee and fine receipt in number order: valid or cancelled, and any gap in the numbers
  * Receivables ageing        what is overdue, by program and semester, aged 1-30 / 31-60 / 61-90 / 90+ days
  * Concessions register      scholarships and discounts taken off fees, by fee type and month

All follow program limits (Access control): someone limited to some programs sees only those programs' students.
Money is counted on the day it moved (the payment date given, else the day it was recorded), the same as the day
book, the cash book and the collection report, so the figures agree with them.
"""
from __future__ import annotations

import re
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from app.core.clock import institute_today
from app.core.config import settings

METHOD_LABEL = {"CASH": "Cash", "BANK_DEPOSIT": "Bank deposit", "ONLINE_TRANSFER": "Online transfer", "CHEQUE": "Cheque", "ONE_BILL": "1Bill",
                "ONLINE": "1Bill / online", "BANK_TRANSFER": "Bank transfer"}
FINE_COLUMN = {"HOSTEL": "Hostel / mess", "TRANSPORT": "Transport"}            # other kinds: "Fines & other charges"


def fy_start(today: date | None = None) -> date:
    today = today or institute_today()
    m = int(settings.financial_year_start_month or 7)
    return date(today.year if today.month >= m else today.year - 1, m, 1)


def _period(params: dict) -> tuple[date, date]:
    from app.core.exceptions import ValidationAppError
    from app.reports.center import _date

    to = _date(params.get("to_date"), institute_today())
    frm = _date(params.get("from_date"), fy_start(to))
    if to < frm:
        raise ValidationAppError("The end date is before the start date.")
    if (to - frm).days > 3700:
        raise ValidationAppError("Choose a period of at most ten years.")
    return frm, to


def _method(v) -> str:
    v = str(getattr(v, "value", v) or "CASH").upper().replace("PAYMENTMETHOD.", "")
    return v


async def _student_limit(center, user):
    """(program ids, student ids) someone is limited to; (None, None) when not limited."""
    from app.access.scope import student_ids_in_programs

    progs = await center._fee_programs(user)
    return (progs, await student_ids_in_programs(center.session, user)) if progs is not None else (None, None)


# ====================================================================== collections by fee type
async def collections_by_fee_type(center, params: dict, user) -> dict:
    from app.fees import money as m
    from app.fees.models import FeeAssignment, FeeLedgerEntry, FeeStructure, FeeType, PayerType
    from app.fines.models import Fine, FinePaymentReversal, FineStatus
    from app.programs.models import Program
    from app.reports.center import col, table
    from app.students.models import Student

    frm, to = _period(params)
    rows_by = params.get("rows") or "month"
    want = params.get("method") or ""                      # "" all, CASH, NONCASH
    _progs, sids = await _student_limit(center, user)

    original = aliased(FeeLedgerEntry)
    method = func.coalesce(FeeLedgerEntry.payment_method, original.payment_method)
    q = (select(m.money_day(), FeeType.name, method, Program.code, Student.current_semester, m.signed_amount())
         .join(FeeAssignment, FeeAssignment.id == FeeLedgerEntry.fee_assignment_id)
         .join(FeeStructure, FeeStructure.id == FeeAssignment.fee_structure_id).join(FeeType, FeeType.id == FeeStructure.fee_type_id)
         .outerjoin(original, original.id == FeeLedgerEntry.related_entry_id)
         .outerjoin(Student, (Student.id == FeeAssignment.payer_id) & (FeeAssignment.payer_type == PayerType.STUDENT))
         .outerjoin(Program, Program.id == Student.program_id)
         .where(m.moves_money(), m.money_day() >= frm, m.money_day() <= to))
    if sids is not None:
        q = q.where(FeeAssignment.payer_id.in_(sids or {None}))
    moves = [(d, ft, _method(mt), pc, sem, float(a or 0)) for d, ft, mt, pc, sem, a in (await center.session.execute(q)).all()]

    # hostel / transport / fines collected (and taken back when a payment was reversed)
    paid_day = func.coalesce(Fine.paid_on, func.date(func.timezone(settings.institute_timezone, Fine.resolved_at)))
    fq = (select(paid_day, Fine.source, Fine.payment_method, Program.code, Student.current_semester, Fine.amount)
          .outerjoin(Student, Student.id == Fine.payer_id).outerjoin(Program, Program.id == Student.program_id)
          .where(Fine.status == FineStatus.PAID, paid_day >= frm, paid_day <= to))
    rq = (select(FinePaymentReversal.reversed_on, Fine.source, FinePaymentReversal.payment_method, Program.code, Student.current_semester, FinePaymentReversal.amount)
          .join(Fine, Fine.id == FinePaymentReversal.fine_id)
          .outerjoin(Student, Student.id == Fine.payer_id).outerjoin(Program, Program.id == Student.program_id)
          .where(FinePaymentReversal.reversed_on >= frm, FinePaymentReversal.reversed_on <= to))
    rq2 = (select(FinePaymentReversal.paid_on, Fine.source, FinePaymentReversal.payment_method, Program.code, Student.current_semester, FinePaymentReversal.amount)
           .join(Fine, Fine.id == FinePaymentReversal.fine_id)
           .outerjoin(Student, Student.id == Fine.payer_id).outerjoin(Program, Program.id == Student.program_id)
           .where(FinePaymentReversal.paid_on >= frm, FinePaymentReversal.paid_on <= to))
    if sids is not None:
        fq, rq, rq2 = (x.where(Fine.payer_id.in_(sids or {None})) for x in (fq, rq, rq2))
    for d, src, mt, pc, sem, a in (await center.session.execute(fq)).all():
        moves.append((d, FINE_COLUMN.get(src.value, "Fines & other charges"), _method(mt), pc, sem, float(a or 0)))
    # a reversed fine payment: it was received on its day (no longer PAID, so add it back) and taken back on another
    for d, src, mt, pc, sem, a in (await center.session.execute(rq2)).all():
        moves.append((d, FINE_COLUMN.get(src.value, "Fines & other charges"), _method(mt), pc, sem, float(a or 0)))
    for d, src, mt, pc, sem, a in (await center.session.execute(rq)).all():
        moves.append((d, FINE_COLUMN.get(src.value, "Fines & other charges"), _method(mt), pc, sem, -float(a or 0)))

    if want == "CASH":
        moves = [x for x in moves if x[2] == "CASH"]
    elif want == "NONCASH":
        moves = [x for x in moves if x[2] != "CASH"]

    def key(x):
        d, _ft, mt, pc, sem, _a = x
        if rows_by == "day":
            return (d.isoformat(), f"{d:%a %d %b %Y}")
        if rows_by == "program":
            return ((pc or "~staff") + f"{sem or 0:02d}", f"{pc} — semester {sem}" if pc else "Staff and others")
        if rows_by == "method":
            return (mt, METHOD_LABEL.get(mt, mt.title()))
        ms = date(d.year, d.month, 1)
        return (ms.isoformat(), f"{ms:%B %Y}")

    heads = sorted({x[1] for x in moves if x[1] not in ("Hostel / mess", "Transport", "Fines & other charges")})
    heads += [h for h in ("Hostel / mess", "Transport", "Fines & other charges") if any(x[1] == h for x in moves)]
    slot = {h: f"c{i}" for i, h in enumerate(heads)}
    grid: dict = {}
    for x in moves:
        k, label = key(x)
        r = grid.setdefault(k, {"label": label, "total": 0.0, **{v: 0.0 for v in slot.values()}})
        r[slot[x[1]]] = round(r[slot[x[1]]] + x[5], 2)
        r["total"] = round(r["total"] + x[5], 2)
    rows = [grid[k] for k in sorted(grid)]
    first = {"month": "Month", "day": "Day", "program": "Program and semester", "method": "Paid by"}.get(rows_by, "Month")
    columns = [col("label", first)] + [col(slot[h], h, "money", True) for h in heads] + [col("total", "Total received", "money", True)]
    return table(columns, rows, subtitle=f"{frm:%d %b %Y} – {to:%d %b %Y}" + {"CASH": " · cash only", "NONCASH": " · bank, online, cheque and 1Bill only"}.get(want, ""),
                 notes=["Money received, by the day it was paid (the date on the slip, else the day it was recorded). Refunds paid back and payments "
                        "reversed are taken off on the day they happened, so totals agree with the day book and the collection report.",
                        "Fee types are as set under Fees → Fee types. Hostel, mess, transport and fines are collected through Fines and charge challans."])


# ====================================================================== bank book
async def bank_book(center, params: dict, user) -> dict:
    from app.accounts.models import EntryKind
    from app.accounts.service import AccountsService
    from app.reports.center import col, table

    frm, to = _period(params)
    only = params.get("method") or ""
    rows, offset, svc = [], 0, AccountsService(center.session)
    while True:
        page = await svc.book(kind=None, from_date=frm, to_date=to, q=None, limit=500, offset=offset)
        for r in page:
            mt = _method(r["payment_method"])
            if mt == "CASH" or r["status"] == "VOIDED" or (only and mt != only):
                continue
            rows.append({**r, "_m": mt})
        if len(page) < 500:
            break
        offset += 500
    rows.sort(key=lambda r: (r["date"], str(r["reference"])))
    bal, out = 0.0, []
    for r in rows:
        inn = r["kind"] == EntryKind.INCOME
        amt = float(r["amount"])
        bal = round(bal + (amt if inn else -amt), 2)
        out.append({"date": r["date"], "voucher": str(r.get("reference") or ""), "reference": r.get("bank_reference") or "", "particulars": r.get("title") or "",
                    "party": r.get("party") or "", "method": METHOD_LABEL.get(r["_m"], r["_m"].title()),
                    "received": amt if inn else 0.0, "paid": 0.0 if inn else amt, "balance": bal})
    columns = [col("date", "Date", "date"), col("voucher", "Receipt / voucher"), col("reference", "Slip / cheque / transaction no."), col("particulars", "Particulars"), col("party", "From / to"),
               col("method", "By"), col("received", "Received", "money", True), col("paid", "Paid out", "money", True), col("balance", "Running total", "money")]
    return table(columns, out, subtitle=f"{frm:%d %b %Y} – {to:%d %b %Y}",
                 notes=["Everything that went through the bank rather than the cash drawer: bank deposits, online transfers, cheques and 1Bill. "
                        "The running total starts at nothing on the first day shown; compare it with the bank statement for the same days "
                        "(Accounts → Bank reconciliation matches a statement line by line)."])


# ====================================================================== receipt register
_NUM = re.compile(r"^(RCPT|FINE)-(\d{4})-(\d+)$")


async def receipt_register(center, params: dict, user) -> dict:
    from app.fees import money as m
    from app.fees.models import FeeAssignment, FeeLedgerEntry, FeeStructure, LedgerEntryType
    from app.fines.models import Fine, FinePaymentReversal
    from app.reports.center import col, table

    frm, to = _period(params)
    _progs, sids = await _student_limit(center, user)
    q = (select(FeeLedgerEntry, FeeStructure.name, FeeAssignment.payer_id)
         .join(FeeAssignment, FeeAssignment.id == FeeLedgerEntry.fee_assignment_id).join(FeeStructure, FeeStructure.id == FeeAssignment.fee_structure_id)
         .where(FeeLedgerEntry.entry_type == LedgerEntryType.CREDIT, FeeLedgerEntry.receipt_number.is_not(None),
                m.money_day() >= frm, m.money_day() <= to))
    if sids is not None:
        q = q.where(FeeAssignment.payer_id.in_(sids or {None}))
    fee_rows = (await center.session.execute(q)).all()
    reversed_ids = set((await center.session.execute(select(FeeLedgerEntry.related_entry_id).where(m.is_reversal()))).scalars())
    names = await _payer_names(center, {p for *_x, p in fee_rows})
    out = []
    for e, fee, payer in fee_rows:
        out.append({"receipt": e.receipt_number, "date": e.paid_on or e.created_at.date(), "payer": names.get(payer, ""), "for": fee,
                    "method": METHOD_LABEL.get(_method(e.payment_method), ""), "reference": e.payment_reference or "",
                    "amount": float(e.amount), "status": "Cancelled (reversed)" if e.id in reversed_ids else "Valid",
                    "valid_amount": 0.0 if e.id in reversed_ids else float(e.amount), "by": e.created_by})
    fq = select(Fine).where(Fine.receipt_number.is_not(None), Fine.paid_on >= frm, Fine.paid_on <= to)
    rq = select(FinePaymentReversal, Fine).join(Fine, Fine.id == FinePaymentReversal.fine_id).where(FinePaymentReversal.paid_on >= frm, FinePaymentReversal.paid_on <= to)
    if sids is not None:
        fq, rq = fq.where(Fine.payer_id.in_(sids or {None})), rq.where(Fine.payer_id.in_(sids or {None}))
    fines = (await center.session.execute(fq)).scalars().all()
    revs = (await center.session.execute(rq)).all()
    names.update(await _payer_names(center, {f.payer_id for f in fines} | {f.payer_id for _r, f in revs}))
    for f in fines:
        out.append({"receipt": f.receipt_number, "date": f.paid_on, "payer": names.get(f.payer_id, ""), "for": f.reason, "method": METHOD_LABEL.get(_method(f.payment_method), ""),
                    "reference": f.payment_reference or "", "amount": float(f.amount), "status": "Valid", "valid_amount": float(f.amount), "by": f.resolved_by})
    for rv, f in revs:
        out.append({"receipt": rv.receipt_number, "date": rv.paid_on, "payer": names.get(f.payer_id, ""), "for": f.reason, "method": METHOD_LABEL.get(_method(rv.payment_method), ""),
                    "reference": rv.payment_reference or "", "amount": float(rv.amount), "status": f"Cancelled {rv.reversed_on:%d %b %Y}: {rv.reason}",
                    "valid_amount": 0.0, "by": rv.reversed_by})
    who = await center._names({r["by"] for r in out})
    for r in out:
        r["by"] = who.get(r.pop("by"), "")

    def order(r):
        mm = _NUM.match(r["receipt"] or "")
        return (mm.group(1), int(mm.group(2)), int(mm.group(3))) if mm else ("~", 0, 0)

    out.sort(key=order)
    # gaps: numbers missing between the first and last receipt of each series shown (a receipt that should exist but does not)
    gaps, seen = [], {}
    for r in out:
        mm = _NUM.match(r["receipt"] or "")
        if mm:
            seen.setdefault((mm.group(1), mm.group(2)), set()).add(int(mm.group(3)))
    for (series, year), nums in sorted(seen.items()):
        missing = sorted(set(range(min(nums), max(nums) + 1)) - nums)
        if missing:
            shown = ", ".join(f"{series}-{year}-{n:06d}" for n in missing[:20]) + (f" and {len(missing) - 20} more" if len(missing) > 20 else "")
            gaps.append(f"Missing from the {series} {year} series in this period: {shown}.")
    columns = [col("receipt", "Receipt no."), col("date", "Date", "date"), col("payer", "Paid by"), col("for", "For"), col("method", "How"),
               col("reference", "Slip / cheque no."), col("amount", "Amount", "money", True), col("status", "Status"), col("valid_amount", "Valid amount", "money", True),
               col("by", "Recorded by")]
    notes = gaps or ["No gaps: every receipt number between the first and the last shown is accounted for."]
    notes.append("Fee receipts are RCPT-year-number and fine / charge receipts FINE-year-number, one sequence each a year. A receipt is never deleted: "
                 "a reversed payment keeps its number and shows here as cancelled. A gap can also mean the receipt is outside the dates or programs shown.")
    return table(columns, out, subtitle=f"{frm:%d %b %Y} – {to:%d %b %Y}", notes=notes)


async def _payer_names(center, ids: set) -> dict:
    from app.employees.models import Employee
    from app.students.models import Student

    ids = {i for i in ids if i}
    if not ids:
        return {}
    out = {s.id: f"{s.first_name} {s.last_name} ({s.roll_number or '-'})" for s in (await center.session.execute(select(Student).where(Student.id.in_(ids)))).scalars()}
    out.update({e.id: f"{e.first_name} {e.last_name} ({e.employee_code})" for e in (await center.session.execute(select(Employee).where(Employee.id.in_(ids)))).scalars()})
    return out


# ====================================================================== receivables ageing
async def receivables_ageing(center, params: dict, user) -> dict:
    from app.reports.center import _int, _uuid, col, table
    from app.reports.finance_service import BUCKETS, FinanceReportService

    _progs, sids = await _student_limit(center, user)
    r = await FinanceReportService(center.session).defaulters(program_id=_uuid(params.get("program_id")), semester=_int(params.get("semester")), student_ids=sids)
    grid: dict = {}
    for s in r["students"]:
        k = (s["program"] or "~", s["semester"] or 0)
        g = grid.setdefault(k, {"program": s["program"] or "—", "semester": s["semester"] or "", "students": 0, **{b: 0.0 for b in BUCKETS},
                                "overdue": 0.0, "late_fee": 0.0, "charges": 0.0})
        g["students"] += 1
        for b in BUCKETS:
            g[b] = round(g[b] + float(s[b] or 0), 2)
        g["overdue"] = round(g["overdue"] + float(s["overdue"] or 0), 2)
        g["late_fee"] = round(g["late_fee"] + float(s.get("late_fee_accrued") or 0), 2)
        g["charges"] = round(g["charges"] + float(s.get("fines_pending") or 0) + float(s.get("charges_pending") or 0), 2)
    rows = [grid[k] for k in sorted(grid)]
    columns = [col("program", "Program"), col("semester", "Semester"), col("students", "Students", "number", True)] + \
        [col(b, f"{b} days", "money", True) for b in BUCKETS] + [col("overdue", "Total overdue", "money", True),
                                                                 col("late_fee", "Late fee built up", "money", True), col("charges", "Fines and charges unpaid", "money", True)]
    return table(columns, rows, subtitle=f"As of {r['as_of']:%d %b %Y}",
                 notes=["Fees past their due date and still unpaid, by how long they have been overdue. Fees not yet due are not included "
                        "(Fee position shows everything still owed). The student-by-student list is Fees → Defaulters."])


# ====================================================================== concessions register
async def concessions_register(center, params: dict, user) -> dict:
    from app.fees.models import FeeAssignment, FeeLedgerEntry, FeeStructure, FeeType, LedgerEntryType
    from app.reports.center import col, table

    frm, to = _period(params)
    rows_by = params.get("rows") or "month"
    _progs, sids = await _student_limit(center, user)
    q = (select(FeeLedgerEntry, FeeType.name, FeeAssignment.payer_id)
         .join(FeeAssignment, FeeAssignment.id == FeeLedgerEntry.fee_assignment_id)
         .join(FeeStructure, FeeStructure.id == FeeAssignment.fee_structure_id).join(FeeType, FeeType.id == FeeStructure.fee_type_id)
         .where(FeeLedgerEntry.entry_type == LedgerEntryType.CONCESSION))
    if sids is not None:
        q = q.where(FeeAssignment.payer_id.in_(sids or {None}))
    found = [(e, ft, p) for e, ft, p in (await center.session.execute(q)).all() if frm <= (e.due_date or e.created_at.date()) <= to]
    if rows_by == "student":
        names = await _payer_names(center, {p for *_x, p in found})
        rows = [{"label": names.get(p, ""), "fee_type": ft, "month": f"{(e.due_date or e.created_at.date()):%b %Y}", "why": e.description or "",
                 "amount": float(e.amount)} for e, ft, p in sorted(found, key=lambda x: (x[0].due_date or x[0].created_at.date()))]
        columns = [col("label", "Student"), col("fee_type", "Fee type"), col("month", "Instalment due"), col("why", "Scholarship / discount"), col("amount", "Taken off", "money", True)]
    else:
        heads = sorted({ft for _e, ft, _p in found})
        slot = {h: f"c{i}" for i, h in enumerate(heads)}
        grid: dict = {}
        for e, ft, _p in found:
            d = e.due_date or e.created_at.date()
            k = date(d.year, d.month, 1)
            r = grid.setdefault(k, {"label": f"{k:%B %Y}", "total": 0.0, **{v: 0.0 for v in slot.values()}})
            r[slot[ft]] = round(r[slot[ft]] + float(e.amount), 2)
            r["total"] = round(r["total"] + float(e.amount), 2)
        rows = [grid[k] for k in sorted(grid)]
        columns = [col("label", "Month (instalment due)")] + [col(slot[h], h, "money", True) for h in heads] + [col("total", "Total concessions", "money", True)]
    return table(columns, rows, subtitle=f"{frm:%d %b %Y} – {to:%d %b %Y}",
                 notes=["Scholarships and discounts actually taken off fees, by the month the instalment was due. This is income given up, not money paid out. "
                        "Who has which scholarship is in Fees → Scholarships and discounts."])


def period_filters(extra: list | None = None) -> list[dict]:
    """From / to, empty = from the start of this financial year (July) to today."""
    return [{"key": "from_date", "label": "From (empty = start of the financial year)", "type": "date"},
            {"key": "to_date", "label": "To", "type": "date", "default": "today"}] + (extra or [])



# ====================================================================== results: marks corrected after publishing
async def mark_corrections(center, params: dict, user) -> dict:
    """Every published mark that was changed (the audit trail of student_mark.corrected): who, when, which student and
    subject, old and new mark, and why. Follows program / department limits."""
    import uuid as _uuid_mod

    from app.academics.models import Course, CourseOffering, Enrollment
    from app.access.scope import allowed_offering_ids, get_scope
    from app.audit.models import AuditLog
    from app.reports.center import col, table
    from app.students.models import Student

    frm, to = _period(params)
    day = func.date(func.timezone(settings.institute_timezone, AuditLog.created_at))
    logs = (await center.session.execute(select(AuditLog).where(AuditLog.action == "student_mark.corrected", day >= frm, day <= to)
                                         .order_by(AuditLog.created_at))).scalars().all()
    enr_ids = set()
    for g in logs:
        try:
            enr_ids.add(_uuid_mod.UUID(str((g.after or {}).get("enrollment_id"))))
        except ValueError:
            pass
    rows_e = {e.id: e for e in (await center.session.execute(select(Enrollment).where(Enrollment.id.in_(enr_ids)))).scalars()} if enr_ids else {}
    offs = {o.id: o for o in (await center.session.execute(select(CourseOffering).where(CourseOffering.id.in_({e.course_offering_id for e in rows_e.values()})))).scalars()} if rows_e else {}
    scope = await get_scope(center.session, user) if user is not None else None
    allowed = await allowed_offering_ids(center.session, scope, set(offs)) if scope is not None and not scope.empty else set(offs)
    courses = {c.id: c for c in (await center.session.execute(select(Course).where(Course.id.in_({o.course_id for o in offs.values()})))).scalars()} if offs else {}
    studs = {s.id: s for s in (await center.session.execute(select(Student).where(Student.id.in_({e.student_id for e in rows_e.values()})))).scalars()} if rows_e else {}
    who = await center._names({g.actor_user_id for g in logs})
    out = []
    for g in logs:
        try:
            e = rows_e.get(_uuid_mod.UUID(str((g.after or {}).get("enrollment_id"))))
        except ValueError:
            e = None
        o = offs.get(e.course_offering_id) if e else None
        if o is None or o.id not in allowed:
            continue
        st, c = studs.get(e.student_id), courses.get(o.course_id)
        out.append({"date": g.created_at.date(), "student": f"{st.first_name} {st.last_name} ({st.roll_number or '-'})" if st else "",
                    "course": f"{c.code if c else ''} {o.section_label or ''}".strip(), "term": o.term_label, "part": (g.after or {}).get("assessment_type", ""),
                    "before": (g.before or {}).get("obtained_marks"), "after": (g.after or {}).get("obtained_marks"),
                    "reason": (g.log_metadata or {}).get("reason", ""),
                    "by": who.get(g.actor_user_id, "")})
    columns = [col("date", "Date", "date"), col("student", "Student"), col("course", "Subject"), col("term", "Term"), col("part", "Assessment"),
               col("before", "Was", "number"), col("after", "Now", "number"), col("reason", "Reason"), col("by", "Changed by")]
    return table(columns, out, subtitle=f"{frm:%d %b %Y} – {to:%d %b %Y}",
                 notes=["Marks changed after the result was published. Each one needs a reason, recalculates the result, and is sent to everyone else who approves results."])


# ====================================================================== budget vs actual
async def budget_vs_actual(center, params: dict, user) -> dict:
    from app.accounts.budgets import listing
    from app.reports.center import _int, col, table

    d = await listing(center.session, _int(params.get("fy_start")))
    rows = [{"category": r["category"], "budget": r["budget"] or 0.0, "monthly": r["monthly"] or 0.0, "budget_to_date": r["budget_to_date"] or 0.0,
             "spent": r["spent"], "variance": round((r["budget_to_date"] or 0.0) - r["spent"], 2), "remaining": r["remaining"] if r["remaining"] is not None else 0.0,
             "used": f"{r['used_percent']:g}%" if r["used_percent"] is not None else ("no budget" if r["spent"] else ""),
             "status": "Over budget" if r["over"] else ("Ahead of plan" if r["ahead_of_plan"] else ("" if r["budget"] is not None else "No budget set"))}
            for r in d["rows"]]
    columns = [col("category", "Expense category"), col("budget", "Budget for the year", "money", True), col("monthly", "A month", "money", True),
               col("budget_to_date", f"Budget to date ({d['months_gone']} months)", "money", True), col("spent", "Spent to date", "money", True),
               col("variance", "Under (+) / over (-) plan", "money", True), col("remaining", "Left for the year", "money", True), col("used", "Used"), col("status", "")]
    return table(columns, rows, subtitle=f"Financial year {d['fy_start']:%b %Y} – {d['fy_end']:%b %Y}",
                 notes=["Approved expenses, including salaries and purchases (system categories). The budget is spread evenly over the 12 months: "
                        "\"ahead of plan\" means more is spent so far than the months gone allow. Set budgets in Finance → Categories."])
