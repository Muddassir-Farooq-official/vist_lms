"""The arithmetic of pay. Pure functions, so every edge can be tested exactly."""
from __future__ import annotations

import calendar
from datetime import date
from decimal import ROUND_HALF_UP, Decimal


def q2(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def month_start(d: date) -> date:
    return d.replace(day=1)


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def days_in(d: date) -> int:
    return calendar.monthrange(d.year, d.month)[1]


def payable_days(hire_date: date | None, month: date, left_on: date | None = None) -> int:
    """Days of the month they are employed for: from the 1st (or the day they joined) to the last day of the month (or
    their last working day, when they left during it). 0 if they join after it or left before it."""
    start, end = month_start(month), month_end(month)
    first = max(start, hire_date) if hire_date else start
    last = min(end, left_on) if left_on else end
    if last < first:
        return 0
    return (last - first).days + 1


def notice_short(leaving_type: str | None, notice_given_on: date | None, left_on: date | None, notice_days: int) -> int:
    """Days of notice short of the notice period for a resignation (0 = enough notice, or not a resignation)."""
    if leaving_type != "RESIGNED" or left_on is None or notice_days <= 0:
        return 0
    given = (left_on - notice_given_on).days if notice_given_on else 0
    return max(0, notice_days - given)


def prorate(amount, payable: int, dim: int) -> Decimal:
    return q2(Decimal(str(amount)) * payable / dim)


def item_amount(calc: str, value, base) -> Decimal:
    return q2(Decimal(str(base)) * Decimal(str(value)) / 100) if calc == "PERCENT_OF_BASE" else q2(value)


def unpaid_deduction(base, working_days: int, days) -> Decimal:
    """A day's pay is the month's basic salary divided by the working days set for the payroll (e.g. 26 or 22)."""
    return q2(Decimal(str(base)) / working_days * Decimal(str(days)))


def advance_recovery(monthly, balance, available) -> Decimal:
    """What to take back this month: the agreed instalment, never more than is owed, and never more than leaves the person with nothing."""
    return max(Decimal(0), min(q2(monthly), q2(balance), q2(available)))


def marks_to_days(marks: int, per_day: int) -> int:
    """Every `per_day` late arrivals / early leavings together count as one day's pay (4 = 1 day, 7 = 1, 8 = 2)."""
    return marks // per_day if per_day > 0 and marks > 0 else 0

def probation_end(hire_date: date | None, months: int) -> date | None:
    """The first day after probation: the joining date plus `months` calendar months (joined 15 Sep, 3 months -> 15 Dec;
    joined 30 Nov -> 28 Feb / 29 Feb). None when there is no probation (0 months) or no joining date."""
    if not hire_date or months <= 0:
        return None
    m = hire_date.month - 1 + months
    y, m = hire_date.year + m // 12, m % 12 + 1
    return date(y, m, min(hire_date.day, calendar.monthrange(y, m)[1]))


def casual_allowance(allowed, absent_dates: list[date] | None, absent_days, month: date, probation_until: date | None) -> Decimal:
    """Absences forgiven as casual leave this month. No casual leave during probation: only absences on or after the
    probation end date can be forgiven. With figures set by hand (no dates), a month that is partly on probation gets none."""
    allowed, absent = Decimal(str(allowed)), Decimal(str(absent_days or 0))
    if probation_until is None or probation_until <= month_start(month):
        eligible = absent
    elif probation_until > month_end(month):
        eligible = Decimal(0)
    elif absent_dates is not None:
        eligible = min(absent, Decimal(sum(1 for d in absent_dates if d >= probation_until)))
    else:
        eligible = Decimal(0)
    return max(Decimal(0), min(eligible, allowed))


# FBR salaried slabs, tax year 2027 (1 Jul 2026 - 30 Jun 2027): (yearly taxable income from, fixed tax, % on the amount above).
# Used when no slabs are saved; the institute edits its own copy in Payroll -> Income tax.
DEFAULT_TAX_SLABS = [(Decimal(0), Decimal(0), Decimal(0)), (Decimal(600_000), Decimal(0), Decimal(1)), (Decimal(1_200_000), Decimal(6_000), Decimal(11)),
                     (Decimal(2_200_000), Decimal(116_000), Decimal(20)), (Decimal(3_200_000), Decimal(316_000), Decimal(25)),
                     (Decimal(4_100_000), Decimal(541_000), Decimal(29)), (Decimal(5_600_000), Decimal(976_000), Decimal(32)),
                     (Decimal(7_000_000), Decimal(1_424_000), Decimal(35))]


def yearly_tax(income, slabs) -> Decimal:
    """Tax on a yearly taxable income: the highest slab it reaches, its fixed tax plus its % of the amount above it."""
    income = Decimal(str(income))
    if income <= 0:
        return Decimal(0)
    best = None
    for frm, fixed, rate in sorted(slabs, key=lambda s: Decimal(str(s[0]))):
        if income > Decimal(str(frm)):
            best = (Decimal(str(frm)), Decimal(str(fixed)), Decimal(str(rate)))
    if best is None:
        return Decimal(0)
    frm, fixed, rate = best
    return q2(fixed + (income - frm) * rate / 100)


def monthly_tax(regular, irregular, slabs) -> Decimal:
    """Income tax for one month's pay: the regular pay (basic + taxable allowances, less absence / late / unpaid days) is
    taxed as if earned for 12 months, a twelfth of that year's tax; one-off pay (bonuses, class covers, additions) is
    taxed at what it adds to the year's tax, not multiplied by 12."""
    yearly = max(Decimal(0), Decimal(str(regular))) * 12
    extra = max(Decimal(0), Decimal(str(irregular)))
    base = yearly_tax(yearly, slabs)
    return q2(base / 12 + (yearly_tax(yearly + extra, slabs) - base))


def tax_year(day: date) -> tuple[date, date]:
    """Pakistan's tax year: 1 July - 30 June. Tax year 2027 = 1 Jul 2026 - 30 Jun 2027."""
    start = date(day.year if day.month >= 7 else day.year - 1, 7, 1)
    return start, date(start.year + 1, 6, 30)


def salary_in_month(history: list[tuple], month: date) -> Decimal | None:
    """The basic salary in force during a month, from (effective_from, effective_to, amount) rows sorted by effective_from with
    the open row last on the same start: the latest change that had started by the month's last day and had not ended before
    it began. A row ending before it starts was replaced by a correction and never applied. Same rule as PayrollService._salaries."""
    start, end = month_start(month), month_end(month)
    out = None
    for frm, to, amount in history:
        if frm > end or (to is not None and to < frm):
            continue
        if to is None or to >= start:
            out = Decimal(str(amount))
    return out
