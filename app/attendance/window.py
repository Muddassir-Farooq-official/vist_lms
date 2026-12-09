"""When a class's attendance marking window closes: a number of minutes (Settings -> Attendance) after the class ENDS.

A teacher who takes the register at the end of the class is still on time. One place for this rule, so the teacher's
screen, the office's "needs attention" list, the missed-class alerts and the payroll clearance all agree.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from app.core.config import settings


def minutes() -> int:
    return int(settings.attendance_marking_window_minutes or 30)


def closes_at(session_date: date, end_time: time) -> datetime:
    return datetime.combine(session_date, end_time) + timedelta(minutes=minutes())


def closes(cs) -> datetime:
    return closes_at(cs.session_date, cs.end_time)
