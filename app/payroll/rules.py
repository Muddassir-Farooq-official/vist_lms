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
