from __future__ import annotations

import calendar
import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.clock import institute_today
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError
from app.hostel.models import HostelCharge, HostelRoom, HostelStay

GENDERS = ("MALE", "FEMALE", "ANY")


def _f(v) -> float:
    return round(float(v or 0), 2)


class HostelService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    # ------------------------------------------------------------------ rooms
    async def rooms(self, *, include_inactive: bool = False) -> list[dict]:
        from app.students.models import Student

        stmt = select(HostelRoom).order_by(HostelRoom.block, HostelRoom.code)
        if not include_inactive:
            stmt = stmt.where(HostelRoom.is_active.is_(True))
        rooms = list((await self.session.execute(stmt)).scalars())
        stays = (await self.session.execute(select(HostelStay, Student).join(Student, Student.id == HostelStay.student_id)
                                            .where(HostelStay.end_date.is_(None)))).all()
        by_room: dict = {}
        for st, s in stays:
            by_room.setdefault(st.room_id, []).append({"stay_id": st.id, "student_id": s.id, "name": f"{s.first_name} {s.last_name}", "roll_number": s.roll_number,
                                                       "bed_no": st.bed_no, "since": st.start_date, "monthly_fee": _f(st.monthly_fee), "mess_fee": _f(st.mess_fee)})
        return [{"id": r.id, "code": r.code, "block": r.block, "floor": r.floor, "capacity": r.capacity, "gender": r.gender, "monthly_fee": _f(r.monthly_fee),
                 "is_active": r.is_active, "note": r.note, "residents": by_room.get(r.id, []), "free_beds": max(0, r.capacity - len(by_room.get(r.id, [])))}
                for r in rooms]

    async def save_room(self, data: dict, *, room_id: uuid.UUID | None, actor_id: uuid.UUID) -> HostelRoom:
        data = {**data}
        if "code" in data and data["code"] is not None:
            data["code"] = data["code"].strip().upper()
        if data.get("gender") and data["gender"] not in GENDERS:
            raise BusinessRuleViolationError("Choose boys, girls or either.")
        if room_id is None:
            if (await self.session.execute(select(HostelRoom.id).where(func.upper(HostelRoom.code) == data["code"]))).first():
                raise BusinessRuleViolationError(f"Room {data['code']} already exists.")
            room = HostelRoom(**data)
            self.session.add(room)
        else:
            room = await self.session.get(HostelRoom, room_id)
            if room is None:
                raise ResourceNotFoundError("Room not found.")
            living = (await self.session.execute(select(func.count()).select_from(HostelStay).where(HostelStay.room_id == room.id, HostelStay.end_date.is_(None)))).scalar_one()
            if data.get("capacity") is not None and data["capacity"] < living:
                raise BusinessRuleViolationError(f"{living} students live in this room now; capacity cannot be less.")
            if data.get("is_active") is False and living:
                raise BusinessRuleViolationError("Move the residents out before closing the room.")
            for k, v in data.items():
                if v is not None:
                    setattr(room, k, v)
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="hostel.room_saved", entity_type="hostel_room", entity_id=room.id,
                             after={k: str(v) for k, v in data.items() if v is not None})
        return room

    # ------------------------------------------------------------------ stays
    async def check_in(self, *, room_id: uuid.UUID, student_id: uuid.UUID, start_date: date | None, bed_no: str | None,
                       monthly_fee: Decimal | None, actor_id: uuid.UUID, mess_fee: Decimal | None = None) -> HostelStay:
        from app.students.models import Student, StudentStatus

        room = await self.session.get(HostelRoom, room_id)
        if room is None or not room.is_active:
            raise BusinessRuleViolationError("Choose an open room.")
        await self.session.execute(select(HostelRoom.id).where(HostelRoom.id == room.id).with_for_update())     # two check-ins for the last bed
        s = await self.session.get(Student, student_id)
        if s is None or s.status != StudentStatus.ACTIVE:
            raise BusinessRuleViolationError("Only a current student can be given a room.")
        if room.gender != "ANY" and (s.gender or "").upper() != room.gender:
            raise BusinessRuleViolationError(f"Room {room.code} is for {'boys' if room.gender == 'MALE' else 'girls'} only.")
        if (await self.session.execute(select(HostelStay.id).where(HostelStay.student_id == s.id, HostelStay.end_date.is_(None)))).first():
            raise BusinessRuleViolationError("This student already has a room. Move them instead.")
        living = (await self.session.execute(select(func.count()).select_from(HostelStay).where(HostelStay.room_id == room.id, HostelStay.end_date.is_(None)))).scalar_one()
        if living >= room.capacity:
            raise BusinessRuleViolationError(f"Room {room.code} is full ({room.capacity}).")
        start = start_date or institute_today()
        if start > institute_today() + timedelta(days=60):
            raise BusinessRuleViolationError("The start date is too far ahead.")
        from app.core.config import settings

        stay = HostelStay(room_id=room.id, student_id=s.id, start_date=start, bed_no=(bed_no or "").strip() or None,
                          monthly_fee=monthly_fee if monthly_fee is not None else room.monthly_fee,
                          mess_fee=mess_fee if mess_fee is not None else Decimal(str(getattr(settings, "hostel_mess_fee", 0) or 0)), created_by=actor_id)
        self.session.add(stay)
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="hostel.checked_in", entity_type="student", entity_id=s.id,
                             metadata={"room": room.code, "from": str(start), "monthly_fee": str(stay.monthly_fee)})
        return stay

    async def check_out(self, stay_id: uuid.UUID, *, end_date: date | None, reason: str, actor_id: uuid.UUID, moving: bool = False) -> HostelStay:
        # locked: two clicks at once would otherwise both end the stay and credit the unused days twice
        stay = (await self.session.execute(select(HostelStay).where(HostelStay.id == stay_id).with_for_update()
                                           .execution_options(populate_existing=True))).scalar_one_or_none()
        if stay is None or stay.end_date is not None:
            raise BusinessRuleViolationError("This stay has already ended.")
        end = end_date or institute_today()
        if end < stay.start_date:
            raise BusinessRuleViolationError("The leaving date is before the stay started.")
        if len((reason or "").strip()) < 3:
            raise BusinessRuleViolationError("Say why (left the hostel, moved room, graduated...).")
        stay.end_date, stay.end_reason = end, reason.strip()[:200]
        await self.session.flush()
        credit = await self._credit_unused_days(stay, actor_id=actor_id, moving=moving)
        await self.audit.log(actor_user_id=actor_id, action="hostel.checked_out", entity_type="student", entity_id=stay.student_id,
                             metadata={"stay": str(stay.id), "to": str(end), "reason": reason.strip(), **credit})
        stay.credit_result = credit                                     # read by the router (not stored)
        return stay

    async def _credit_unused_days(self, stay: HostelStay, *, actor_id: uuid.UUID, moving: bool = False) -> dict:
        """Leaving (or moving) part-way through a month already charged: the days after leaving are not owed (owner
        decision 9). An unpaid charge is replaced by one for the days actually stayed; a charge already paid leaves
        money to give back, which is reported (and logged) for the accounts office to refund."""
        from app.fines.models import Fine, FinePayerType, FineSource, FineStatus
        from app.fines.service import FineService

        out = {"credited": 0.0, "refund_due": 0.0}
        for c in (await self.session.execute(select(HostelCharge).where(HostelCharge.stay_id == stay.id))).scalars().all():
            month = c.month
            last = month.replace(day=calendar.monthrange(month.year, month.month)[1])
            if stay.end_date >= last:
                continue
            days = (last - month).days + 1
            first = max(stay.start_date, month)
            fee = Decimal(str(stay.monthly_fee))
            billed = days if fee <= 0 or Decimal(str(c.amount)) >= fee else int((Decimal(str(c.amount)) * days / fee).to_integral_value())
            billed_to = min(first + timedelta(days=billed - 1), last)
            unused = (billed_to - max(stay.end_date, first - timedelta(days=1))).days
            if unused <= 0:
                continue
            stayed = max((stay.end_date - first).days + 1, 0)
            new_amount = (fee * stayed / days).quantize(Decimal("1")) if stayed < days else fee
            back = Decimal(str(c.amount)) - new_amount
            if back <= 0:
                continue
            fine = await self.session.get(Fine, c.fine_id) if c.fine_id else None
            room = await self.session.get(HostelRoom, stay.room_id)
            unpaid = fine is not None and fine.status == FineStatus.PENDING
            if moving and not unpaid:
                continue                  # paid for the whole month: the new room's days are already covered (never billed twice)
            if unpaid:
                await FineService(self.session).waive(fine.id, actor_id=actor_id, note=f"Left on {stay.end_date:%d %b %Y}: replaced by a charge for {stayed} of {days} days")
                new_fine = None
                if new_amount > 0:
                    new_fine = await FineService(self.session).issue(
                        payer_type=FinePayerType.STUDENT, payer_id=stay.student_id, amount=float(new_amount),
                        reason=f"Hostel {month:%B %Y}, room {room.code if room else '?'} ({stayed} of {days} days)", source=FineSource.HOSTEL,
                        actor_id=actor_id, related_entity_type="hostel_stay", related_entity_id=stay.id, notify_title="Hostel charge corrected")
                c.amount, c.fine_id = new_amount, new_fine.id if new_fine else None
                out["credited"] += float(back)
            else:
                out["refund_due"] += float(back)
        await self._credit_unused_mess(stay, out, actor_id=actor_id, moving=moving)
        await self.session.flush()
        return out

    async def _credit_unused_mess(self, stay: HostelStay, out: dict, *, actor_id: uuid.UUID, moving: bool) -> None:
        """The same for the mess: a mess charge covering days after leaving is replaced by one for the days stayed (when
        unpaid) or reported as money to give back (when paid). Moving room keeps the mess (the new room's days are worked
        out from the rent already charged, so nothing is charged twice)."""
        from app.fines.models import Fine, FinePayerType, FineSource, FineStatus
        from app.fines.service import FineService
        from app.monthly_charges.models import ChargeLine

        lines = (await self.session.execute(select(ChargeLine).where(ChargeLine.kind == "MESS", ChargeLine.ref_id == stay.id,
                                                                     ChargeLine.fine_id.is_not(None)))).scalars().all()
        for ln in lines:
            month = ln.month
            last = month.replace(day=calendar.monthrange(month.year, month.month)[1])
            if stay.end_date >= last:
                continue
            first = max(stay.start_date, month)
            charged_days = max(1, min(int(ln.days or 0) or (last - first).days + 1, (last - first).days + 1))
            billed_to = first + timedelta(days=charged_days - 1)
            stayed = max((min(stay.end_date, billed_to) - first).days + 1, 0)
            if stayed >= charged_days:
                continue
            amount = Decimal(str(ln.amount))
            new_amount = (amount * stayed / charged_days).quantize(Decimal("1"))
            back = amount - new_amount
            if back <= 0:
                continue
            fine = await self.session.get(Fine, ln.fine_id)
            unpaid = fine is not None and fine.status == FineStatus.PENDING
            if moving and not unpaid:
                continue
            if unpaid:
                await FineService(self.session).waive(fine.id, actor_id=actor_id, note=f"Left on {stay.end_date:%d %b %Y}: replaced by a mess charge for {stayed} of {charged_days} days")
                if new_amount > 0:
                    new_fine = await FineService(self.session).issue(
                        payer_type=FinePayerType.STUDENT, payer_id=stay.student_id, amount=float(new_amount),
                        reason=f"Mess {month:%B %Y} ({stayed} days)", source=FineSource.HOSTEL, actor_id=actor_id,
                        related_entity_type="hostel_stay", related_entity_id=stay.id, notify_title="Mess charge corrected")
                    ln.fine_id = new_fine.id
                # with nothing left to charge the waived one stays linked, so the month's mess is never charged again
                ln.amount, ln.days = new_amount, stayed
                out["credited"] += float(back)
            else:
                out["refund_due"] += float(back)

    async def move(self, stay_id: uuid.UUID, *, room_id: uuid.UUID, bed_no: str | None, actor_id: uuid.UUID) -> HostelStay:
        stay = (await self.session.execute(select(HostelStay).where(HostelStay.id == stay_id).with_for_update()
                                           .execution_options(populate_existing=True))).scalar_one_or_none()
        if stay is None or stay.end_date is not None:
            raise BusinessRuleViolationError("Only a current stay can be moved.")
        if stay.room_id == room_id:
            raise BusinessRuleViolationError("The student is already in that room.")
        today = institute_today()
        # the old room up to yesterday, the new one from today (a day is never charged twice)
        await self.check_out(stay.id, end_date=max(today - timedelta(days=1), stay.start_date), reason="Moved to another room", actor_id=actor_id,
                             moving=True)
        return await self.check_in(room_id=room_id, student_id=stay.student_id, start_date=max(today, stay.start_date), bed_no=bed_no,
                                   monthly_fee=None, actor_id=actor_id, mess_fee=Decimal(str(stay.mess_fee or 0)))

    async def set_mess(self, stay_id: uuid.UUID, mess_fee: Decimal, *, actor_id: uuid.UUID) -> HostelStay:
        """Join or leave the mess (0 = not in the mess). Charges already approved are not changed."""
        stay = await self.session.get(HostelStay, stay_id)
        if stay is None or stay.end_date is not None:
            raise BusinessRuleViolationError("Only a current stay can be changed.")
        before = str(stay.mess_fee)
        stay.mess_fee = mess_fee
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="hostel.mess_changed", entity_type="student", entity_id=stay.student_id,
                             metadata={"stay": str(stay.id), "from": before, "to": str(mess_fee)})
        return stay

    # ------------------------------------------------------------------ night roll call
    async def roll_call(self, day: date) -> dict:
        from app.hostel.models import HostelRollCall, HostelRollMark
        from app.students.models import Student

        rc = (await self.session.execute(select(HostelRollCall).where(HostelRollCall.day == day))).scalar_one_or_none()
        marks = {}
        if rc:
            marks = {m.student_id: m for m in (await self.session.execute(select(HostelRollMark).where(HostelRollMark.roll_call_id == rc.id))).scalars()}
        rows = (await self.session.execute(select(HostelStay, HostelRoom, Student).join(HostelRoom, HostelRoom.id == HostelStay.room_id)
                                           .join(Student, Student.id == HostelStay.student_id)
                                           .where(HostelStay.start_date <= day, (HostelStay.end_date.is_(None)) | (HostelStay.end_date >= day))
                                           .order_by(HostelRoom.block, HostelRoom.code, Student.first_name))).all()
        out = [{"student_id": s.id, "name": f"{s.first_name} {s.last_name}", "roll_number": s.roll_number, "room": r.code, "block": r.block,
                "status": marks[s.id].status if s.id in marks else None, "note": marks[s.id].note if s.id in marks else None} for _st, r, s in rows]
        return {"day": day, "taken": rc is not None, "taken_at": rc.taken_at if rc else None, "residents": out,
                "absent": sum(1 for x in out if x["status"] == "ABSENT")}

    async def mark_roll_call(self, day: date, entries: list[dict], *, actor_id: uuid.UUID) -> dict:
        """Save the night roll call. A resident marked absent (not on leave) is reported to the student's parents and the
        student, once per night; correcting the mark later does not send it again."""
        from app.hostel.models import HostelRollCall, HostelRollMark

        today = institute_today()
        if day > today:
            raise BusinessRuleViolationError("The roll call cannot be taken for a night that has not come.")
        if (today - day).days > 3:
            raise BusinessRuleViolationError("A roll call older than three days cannot be changed.")
        living = {x["student_id"] for x in (await self.roll_call(day))["residents"]}
        rc = (await self.session.execute(select(HostelRollCall).where(HostelRollCall.day == day))).scalar_one_or_none()
        if rc is None:
            rc = HostelRollCall(day=day, taken_by=actor_id)
            self.session.add(rc)
            await self.session.flush()
        newly_absent = []
        for e in entries:
            sid, status = uuid.UUID(str(e["student_id"])), str(e["status"]).upper()
            if sid not in living:
                raise BusinessRuleViolationError("A student in the list does not live in the hostel on that night.")
            if status not in ("PRESENT", "ABSENT", "LEAVE"):
                raise BusinessRuleViolationError("Present, absent or on leave.")
            m = await self.session.get(HostelRollMark, (rc.id, sid))
            if m is None:
                m = HostelRollMark(roll_call_id=rc.id, student_id=sid, status=status)
                self.session.add(m)
            m.status, m.note = status, (str(e.get("note") or "").strip()[:200] or None)
            if status == "ABSENT" and not m.notified:
                m.notified = True
                newly_absent.append(sid)
        await self.session.flush()
        told = await self._tell_absent(newly_absent, day)
        await self.audit.log(actor_user_id=actor_id, action="hostel.roll_call", entity_type="hostel", entity_id=rc.id,
                             metadata={"day": str(day), "marked": len(entries), "absent_reported": len(newly_absent)})
        return {"marked": len(entries), "absent_reported": len(newly_absent), "notified": told}

    async def _tell_absent(self, student_ids: list, day: date) -> int:
        """Never raises: the roll call is saved whatever happens to the notices."""
        from app.core.config import settings

        if not student_ids or not int(getattr(settings, "notify_hostel_absence", 1) or 0):
            return 0
        try:
            async with self.session.begin_nested():
                from app.family.service import parent_ids
                from app.notifications.models import NotificationCategory
                from app.notifications.service import create_notification
                from app.students.models import Student

                n = 0
                for sid in student_ids:
                    s = await self.session.get(Student, sid)
                    if s is None:
                        continue
                    name = f"{s.first_name} {s.last_name}"
                    for uid in await parent_ids(self.session, s.id):
                        await create_notification(self.session, user_id=uid, title=f"{name} was not in the hostel at roll call",
                                                  message=f"Night of {day:%a %d %b}. Please contact the hostel warden.",
                                                  category=NotificationCategory.GENERAL, link="/dashboard/parent")
                        n += 1
                    if s.user_id:
                        await create_notification(self.session, user_id=s.user_id, title="Marked absent at the hostel roll call",
                                                  message=f"Night of {day:%a %d %b}. See the warden if this is wrong.",
                                                  category=NotificationCategory.GENERAL, link="/dashboard/student")
                        n += 1
                return n
        except Exception:                        # noqa: BLE001
            return 0

    # ------------------------------------------------------------------ the monthly charge
    async def month_lines(self, month: date) -> dict:
        """What each resident owes for the month: rent (and mess, for those in the mess). A stay that started or ended
        part-way is charged for the days it covered, and a day already charged to the student (a room move) is never
        charged again. Stays already charged for the month are counted, not repeated."""
        from app.monthly_charges.models import ChargeLine

        month = month.replace(day=1)
        last = month.replace(day=calendar.monthrange(month.year, month.month)[1])
        if month > institute_today().replace(day=1):
            raise BusinessRuleViolationError("A month can be charged once it has started.")
        stays = (await self.session.execute(select(HostelStay).where(HostelStay.start_date <= last,
                                                                    (HostelStay.end_date.is_(None)) | (HostelStay.end_date >= month)))).scalars().all()
        charges = (await self.session.execute(select(HostelCharge).where(HostelCharge.month == month))).scalars().all()
        done = {c.stay_id for c in charges}
        mess_done = set((await self.session.execute(select(ChargeLine.ref_id).where(ChargeLine.kind == "MESS", ChargeLine.month == month,
                                                                                    ChargeLine.fine_id.is_not(None)))).scalars())
        rooms = {r.id: r for r in (await self.session.execute(select(HostelRoom))).scalars()}
        days = (last - month).days + 1
        # The days each student has already been charged for this month (a stay charged while still open was charged
        # to the end of the month), so a room move later in the month never bills the same days twice.
        by_id = {st.id: st for st in stays}
        billed: dict = {}
        for c in charges:
            st = by_id.get(c.stay_id)
            if st is None:
                continue
            # How many days that charge paid for, worked back from its amount (a full fee = the whole month from the stay's first day).
            first = max(st.start_date, month)
            fee = Decimal(str(st.monthly_fee))
            n = days if fee <= 0 or Decimal(str(c.amount)) >= fee else int((Decimal(str(c.amount)) * days / fee).to_integral_value())
            n = min(n, (last - first).days + 1)
            billed.setdefault(st.student_id, set()).update(first + timedelta(days=k) for k in range(n))
        lines, skipped = [], 0
        for st in stays:
            if st.id in done:
                skipped += 1
                continue
            first, final = max(st.start_date, month), min(st.end_date or last, last)
            mine = {first + timedelta(days=k) for k in range((final - first).days + 1)}
            covered = len(mine - billed.get(st.student_id, set()))
            billed.setdefault(st.student_id, set()).update(mine)
            amount = (Decimal(str(st.monthly_fee)) * covered / days).quantize(Decimal("1")) if covered < days else Decimal(str(st.monthly_fee))
            mess_fee = Decimal(str(st.mess_fee or 0))
            mess = Decimal(0) if st.id in mess_done else ((mess_fee * covered / days).quantize(Decimal("1")) if covered < days else mess_fee)
            room = rooms.get(st.room_id)
            part = f" ({covered} of {days} days)" if covered < days else ""
            lines.append({"stay": st, "student_id": st.student_id, "covered": covered, "days": days, "rent": amount, "mess": mess,
                          "label": f"Hostel {month:%B %Y}, room {room.code if room else '?'}{part}", "mess_label": f"Mess {month:%B %Y}{part}"})
        return {"month": month, "days": days, "lines": lines, "already_charged": skipped}

    async def charge_stay(self, st: HostelStay, month: date, amount: Decimal, label: str, *, actor_id: uuid.UUID):
        """Add one stay's rent for the month to the student's dues (once: hostel_charges is unique per stay and month)."""
        from app.fines.models import FinePayerType, FineSource
        from app.fines.service import FineService

        fine = await FineService(self.session).issue(payer_type=FinePayerType.STUDENT, payer_id=st.student_id, amount=float(amount), reason=label,
                                                     source=FineSource.HOSTEL, actor_id=actor_id, related_entity_type="hostel_stay",
                                                     related_entity_id=st.id, notify_title="Hostel charge added to your dues")
        self.session.add(HostelCharge(stay_id=st.id, month=month, amount=amount, fine_id=fine.id, created_by=actor_id))
        return fine

    async def charge_month(self, month: date, *, actor_id: uuid.UUID, dry_run: bool = False) -> dict:
        """Add each resident's hostel rent AND mess for the month to their dues straight away (someone with the accounts
        approval right; the hostel office prepares a draft for the accounts office instead, app/monthly_charges). It goes
        through the same draft-and-approve records, so nothing is ever charged twice; running it again charges only who
        was missed."""
        out = await self.month_lines(month)
        month = out["month"]
        rent = sum((ln["rent"] for ln in out["lines"]), Decimal(0))
        mess = sum((ln["mess"] for ln in out["lines"]), Decimal(0))
        students = sum(1 for ln in out["lines"] if ln["rent"] > 0 or ln["mess"] > 0)
        if dry_run or not students:
            return {"month": month, "students": students, "total": float(rent + mess), "rent": float(rent), "mess": float(mess),
                    "already_charged": out["already_charged"], "dry_run": dry_run}
        from app.monthly_charges.service import MonthlyChargeService

        svc = MonthlyChargeService(self.session)
        draft = await svc.prepare("HOSTEL", month, actor_id=actor_id, notify=False)
        done = await svc.approve(draft["id"], actor_id=actor_id)
        await self.audit.log(actor_user_id=actor_id, action="hostel.month_charged", entity_type="hostel", entity_id=None,
                             metadata={"month": str(month), "students": students, "total": str(done["total"]), "already_charged": out["already_charged"]})
        return {"month": month, "students": students, "total": done["total"], "rent": float(rent), "mess": float(mess),
                "already_charged": out["already_charged"], "dry_run": False}

    async def summary(self) -> dict:
        rooms = await self.rooms()
        beds = sum(r["capacity"] for r in rooms)
        used = sum(len(r["residents"]) for r in rooms)
        from app.fines.models import Fine, FineSource, FineStatus

        due = float((await self.session.execute(select(func.coalesce(func.sum(Fine.amount), 0)).where(
            Fine.source == FineSource.HOSTEL, Fine.status == FineStatus.PENDING))).scalar_one())
        return {"rooms": len(rooms), "beds": beds, "residents": used, "free_beds": beds - used, "charges_unpaid": round(due, 2)}

    async def student_stay(self, student_id: uuid.UUID) -> dict | None:
        st = (await self.session.execute(select(HostelStay).where(HostelStay.student_id == student_id, HostelStay.end_date.is_(None)))).scalar_one_or_none()
        if st is None:
            return None
        room = await self.session.get(HostelRoom, st.room_id)
        return {"stay_id": st.id, "room": room.code if room else None, "block": room.block if room else None, "bed_no": st.bed_no, "since": st.start_date,
                "monthly_fee": _f(st.monthly_fee), "mess_fee": _f(st.mess_fee)}

    async def history(self, *, q: str | None = None, limit: int = 300) -> list[dict]:
        from app.students.models import Student

        stmt = (select(HostelStay, HostelRoom.code, Student).join(HostelRoom, HostelRoom.id == HostelStay.room_id).join(Student, Student.id == HostelStay.student_id)
                .order_by(HostelStay.start_date.desc()).limit(max(1, min(limit, 2000))))
        if q and q.strip():
            n = f"%{q.strip().lower()}%"
            stmt = stmt.where(func.lower(Student.first_name + " " + Student.last_name).like(n) | func.lower(Student.roll_number).like(n) | func.lower(HostelRoom.code).like(n))
        return [{"stay_id": st.id, "room": code, "student": f"{s.first_name} {s.last_name}", "roll_number": s.roll_number, "from": st.start_date, "to": st.end_date,
                 "reason": st.end_reason, "monthly_fee": _f(st.monthly_fee)} for st, code, s in (await self.session.execute(stmt)).all()]