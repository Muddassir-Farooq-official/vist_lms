"""Committees, 1.89: regular meetings, "I will come", meeting photos and the 3-day reminders.

- A committee's regular schedule ("the 1st and 3rd Thursday of every month at 11:00") makes its meetings for the next 3
  months, so everyone sees when they are. A date on a holiday (or a Sunday) moves to the next working day. Changing the
  schedule re-plans the meetings not yet started (no minutes, actions, photos or confirmations kept).
- Members tick "I have read the agenda and will come".
- Reminders, for each meeting: on each of the 3 days before, at 9 AM, 1 PM and 5 PM, to members who have not ticked; on
  the day, from 8 AM, one reminder to everyone. The 9 AM one and the day's one also go by email (when the institute sends
  email); the others are in-app only.
- The chair or secretary keeps up to 10 photos with a meeting (phone camera or upload), until the minutes are final.
"""
from __future__ import annotations

import calendar
import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.committees.models import (
    ActionItem, Committee, CommitteeMeeting, CommitteeMember, MeetingConfirmation, MeetingPhoto, MeetingReminder,
)
from app.core.clock import institute_today
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError, ValidationAppError

WEEKDAYS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]
ORDINAL = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", -1: "last"}
MONTHS_AHEAD = 3
MAX_PHOTOS = 10
PHOTO_MAX_BYTES = 12 * 1024 * 1024           # a phone photo; it is made smaller before it is kept
SLOTS = ((9, "AM"), (13, "NOON"), (17, "PM"))
DAY_HOUR = 8
_planned_on: dict[str, date] = {}             # once a day per process is enough


def hm12(t: time | None) -> str:
    if t is None:
        return ""
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def describe(s: dict | None) -> str | None:
    """"1st & 3rd Thursday of every month, 11:00 AM, Board room"."""
    if not s:
        return None
    weeks = " & ".join(ORDINAL[w] for w in s["weeks"])
    t = time.fromisoformat(s["time"])
    return f"{weeks} {s['weekday'].title()} of every month, {hm12(t)}" + (f", {s['place']}" if s.get("place") else "")


def clean_schedule(data: dict) -> dict:
    weeks = sorted({int(w) for w in (data.get("weeks") or [])}, key=lambda w: (w == -1, w))
    if not weeks or any(w not in ORDINAL for w in weeks) or len(weeks) > 4:
        raise ValidationAppError("Choose which week(s) of the month: 1st, 2nd, 3rd, 4th or last.")
    wd = str(data.get("weekday") or "").upper()
    if wd not in WEEKDAYS:
        raise ValidationAppError("Choose the day of the week.")
    try:
        t = time.fromisoformat(str(data.get("time") or ""))
    except ValueError as exc:
        raise ValidationAppError("Give the time, e.g. 11:00.") from exc
    return {"weeks": weeks, "weekday": wd, "time": t.strftime("%H:%M"), "place": (data.get("place") or "").strip()[:120] or None,
            "agenda": (data.get("agenda") or "").strip()[:2000] or None}


def _dates_in_month(year: int, month: int, s: dict) -> list[date]:
    wd = WEEKDAYS.index(s["weekday"])
    days = [date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1) if date(year, month, d).weekday() == wd]
    out = []
    for w in s["weeks"]:
        if w == -1:
            out.append(days[-1])
        elif w <= len(days):
            out.append(days[w - 1])
    return sorted(set(out))


async def _working_day(session: AsyncSession, d: date) -> date:
    """d, or the next day that is not a Sunday or a staff holiday on the calendar."""
    from app.calendar.models import CalendarEvent

    for _ in range(14):
        if d.weekday() != 6:
            hol = (await session.execute(select(CalendarEvent.id).where(
                CalendarEvent.kind == "HOLIDAY", CalendarEvent.for_staff.is_(True),
                CalendarEvent.start_date <= d, CalendarEvent.end_date >= d))).first()
            if hol is None:
                return d
        d += timedelta(days=1)
    return d


async def _untouched(session: AsyncSession, m: CommitteeMeeting) -> bool:
    if (m.minutes or "").strip() or (m.decisions or "").strip():
        return False
    for model in (ActionItem, MeetingPhoto, MeetingConfirmation):
        if (await session.execute(select(model.meeting_id).where(model.meeting_id == m.id).limit(1))).first():
            return False
    return True


async def plan(session: AsyncSession, c: Committee, *, replan: bool = False) -> list[CommitteeMeeting]:
    """Make the regular meetings for the next 3 months (none twice). replan: first take off the future regular meetings
    nobody has started on (a changed schedule)."""
    today = institute_today()
    if replan:
        future = (await session.execute(select(CommitteeMeeting).where(
            CommitteeMeeting.committee_id == c.id, CommitteeMeeting.planned_on.is_not(None),
            CommitteeMeeting.status == "SCHEDULED", CommitteeMeeting.held_on >= today))).scalars().all()
        for m in future:
            if await _untouched(session, m):
                await session.delete(m)
        await session.flush()
    s = c.schedule
    if not s or not c.is_active:
        return []
    have = set((await session.execute(select(CommitteeMeeting.planned_on).where(
        CommitteeMeeting.committee_id == c.id, CommitteeMeeting.planned_on.is_not(None)))).scalars().all())
    made = []
    y, mo = today.year, today.month
    for _ in range(MONTHS_AHEAD + 1):
        for d in _dates_in_month(y, mo, s):
            if d < today or d in have or d > today + timedelta(days=31 * MONTHS_AHEAD):
                continue
            m = CommitteeMeeting(committee_id=c.id, held_on=await _working_day(session, d), start_time=time.fromisoformat(s["time"]),
                                 place=s.get("place"), agenda=s.get("agenda") or f"Regular meeting of the {c.name}. The agenda will be added before the meeting.",
                                 planned_on=d)
            session.add(m)
            made.append(m)
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    await session.flush()
    return made


async def plan_round(session: AsyncSession) -> int:
    """Once a day: keep every regular schedule 3 months ahead. Never raises."""
    today = institute_today()
    if _planned_on.get("all") == today:
        return 0
    try:
        async with session.begin_nested():
            n = 0
            for c in (await session.execute(select(Committee).where(Committee.schedule.is_not(None), Committee.is_active.is_(True)))).scalars():
                n += len(await plan(session, c))
        _planned_on["all"] = today
        return n
    except Exception:  # noqa: BLE001
        return 0


# ------------------------------------------------------------------ reminders
async def _send(session: AsyncSession, user_id, *, title: str, message: str, email: bool) -> None:
    from app.notifications.models import Notification, NotificationCategory
    from app.notifications.service import create_notification

    if email:
        await create_notification(session, user_id=user_id, category=NotificationCategory.GENERAL, title=title, message=message,
                                  link="/dashboard/my-committees")
    else:                                         # in-app only (no email for the midday and evening reminders)
        from app.notifications.repository import NotificationRepository

        await NotificationRepository(session).create(Notification(user_id=user_id, category=NotificationCategory.GENERAL, title=title,
                                                                  message=message, link="/dashboard/my-committees"))


async def remind_meetings(session: AsyncSession, *, now: datetime | None = None) -> int:
    """Runs every minute; each reminder goes once (MeetingReminder). Never raises."""
    try:
        async with session.begin_nested():
            from zoneinfo import ZoneInfo

            from app.core.config import settings

            local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(getattr(settings, "institute_timezone", "Asia/Karachi") or "Asia/Karachi"))
            today = local.date()
            due = [s for h, s in SLOTS if local.hour >= h]
            slot = due[-1] if due else None                      # only the latest due one: a late start never sends a burst
            rows = (await session.execute(select(CommitteeMeeting, Committee).join(Committee, Committee.id == CommitteeMeeting.committee_id).where(
                CommitteeMeeting.status == "SCHEDULED", CommitteeMeeting.held_on >= today, CommitteeMeeting.held_on <= today + timedelta(days=3),
                Committee.is_active.is_(True)))).all()
            sent = 0
            for m, c in rows:
                days = (m.held_on - today).days
                if days == 0:
                    if local.hour < DAY_HOUR:
                        continue
                    key, who = f"{today} DAY", None
                elif slot is None:
                    continue
                else:
                    key, who = f"{today} {slot}", "unconfirmed"
                members = (await session.execute(select(CommitteeMember.user_id).where(CommitteeMember.committee_id == c.id))).scalars().all()
                done = set((await session.execute(select(MeetingReminder.user_id).where(MeetingReminder.meeting_id == m.id,
                                                                                        MeetingReminder.slot == key))).scalars().all())
                confirmed = set((await session.execute(select(MeetingConfirmation.user_id).where(MeetingConfirmation.meeting_id == m.id))).scalars().all())
                when = f"{m.held_on:%a %d %b}" + (f", {hm12(m.start_time)}" if m.start_time else "") + (f", {m.place}" if m.place else "")
                lead = {0: "today", 1: "tomorrow", 2: "in 2 days", 3: "in 3 days"}[days]
                for uid in members:
                    if uid in done or (who == "unconfirmed" and uid in confirmed):
                        continue
                    msg = f"{when}. " + ("Please come prepared." if uid in confirmed else
                                         "Read the agenda and tick “I will come” under Committees.")
                    await _send(session, uid, title=f"{c.name}: meeting {lead}", message=msg,
                                email=key.endswith(("AM", "DAY")))
                    session.add(MeetingReminder(meeting_id=m.id, user_id=uid, slot=key))
                    sent += 1
            await session.flush()
            return sent
    except Exception:  # noqa: BLE001
        return 0


# ------------------------------------------------------------------ confirmations and photos
async def confirm(session: AsyncSession, meeting_id: uuid.UUID, user, *, coming: bool) -> dict:
    m = await session.get(CommitteeMeeting, meeting_id)
    if m is None:
        raise ResourceNotFoundError("Meeting not found.")
    if await session.get(CommitteeMember, (m.committee_id, user.id)) is None:
        raise BusinessRuleViolationError("Only the committee's members confirm a meeting.")
    if m.status != "SCHEDULED" or m.held_on < institute_today():
        raise BusinessRuleViolationError("This meeting is over or cancelled.")
    row = await session.get(MeetingConfirmation, (m.id, user.id))
    if coming and row is None:
        session.add(MeetingConfirmation(meeting_id=m.id, user_id=user.id))
    elif not coming and row is not None:
        await session.delete(row)
    await session.flush()
    return {"meeting_id": m.id, "coming": coming}


async def add_photo(session: AsyncSession, meeting_id: uuid.UUID, *, content: bytes, file_name: str, content_type: str | None,
                    caption: str | None, user) -> dict:
    from app.core.storage import ALLOWED_PHOTO_CONTENT_TYPES, FileTooLargeError, UnsupportedFileTypeError, save_uploaded_file

    m = await session.get(CommitteeMeeting, meeting_id)
    if m.status != "SCHEDULED":
        raise BusinessRuleViolationError("Final minutes can no longer change: no more photos.")
    count = (await session.execute(select(func.count()).select_from(MeetingPhoto).where(MeetingPhoto.meeting_id == m.id))).scalar_one()
    if count >= MAX_PHOTOS:
        raise BusinessRuleViolationError(f"A meeting keeps up to {MAX_PHOTOS} photos. Remove one first.")
    ct = (content_type or "").split(";")[0].strip().lower()
    if ct == "image/jpg":
        ct = "image/jpeg"
    try:
        key, _name = save_uploaded_file(category="committee-images", entity_id=m.id, content=content, original_filename=file_name or "photo.jpg",
                                        content_type=ct, allowed_content_types=ALLOWED_PHOTO_CONTENT_TYPES, max_bytes=PHOTO_MAX_BYTES)
    except (UnsupportedFileTypeError, FileTooLargeError) as exc:
        raise ValidationAppError(f"{exc} Take the photo with the camera, or choose a JPG or PNG.") from exc
    p = MeetingPhoto(meeting_id=m.id, storage_key=key, content_type=ct, caption=(caption or "").strip()[:200] or None, uploaded_by=user.id)
    session.add(p)
    await session.flush()
    return {"id": p.id}


async def remove_photo(session: AsyncSession, photo_id: uuid.UUID) -> None:
    from app.core.storage import delete_file

    p = await session.get(MeetingPhoto, photo_id)
    if p is None:
        raise ResourceNotFoundError("Photo not found.")
    m = await session.get(CommitteeMeeting, p.meeting_id)
    if m.status != "SCHEDULED":
        raise BusinessRuleViolationError("Final minutes can no longer change.")
    key = p.storage_key
    await session.delete(p)
    await session.flush()
    delete_file(key)


async def meeting_extras(session: AsyncSession, m: CommitteeMeeting, user) -> dict:
    """Who confirmed, whether I did, and the photos -- for the meeting page."""
    from app.committees.service import _names

    members = (await session.execute(select(CommitteeMember.user_id).where(CommitteeMember.committee_id == m.committee_id))).scalars().all()
    confirmed = (await session.execute(select(MeetingConfirmation.user_id).where(MeetingConfirmation.meeting_id == m.id))).scalars().all()
    names = await _names(session, list(members))
    photos = (await session.execute(select(MeetingPhoto).where(MeetingPhoto.meeting_id == m.id).order_by(MeetingPhoto.created_at))).scalars().all()
    return {"members_total": len(members), "coming": sorted(names.get(u) or "" for u in confirmed),
            "not_confirmed": sorted(names.get(u) or "" for u in members if u not in set(confirmed)),
            "i_am_member": user.id in set(members), "i_am_coming": user.id in set(confirmed),
            "can_confirm": m.status == "SCHEDULED" and m.held_on >= institute_today() and user.id in set(members),
            "photos": [{"id": p.id, "caption": p.caption, "url": f"/api/v1/committees/photos/{p.id}"} for p in photos],
            "regular": m.planned_on is not None, "moved_from": m.planned_on if m.planned_on and m.planned_on != m.held_on else None}


async def upcoming(session: AsyncSession, user, *, admin: bool, days: int = 92) -> list[dict]:
    """My committees' meetings from today, soonest first, with whether I said I will come."""
    today = institute_today()
    q = (select(CommitteeMeeting, Committee).join(Committee, Committee.id == CommitteeMeeting.committee_id)
         .where(CommitteeMeeting.status == "SCHEDULED", CommitteeMeeting.held_on >= today, CommitteeMeeting.held_on <= today + timedelta(days=days),
                Committee.is_active.is_(True)).order_by(CommitteeMeeting.held_on, CommitteeMeeting.start_time))
    if not admin:
        q = q.join(CommitteeMember, (CommitteeMember.committee_id == Committee.id) & (CommitteeMember.user_id == user.id))
    rows = (await session.execute(q.limit(300))).all()
    mine = set((await session.execute(select(MeetingConfirmation.meeting_id).where(MeetingConfirmation.user_id == user.id,
                                                                                  MeetingConfirmation.meeting_id.in_([m.id for m, _ in rows] or [uuid.uuid4()])))).scalars().all())
    member_of = set((await session.execute(select(CommitteeMember.committee_id).where(CommitteeMember.user_id == user.id))).scalars().all())
    return [{"id": m.id, "committee_id": c.id, "committee": c.name, "held_on": m.held_on, "start_time": hm12(m.start_time) or None, "place": m.place,
             "regular": m.planned_on is not None, "i_am_coming": m.id in mine, "can_confirm": c.id in member_of} for m, c in rows]


async def people(session: AsyncSession, q: str) -> list[dict]:
    """Staff with an active login, found by name or employee code (for members and action owners)."""
    from app.auth.models import User
    from app.employees.models import Employee, EmployeeStatus

    q = " ".join((q or "").split())
    if len(q) < 2:
        return []
    like = f"%{q.lower()}%"
    rows = (await session.execute(select(Employee).join(User, User.id == Employee.user_id).where(
        User.is_active.is_(True), Employee.status != EmployeeStatus.TERMINATED,
        (func.lower(Employee.employee_code) == q.lower()) | func.lower(func.concat(Employee.first_name, " ", Employee.last_name)).like(like)
        | func.lower(Employee.employee_code).like(like)).order_by(Employee.first_name).limit(12))).scalars().all()
    return [{"user_id": e.user_id, "name": f"{e.first_name} {e.last_name}".strip(), "employee_code": e.employee_code} for e in rows]


async def clear_future(session: AsyncSession, c: Committee) -> None:
    """The schedule removed: its future meetings nobody started on go too."""
    c.schedule = None
    await plan(session, c, replan=True)

