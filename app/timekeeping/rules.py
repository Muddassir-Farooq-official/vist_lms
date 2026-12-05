"""The arithmetic of staff timing. Pure functions (no database), so every edge is easy to test."""
from __future__ import annotations

from datetime import datetime, time

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def parse_days(value: str | None) -> set[int]:
    return {int(x) for x in (value or "").split(",") if x.strip().isdigit() and 0 <= int(x) <= 6}


def format_days(days) -> str:
    return ",".join(str(d) for d in sorted(set(int(x) for x in days)))


def describe_days(days: set[int]) -> str:
    if days == {0, 1, 2, 3, 4}:
        return "Mon–Fri"
    if days == {0, 1, 2, 3, 4, 5}:
        return "Mon–Sat"
    return ", ".join(DAY_NAMES[d] for d in sorted(days)) or "no days"


def _at(moment: datetime, clock: time) -> datetime:
    return moment.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)


def late_minutes(arrived: datetime, expected_in: time | None, grace: int, working_day: bool) -> int:
    """Minutes late, counted from the end of the relaxation: 9:00 start, 10 minutes' relaxation -> arriving at 9:08 is on
    time and 9:22 is 12 minutes late."""
    if not working_day or expected_in is None:
        return 0
    minutes = int((arrived - _at(arrived, expected_in)).total_seconds() // 60)
    return max(0, minutes - max(0, grace or 0))


def early_minutes(left: datetime, expected_out: time | None, grace: int, working_day: bool) -> int:
    """Minutes left early, beyond the relaxation (17:00 end, 10 minutes' relaxation: leaving at 16:40 is 10 minutes early), or 0."""
    if not working_day or expected_out is None:
        return 0
    minutes = int((_at(left, expected_out) - left).total_seconds() // 60)
    return max(0, minutes - max(0, grace or 0))


def marks_to_days(marks: int, per_day: int) -> int:
    """Every `per_day` late arrivals / early leavings together count as one day's pay (4 marks = 1 day, 7 = 1, 8 = 2)."""
    return marks // per_day if per_day > 0 and marks > 0 else 0


def human(minutes: int) -> str:
    h, m = divmod(max(0, minutes), 60)
    return f"{h} h {m} min" if h else f"{m} min"

def _mins(t: time) -> int:
    return t.hour * 60 + t.minute


def _clock(m: int) -> time:
    return time(m // 60, m % 60)


def midday(expected_in: time, expected_out: time) -> time:
    """The middle of a working day (to the minute): where a half day off ends or starts."""
    return _clock((_mins(expected_in) + _mins(expected_out)) // 2)


def leave_times(expected_in: time | None, expected_out: time | None, half_off: str | None,
                short_from: time | None, short_to: time | None) -> tuple[time | None, time | None]:
    """The day's arrival / leaving times once approved part-day leave is taken off:
      half_off AM -> arrive by the middle of the day;  PM -> may leave at the middle of the day;
      short leave at the start of the day (from at or before the arrival time) -> arrive by its end;
      short leave at the end of the day (to at or after the leaving time) -> may leave at its start;
      short leave in the middle of the day changes neither (only one arrival and one leaving are marked)."""
    if expected_in is None or expected_out is None or _mins(expected_out) <= _mins(expected_in):
        return expected_in, expected_out
    tin, tout = expected_in, expected_out
    if half_off == "AM":
        tin = midday(expected_in, expected_out)
    elif half_off == "PM":
        tout = midday(expected_in, expected_out)
    if short_from is not None and short_to is not None:
        if short_from <= tin < short_to:
            tin = min(short_to, tout)
        if short_from < tout <= short_to:
            tout = max(short_from, tin)
    return tin, tout
