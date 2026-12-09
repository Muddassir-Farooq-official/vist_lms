"""Activity records: the rules (app/activities/models.py has the life of a record).

Who may do what:
  * activity.record  -- add activities; edit the ones they created or coordinate until verified; add evidence to them.
  * activity.approve -- approve or return proposed activities.
  * activity.verify  -- verify and lock; edit any record (a verified one with a reason, kept in the activity log);
                        archive; the module's settings (types, evidence kinds).
  * activity.view    -- see every record (holders of the rights above see every record too).
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.activities import evidence
from app.activities.models import (ROLES, Activity, ActivityCoordinator, ActivityFile, ActivityGuest, ActivityLink, ActivityParticipant,
                                   ActivityPhoto, ActivityType, EvidenceKind)
from app.audit.service import AuditService
from app.auth.permissions import Permissions as P
from app.core.clock import institute_today
from app.core.exceptions import AuthorizationError, BusinessRuleViolationError, ResourceNotFoundError, ValidationAppError

MAX_PHOTOS = 60
EDITABLE = ("DRAFT", "PROPOSED", "RETURNED", "PLANNED", "HELD")
STATUS_LABEL = {"DRAFT": "Draft", "PROPOSED": "Waiting for approval", "RETURNED": "Returned", "PLANNED": "Planned", "HELD": "Held",
                "VERIFIED": "Verified", "ARCHIVED": "Archived"}
FIELDS = ("title", "start_date", "end_date", "start_time", "end_time", "off_campus", "venue", "department", "committee_id", "audience",
          "students_count", "staff_count", "guests_count", "about", "report", "budget", "spent", "expense_ref", "record_students",
          "show_on_portal", "transport", "timings", "emergency_contact", "parents_consent")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _has(user, code: str) -> bool:
    return "ADMIN" in (user.roles or []) or code in (user.permissions or [])


def may_see_all(user) -> bool:
    return any(_has(user, c) for c in (P.ACTIVITY_VIEW, P.ACTIVITY_RECORD, P.ACTIVITY_APPROVE, P.ACTIVITY_VERIFY))


class ActivityService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    # ------------------------------------------------------------------ defaults, settings
    async def ensure_defaults(self) -> None:
        """The built-in evidence kinds and the default types (the migration adds them; a fresh database gets them here)."""
        have = set((await self.session.execute(select(EvidenceKind.code))).scalars())
        for i, (code, label) in enumerate(evidence.BUILT_IN):
            if code not in have:
                self.session.add(EvidenceKind(code=code, label=label, built_in=True, sort=i * 10))
        if not (await self.session.execute(select(func.count()).select_from(ActivityType))).scalar_one():
            for i, (name, cl, mp, na, op_) in enumerate(evidence.DEFAULT_TYPES):
                self.session.add(ActivityType(name=name, checklist=list(cl), min_photos=mp, needs_approval=na, on_portal=op_, sort=i * 10))
        await self.session.flush()

    async def kinds(self) -> list[EvidenceKind]:
        await self.ensure_defaults()
        return list((await self.session.execute(select(EvidenceKind).order_by(EvidenceKind.sort, EvidenceKind.label))).scalars())

    async def labels(self) -> dict[str, str]:
        return {k.code: k.label for k in await self.kinds()}

    async def types(self, *, active_only: bool = False) -> list[ActivityType]:
        await self.ensure_defaults()
        q = select(ActivityType).order_by(ActivityType.sort, ActivityType.name)
        if active_only:
            q = q.where(ActivityType.active.is_(True))
        return list((await self.session.execute(q)).scalars())

    async def save_type(self, data: dict, *, type_id: uuid.UUID | None, actor_id: uuid.UUID) -> ActivityType:
        codes = {k.code for k in await self.kinds()}
        checklist = [c for c in dict.fromkeys(data.get("checklist") or []) if c in codes and c not in evidence.NOT_A_CHECK]
        name = (data.get("name") or "").strip()
        if not name:
            raise ValidationAppError("Give the type a name.")
        clash = (await self.session.execute(select(ActivityType).where(func.lower(ActivityType.name) == name.lower()))).scalars().first()
        if clash and clash.id != type_id:
            raise BusinessRuleViolationError(f"There is already a type called {clash.name}.")
        t = await self.session.get(ActivityType, type_id) if type_id else None
        if type_id and t is None:
            raise ResourceNotFoundError("Activity type not found.")
        if t is None:
            t = ActivityType(sort=1000)
            self.session.add(t)
        before = {"name": t.name, "checklist": t.checklist, "min_photos": t.min_photos, "needs_approval": t.needs_approval,
                  "on_portal": t.on_portal, "active": t.active} if type_id else None
        t.name, t.checklist = name[:60], checklist
        t.min_photos = max(0, min(60, int(data.get("min_photos") or 0)))
        t.needs_approval, t.on_portal = bool(data.get("needs_approval")), bool(data.get("on_portal"))
        t.active = bool(data.get("active", True))
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="activity.type_saved", entity_type="activity_type", entity_id=t.id, before=before,
                             after={"name": t.name, "checklist": t.checklist, "min_photos": t.min_photos, "needs_approval": t.needs_approval,
                                    "on_portal": t.on_portal, "active": t.active})
        return t

    async def add_kind(self, label: str, *, actor_id: uuid.UUID) -> EvidenceKind:
        label = (label or "").strip()
        if len(label) < 3:
            raise ValidationAppError("Name the item (at least 3 letters).")
        code = "X_" + re.sub(r"[^A-Z0-9]+", "_", label.upper()).strip("_")[:36]
        if (await self.session.execute(select(EvidenceKind).where(EvidenceKind.code == code))).scalars().first():
            raise BusinessRuleViolationError("That item is already on the list.")
        k = EvidenceKind(code=code, label=label[:80], built_in=False, sort=500)
        self.session.add(k)
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="activity.kind_added", entity_type="activity_evidence_kind", entity_id=k.id,
                             metadata={"label": k.label})
        return k

    # ------------------------------------------------------------------ access
    async def _employee_id(self, user_id: uuid.UUID) -> uuid.UUID | None:
        from app.employees.models import Employee

        return (await self.session.execute(select(Employee.id).where(Employee.user_id == user_id))).scalar_one_or_none()

    async def _is_coordinator(self, a: Activity, user) -> bool:
        emp = await self._employee_id(user.id)
        if emp is None:
            return False
        return bool((await self.session.execute(select(ActivityCoordinator).where(
            ActivityCoordinator.activity_id == a.id, ActivityCoordinator.employee_id == emp))).first())

    async def _get(self, activity_id: uuid.UUID, user) -> Activity:
        a = await self.session.get(Activity, activity_id)
        if a is None or not may_see_all(user):
            raise ResourceNotFoundError("Activity not found.")
        return a

    async def can_edit(self, a: Activity, user) -> bool:
        if _has(user, P.ACTIVITY_VERIFY):
            return a.status != "ARCHIVED"
        if a.status not in EDITABLE or not _has(user, P.ACTIVITY_RECORD):
            return False
        return a.created_by == user.id or await self._is_coordinator(a, user)

    async def _editable(self, activity_id: uuid.UUID, user, *, reason: str | None = None) -> Activity:
        a = await self._get(activity_id, user)
        if not await self.can_edit(a, user):
            if a.status == "VERIFIED":
                raise AuthorizationError("This record is verified and locked. Only someone who verifies activities can change it, with a reason.")
            raise AuthorizationError("You can change only activities you added or coordinate, until they are verified.")
        if a.status == "VERIFIED" and len((reason or "").strip()) < 5:
            raise BusinessRuleViolationError("This record is verified. Give the reason for the change (at least 5 letters): it is kept in the history.")
        return a

    # ------------------------------------------------------------------ numbers, status by date
    async def _next_number(self, year: int) -> str:
        prefix = f"ACT-{year}-"
        last = (await self.session.execute(select(func.max(Activity.number)).where(Activity.number.like(prefix + "%")))).scalar_one()
        n = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{n:04d}"

    async def settle_dates(self) -> int:
        """A planned activity whose last day has passed was held: mark it so (run on every list and by the daily round)."""
        r = await self.session.execute(update(Activity).where(Activity.status == "PLANNED", Activity.end_date < institute_today())
                                       .values(status="HELD", held_at=_now()))
        return r.rowcount or 0

    # ------------------------------------------------------------------ create / update
    def _clean(self, data: dict) -> dict:
        out = {k: data[k] for k in FIELDS if k in data}
        for k in ("title", "venue", "department", "about", "report", "expense_ref", "transport", "timings", "emergency_contact"):
            if k in out:
                out[k] = (out[k] or "").strip() or None
        if "title" in out and not out["title"]:
            raise ValidationAppError("Give the activity a title.")
        for k in ("budget", "spent"):
            if k in out and out[k] is not None:
                out[k] = Decimal(str(out[k]))
                if out[k] < 0:
                    raise ValidationAppError("Amounts cannot be negative.")
        for k in ("students_count", "staff_count", "guests_count"):
            if k in out and out[k] is not None and int(out[k]) < 0:
                raise ValidationAppError("Counts cannot be negative.")
        if "audience" in out:
            aud = []
            for x in out["audience"] or []:
                pid = str(x.get("program_id") or "").strip()
                sem = x.get("semester")
                if pid:
                    aud.append({"program_id": pid, "semester": int(sem) if sem not in (None, "") else None})
            out["audience"] = aud
        return out

    async def _set_people(self, a: Activity, data: dict) -> None:
        if "coordinator_ids" in data:
            from app.employees.models import Employee

            ids = {uuid.UUID(str(x)) for x in data["coordinator_ids"] or []}
            found = set((await self.session.execute(select(Employee.id).where(Employee.id.in_(ids or {uuid.uuid4()})))).scalars())
            if ids - found:
                raise ValidationAppError("A coordinator was not found among the staff.")
            await self.session.execute(ActivityCoordinator.__table__.delete().where(ActivityCoordinator.activity_id == a.id))
            for e in found:
                self.session.add(ActivityCoordinator(activity_id=a.id, employee_id=e))
        if "guests" in data:
            await self.session.execute(ActivityGuest.__table__.delete().where(ActivityGuest.activity_id == a.id))
            for g in (data["guests"] or [])[:30]:
                name = (g.get("name") or "").strip()
                if name:
                    self.session.add(ActivityGuest(activity_id=a.id, name=name[:120], designation=(g.get("designation") or "").strip()[:120] or None,
                                                   organisation=(g.get("organisation") or "").strip()[:150] or None,
                                                   phone=(g.get("phone") or "").strip()[:30] or None))

    def _check_dates(self, a: Activity) -> None:
        if a.end_date < a.start_date:
            raise ValidationAppError("The last day cannot be before the first day.")
        if a.start_time and a.end_time and a.start_date == a.end_date and a.end_time <= a.start_time:
            raise ValidationAppError("The end time must be after the start time.")

    async def create(self, data: dict, *, user) -> Activity:
        if not _has(user, P.ACTIVITY_RECORD) and not _has(user, P.ACTIVITY_VERIFY):
            raise AuthorizationError("You cannot add activities. Ask the administration for the right to record activities.")
        t = await self.session.get(ActivityType, uuid.UUID(str(data.get("type_id") or uuid.uuid4())))
        if t is None or not t.active:
            raise ValidationAppError("Choose the type of activity.")
        fields = self._clean(data)
        if not fields.get("title") or not fields.get("start_date"):
            raise ValidationAppError("Give the activity a title and its date.")
        fields.setdefault("end_date", fields["start_date"])
        fields.setdefault("show_on_portal", t.on_portal)
        a = Activity(type_id=t.id, status="DRAFT", created_by=user.id, number=await self._next_number(fields["start_date"].year), **fields)
        self._check_dates(a)
        self.session.add(a)
        await self.session.flush()
        await self._set_people(a, data)
        if not data.get("coordinator_ids"):
            emp = await self._employee_id(user.id)
            if emp:
                self.session.add(ActivityCoordinator(activity_id=a.id, employee_id=emp))
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.created", entity_type="activity", entity_id=a.id,
                             metadata={"number": a.number, "title": a.title, "type": t.name})
        return a

    async def update(self, activity_id: uuid.UUID, data: dict, *, user, reason: str | None = None) -> Activity:
        a = await self._editable(activity_id, user, reason=reason)
        if "type_id" in data and data["type_id"] and str(data["type_id"]) != str(a.type_id):
            t = await self.session.get(ActivityType, uuid.UUID(str(data["type_id"])))
            if t is None or not t.active:
                raise ValidationAppError("Choose the type of activity.")
            a.type_id = t.id
        fields = self._clean(data)
        before = {k: (str(getattr(a, k)) if getattr(a, k) is not None else None) for k in fields}
        for k, v in fields.items():
            setattr(a, k, v)
        self._check_dates(a)
        await self._set_people(a, data)
        await self.session.flush()
        changed = {k: (str(getattr(a, k)) if getattr(a, k) is not None else None) for k in fields}
        changed = {k: v for k, v in changed.items() if v != before.get(k)}
        if changed or "coordinator_ids" in data or "guests" in data:
            await self.audit.log(actor_user_id=user.id, action="activity.updated", entity_type="activity", entity_id=a.id,
                                 before={k: before[k] for k in changed}, after=changed,
                                 metadata={"reason": (reason or "").strip()[:300] or None, "locked": a.status == "VERIFIED"})
        await self._sync_calendar(a)
        return a

    # ------------------------------------------------------------------ the life of a record
    async def submit(self, activity_id: uuid.UUID, *, user) -> Activity:
        """Send a draft (or a returned one) on: held already, waiting for approval, or planned."""
        a = await self._editable(activity_id, user)
        if a.status not in ("DRAFT", "RETURNED"):
            raise BusinessRuleViolationError("Only a draft or a returned activity is sent on.")
        t = await self.session.get(ActivityType, a.type_id)
        today = institute_today()
        if a.end_date < today:
            a.status, a.held_at = "HELD", _now()                        # recorded after the event
        elif t.needs_approval and not _has(user, P.ACTIVITY_APPROVE):
            a.status, a.proposed_at = "PROPOSED", _now()
            await self._tell_approvers(a, user)
        else:
            a.status = "PLANNED"
            a.decided_by, a.decided_at = (user.id, _now()) if t.needs_approval else (None, None)
        a.decision_note = None
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.submitted", entity_type="activity", entity_id=a.id, metadata={"status": a.status})
        await self._sync_calendar(a)
        return a

    async def decide(self, activity_id: uuid.UUID, *, approve: bool, note: str | None, user) -> Activity:
        if not _has(user, P.ACTIVITY_APPROVE):
            raise AuthorizationError("You cannot approve activities.")
        a = await self._get(activity_id, user)
        if a.status != "PROPOSED":
            raise BusinessRuleViolationError("This activity is not waiting for approval.")
        if a.created_by == user.id and not _has(user, P.ACTIVITY_VERIFY):
            raise BusinessRuleViolationError("You proposed this activity, so someone else approves it.")
        note = (note or "").strip()
        if not approve and len(note) < 5:
            raise ValidationAppError("Say what should change (at least 5 letters).")
        a.status = "PLANNED" if approve else "RETURNED"
        a.decided_by, a.decided_at, a.decision_note = user.id, _now(), note[:500] or None
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.approved" if approve else "activity.returned", entity_type="activity",
                             entity_id=a.id, metadata={"note": a.decision_note})
        await self._tell_team(a, ("Approved: " if approve else "Returned: ") + a.title,
                              ("Approved. " if approve else "Returned to you: ") + (note or "go ahead and hold it, then add the photos, files and report."))
        await self._sync_calendar(a)
        return a

    async def mark_held(self, activity_id: uuid.UUID, *, user) -> Activity:
        a = await self._editable(activity_id, user)
        if a.status != "PLANNED":
            raise BusinessRuleViolationError("Only a planned activity can be marked as held.")
        if a.start_date > institute_today():
            raise BusinessRuleViolationError("It has not started yet.")
        a.status, a.held_at = "HELD", _now()
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.held", entity_type="activity", entity_id=a.id)
        return a

    async def verify(self, activity_id: uuid.UUID, *, user, reason: str | None = None) -> Activity:
        if not _has(user, P.ACTIVITY_VERIFY):
            raise AuthorizationError("You cannot verify activities.")
        a = await self._get(activity_id, user)
        if a.status != "HELD":
            raise BusinessRuleViolationError("Only an activity that has been held is verified.")
        ev = (await self.evidence_for([a]))[a.id]
        if not ev["complete"] and len((reason or "").strip()) < 10:
            raise BusinessRuleViolationError("Evidence is missing: " + ", ".join(ev["missing"]) +
                                             ". Add it first, or verify anyway with a reason (at least 10 letters).")
        a.status, a.verified_by, a.verified_at = "VERIFIED", user.id, _now()
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.verified", entity_type="activity", entity_id=a.id,
                             metadata={"missing": ev["missing"], "reason": (reason or "").strip()[:300] or None})
        await self._tell_team(a, "Verified: " + a.title, "The record is verified and locked. Thank you.")
        return a

    async def archive(self, activity_id: uuid.UUID, *, reason: str, user) -> Activity:
        a = await self._get(activity_id, user)
        reason = (reason or "").strip()
        if len(reason) < 5:
            raise ValidationAppError("Give the reason (at least 5 letters).")
        if a.status == "ARCHIVED":
            raise BusinessRuleViolationError("It is already archived.")
        own_early = a.status in ("DRAFT", "PROPOSED", "RETURNED") and await self.can_edit(a, user)
        if not (_has(user, P.ACTIVITY_VERIFY) or own_early):
            raise AuthorizationError("Only someone who verifies activities can archive this record.")
        prev = a.status
        a.status, a.archived_reason = "ARCHIVED", reason[:300]
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.archived", entity_type="activity", entity_id=a.id,
                             metadata={"reason": reason[:300], "was": prev})
        await self._sync_calendar(a)
        return a

    # ------------------------------------------------------------------ evidence: photos, files, links, students
    async def add_photo(self, activity_id: uuid.UUID, *, content: bytes, file_name: str, content_type: str | None, caption: str | None,
                        user, reason: str | None = None) -> ActivityPhoto:
        from app.core.storage import FileTooLargeError, UnsupportedFileTypeError, save_attachment

        a = await self._editable(activity_id, user, reason=reason)
        n = (await self.session.execute(select(func.count()).select_from(ActivityPhoto).where(ActivityPhoto.activity_id == a.id))).scalar_one()
        if n >= MAX_PHOTOS:
            raise BusinessRuleViolationError(f"An activity keeps up to {MAX_PHOTOS} photos. Remove one first.")
        try:
            key, _name, ct = save_attachment(entity_id=a.id, content=content, original_filename=file_name or "photo.jpg",
                                             declared_content_type=content_type, folder="activities")
        except (UnsupportedFileTypeError, FileTooLargeError) as exc:
            raise ValidationAppError(str(exc)) from exc
        if not ct.startswith("image/"):
            from app.core.storage import delete_file

            delete_file(key)
            raise ValidationAppError("That is not a photo. Add documents under Files.")
        p = ActivityPhoto(activity_id=a.id, storage_key=key, content_type=ct, caption=(caption or "").strip()[:200] or None,
                          is_cover=n == 0, uploaded_by=user.id)
        self.session.add(p)
        await self.session.flush()
        if a.status == "VERIFIED":
            await self.audit.log(actor_user_id=user.id, action="activity.photo_added", entity_type="activity", entity_id=a.id, metadata={"reason": reason})
        return p

    async def update_photo(self, photo_id: uuid.UUID, *, caption: str | None, cover: bool | None, user) -> ActivityPhoto:
        p = await self.session.get(ActivityPhoto, photo_id)
        if p is None:
            raise ResourceNotFoundError("Photo not found.")
        await self._editable(p.activity_id, user, reason="caption or cover photo")   # wording only: allowed on a verified record too
        if caption is not None:
            p.caption = caption.strip()[:200] or None
        if cover:
            await self.session.execute(update(ActivityPhoto).where(ActivityPhoto.activity_id == p.activity_id).values(is_cover=False))
            p.is_cover = True
        await self.session.flush()
        return p

    async def remove_photo(self, photo_id: uuid.UUID, *, user, reason: str | None = None) -> None:
        from app.core.storage import archive_file

        p = await self.session.get(ActivityPhoto, photo_id)
        if p is None:
            raise ResourceNotFoundError("Photo not found.")
        a = await self._editable(p.activity_id, user, reason=reason)
        was_cover = p.is_cover
        archive_file(p.storage_key)                                     # kept under archive/, never deleted
        await self.session.delete(p)
        await self.session.flush()
        if was_cover:
            nxt = (await self.session.execute(select(ActivityPhoto).where(ActivityPhoto.activity_id == a.id).order_by(ActivityPhoto.created_at))).scalars().first()
            if nxt:
                nxt.is_cover = True
        await self.audit.log(actor_user_id=user.id, action="activity.photo_removed", entity_type="activity", entity_id=a.id,
                             metadata={"caption": p.caption, "reason": reason})

    async def add_file(self, activity_id: uuid.UUID, *, kind: str, content: bytes, file_name: str, content_type: str | None, user,
                       reason: str | None = None) -> ActivityFile:
        from app.core.storage import FileTooLargeError, UnsupportedFileTypeError, save_attachment

        a = await self._editable(activity_id, user, reason=reason)
        if kind not in await self.labels():
            raise ValidationAppError("Choose what this file is.")
        try:
            key, name, ct = save_attachment(entity_id=a.id, content=content, original_filename=file_name or "file",
                                            declared_content_type=content_type, folder="activities")
        except (UnsupportedFileTypeError, FileTooLargeError) as exc:
            raise ValidationAppError(str(exc)) from exc
        f = ActivityFile(activity_id=a.id, kind=kind, storage_key=key, file_name=name, content_type=ct, size=len(content), uploaded_by=user.id)
        self.session.add(f)
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.file_added", entity_type="activity", entity_id=a.id,
                             metadata={"file": name, "kind": kind, "reason": reason})
        return f

    async def remove_file(self, file_id: uuid.UUID, *, user, reason: str | None = None) -> None:
        from app.core.storage import archive_file

        f = await self.session.get(ActivityFile, file_id)
        if f is None:
            raise ResourceNotFoundError("File not found.")
        a = await self._editable(f.activity_id, user, reason=reason)
        archive_file(f.storage_key)
        await self.session.delete(f)
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.file_removed", entity_type="activity", entity_id=a.id,
                             metadata={"file": f.file_name, "kind": f.kind, "reason": reason})

    async def add_link(self, activity_id: uuid.UUID, *, url: str, label: str | None, user, reason: str | None = None) -> ActivityLink:
        a = await self._editable(activity_id, user, reason=reason)
        url = (url or "").strip()
        if not re.match(r"^https://[^\s<>\"']{4,490}$", url):
            raise ValidationAppError("Paste the full link, starting with https://")
        lk = ActivityLink(activity_id=a.id, url=url, label=(label or "").strip()[:150] or None, added_by=user.id)
        self.session.add(lk)
        await self.session.flush()
        return lk

    async def remove_link(self, link_id: uuid.UUID, *, user, reason: str | None = None) -> None:
        lk = await self.session.get(ActivityLink, link_id)
        if lk is None:
            raise ResourceNotFoundError("Link not found.")
        a = await self._editable(lk.activity_id, user, reason=reason)
        await self.session.delete(lk)
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.link_removed", entity_type="activity", entity_id=a.id, metadata={"url": lk.url})

    async def set_participants(self, activity_id: uuid.UUID, *, rows: list[dict], user, reason: str | None = None) -> int:
        """Replace the list of students who took part: [{"student_id", "role"}]."""
        from app.students.models import Student

        a = await self._editable(activity_id, user, reason=reason)
        wanted = {}
        for r in rows[:3000]:
            role = (r.get("role") or "PARTICIPANT").upper()
            wanted[uuid.UUID(str(r["student_id"]))] = role if role in ROLES else "PARTICIPANT"
        found = set((await self.session.execute(select(Student.id).where(Student.id.in_(list(wanted) or [uuid.uuid4()])))).scalars())
        await self.session.execute(ActivityParticipant.__table__.delete().where(ActivityParticipant.activity_id == a.id))
        for sid in found:
            self.session.add(ActivityParticipant(activity_id=a.id, student_id=sid, role=wanted[sid]))
        await self.session.flush()
        await self.audit.log(actor_user_id=user.id, action="activity.participants_set", entity_type="activity", entity_id=a.id,
                             metadata={"count": len(found), "reason": reason})
        return len(found)

    async def match_rolls(self, text: str) -> dict:
        """Roll numbers pasted from an attendance sheet -> students (and the ones not found)."""
        from app.students.models import Student

        rolls = [r for r in dict.fromkeys(x.strip().upper() for x in re.split(r"[\s,;]+", text or "")) if r][:3000]
        found = {s.roll_number.upper(): s for s in (await self.session.execute(select(Student).where(
            func.upper(Student.roll_number).in_(rolls or ["-"])))).scalars()}
        return {"students": [{"id": str(s.id), "name": f"{s.first_name} {s.last_name}".strip(), "roll_number": s.roll_number} for s in found.values()],
                "not_found": [r for r in rolls if r not in found]}

    async def search_students(self, q: str) -> list[dict]:
        from app.students.models import Student

        q = (q or "").strip()
        if len(q) < 2:
            return []
        like = f"%{q}%"
        rows = (await self.session.execute(select(Student).where(
            (Student.roll_number.ilike(like)) | (func.concat(Student.first_name, " ", Student.last_name).ilike(like))).limit(20))).scalars()
        return [{"id": str(s.id), "name": f"{s.first_name} {s.last_name}".strip(), "roll_number": s.roll_number} for s in rows]

    # ------------------------------------------------------------------ reading
    async def evidence_for(self, activities: list[Activity]) -> dict:
        """Evidence checklist for many activities in a few grouped queries."""
        if not activities:
            return {}
        ids = [a.id for a in activities]
        labels = await self.labels()
        types = {t.id: t for t in await self.types()}
        photos = dict((await self.session.execute(select(ActivityPhoto.activity_id, func.count()).where(ActivityPhoto.activity_id.in_(ids))
                                                  .group_by(ActivityPhoto.activity_id))).all())
        guests = dict((await self.session.execute(select(ActivityGuest.activity_id, func.count()).where(ActivityGuest.activity_id.in_(ids))
                                                  .group_by(ActivityGuest.activity_id))).all())
        parts = dict((await self.session.execute(select(ActivityParticipant.activity_id, func.count()).where(ActivityParticipant.activity_id.in_(ids))
                                                 .group_by(ActivityParticipant.activity_id))).all())
        kinds: dict = {}
        for aid, kind in (await self.session.execute(select(ActivityFile.activity_id, ActivityFile.kind).where(ActivityFile.activity_id.in_(ids)).distinct())).all():
            kinds.setdefault(aid, set()).add(kind)
        out = {}
        for a in activities:
            t = types[a.type_id]
            out[a.id] = evidence.check(checklist=t.checklist or [], min_photos=t.min_photos, labels=labels, photos=photos.get(a.id, 0),
                                       file_kinds=kinds.get(a.id, set()), has_report_text=bool((a.report or "").strip()),
                                       guests=guests.get(a.id, 0), participants=parts.get(a.id, 0))
            out[a.id]["photos"] = photos.get(a.id, 0)
        return out

    async def list(self, *, user, q: str | None = None, year: str | None = None, type_id: uuid.UUID | None = None, department: str | None = None,
                   status: str | None = None, missing_only: bool = False, mine: bool = False, limit: int = 500) -> dict:
        if not may_see_all(user):
            raise AuthorizationError("You cannot see activity records.")
        await self.settle_dates()
        stmt = select(Activity).order_by(Activity.start_date.desc(), Activity.number.desc())
        if status:
            stmt = stmt.where(Activity.status == status)
        else:
            stmt = stmt.where(Activity.status != "ARCHIVED")
        if year and re.match(r"^\d{4}$", year):
            y = int(year)                                       # an academic year July..June starting this year
            stmt = stmt.where(Activity.start_date >= date(y, 7, 1), Activity.start_date < date(y + 1, 7, 1))
        if type_id:
            stmt = stmt.where(Activity.type_id == type_id)
        if department:
            stmt = stmt.where(Activity.department == department)
        if q and q.strip():
            like = f"%{q.strip()}%"
            gids = select(ActivityGuest.activity_id).where(ActivityGuest.name.ilike(like))
            stmt = stmt.where(Activity.title.ilike(like) | Activity.venue.ilike(like) | Activity.number.ilike(like) | Activity.id.in_(gids))
        if mine:
            emp = await self._employee_id(user.id)
            cids = select(ActivityCoordinator.activity_id).where(ActivityCoordinator.employee_id == (emp or uuid.uuid4()))
            stmt = stmt.where((Activity.created_by == user.id) | Activity.id.in_(cids))
        rows = list((await self.session.execute(stmt.limit(limit))).scalars())
        ev = await self.evidence_for(rows)
        types = {t.id: t.name for t in await self.types()}
        covers = {p.activity_id: p.id for p in (await self.session.execute(select(ActivityPhoto).where(
            ActivityPhoto.activity_id.in_([a.id for a in rows] or [uuid.uuid4()]), ActivityPhoto.is_cover.is_(True)))).scalars()}
        parts = dict((await self.session.execute(select(ActivityParticipant.activity_id, func.count()).where(
            ActivityParticipant.activity_id.in_([a.id for a in rows] or [uuid.uuid4()])).group_by(ActivityParticipant.activity_id))).all())
        items = []
        for a in rows:
            e = ev[a.id]
            needs_evidence = a.status in ("HELD", "VERIFIED") and not e["complete"]
            if missing_only and not needs_evidence:
                continue
            items.append({"id": str(a.id), "number": a.number, "title": a.title, "type": types.get(a.type_id), "type_id": str(a.type_id),
                          "status": a.status, "status_label": "Report complete" if a.status == "HELD" and e["complete"] else STATUS_LABEL[a.status],
                          "start_date": a.start_date, "end_date": a.end_date, "venue": a.venue, "department": a.department,
                          "cover_photo_id": str(covers[a.id]) if a.id in covers else None, "photos": e["photos"],
                          "evidence": {"done": e["done"], "total": e["total"], "complete": e["complete"], "missing": e["missing"]},
                          "students": a.students_count if a.students_count is not None else parts.get(a.id, 0)})
        all_rows = (await self.session.execute(select(Activity.status, Activity.students_count, Activity.id).where(Activity.status != "ARCHIVED"))).all()
        kpis = {"total": len(all_rows), "verified": sum(1 for s, *_ in all_rows if s == "VERIFIED"),
                "waiting": sum(1 for s, *_ in all_rows if s == "PROPOSED"),
                "missing": sum(1 for i in items if i["status"] in ("HELD", "VERIFIED") and not i["evidence"]["complete"]),
                "students": sum(n or 0 for _s, n, _i in all_rows)}
        return {"items": items, "kpis": kpis}

    async def detail(self, activity_id: uuid.UUID, *, user) -> dict:
        from app.employees.models import Employee
        from app.students.models import Student

        await self.settle_dates()
        a = await self._get(activity_id, user)
        t = await self.session.get(ActivityType, a.type_id)
        ev = (await self.evidence_for([a]))[a.id]
        labels = await self.labels()
        coords = (await self.session.execute(select(Employee).join(ActivityCoordinator, ActivityCoordinator.employee_id == Employee.id)
                                             .where(ActivityCoordinator.activity_id == a.id))).scalars().all()
        guests = (await self.session.execute(select(ActivityGuest).where(ActivityGuest.activity_id == a.id))).scalars().all()
        photos = (await self.session.execute(select(ActivityPhoto).where(ActivityPhoto.activity_id == a.id)
                                             .order_by(ActivityPhoto.is_cover.desc(), ActivityPhoto.created_at))).scalars().all()
        files = (await self.session.execute(select(ActivityFile).where(ActivityFile.activity_id == a.id).order_by(ActivityFile.created_at))).scalars().all()
        links = (await self.session.execute(select(ActivityLink).where(ActivityLink.activity_id == a.id).order_by(ActivityLink.created_at))).scalars().all()
        parts = (await self.session.execute(select(Student, ActivityParticipant.role).join(ActivityParticipant, ActivityParticipant.student_id == Student.id)
                                            .where(ActivityParticipant.activity_id == a.id).order_by(Student.first_name))).all()
        history = await self._history(a.id)
        can_edit = await self.can_edit(a, user)
        out = {k: getattr(a, k) for k in FIELDS}
        out.update({"id": str(a.id), "number": a.number, "type_id": str(a.type_id), "type": t.name, "status": a.status,
                    "status_label": "Report complete" if a.status == "HELD" and ev["complete"] else STATUS_LABEL[a.status],
                    "committee_id": str(a.committee_id) if a.committee_id else None, "decision_note": a.decision_note,
                    "archived_reason": a.archived_reason, "evidence": ev, "calendar_event_id": str(a.calendar_event_id) if a.calendar_event_id else None,
                    "coordinators": [{"id": str(e.id), "name": f"{e.first_name} {e.last_name}".strip()} for e in coords],
                    "guests": [{"name": g.name, "designation": g.designation, "organisation": g.organisation, "phone": g.phone} for g in guests],
                    "photos": [{"id": str(p.id), "caption": p.caption, "is_cover": p.is_cover} for p in photos],
                    "files": [{"id": str(f.id), "kind": f.kind, "kind_label": labels.get(f.kind, f.kind), "file_name": f.file_name, "size": f.size,
                               "created_at": f.created_at} for f in files],
                    "links": [{"id": str(lk.id), "url": lk.url, "label": lk.label} for lk in links],
                    "participants": [{"id": str(s.id), "name": f"{s.first_name} {s.last_name}".strip(), "roll_number": s.roll_number, "role": role}
                                     for s, role in parts],
                    "history": history,
                    "can": {"edit": can_edit, "submit": can_edit and a.status in ("DRAFT", "RETURNED"),
                            "approve": a.status == "PROPOSED" and _has(user, P.ACTIVITY_APPROVE) and (a.created_by != user.id or _has(user, P.ACTIVITY_VERIFY)),
                            "mark_held": can_edit and a.status == "PLANNED" and a.start_date <= institute_today(),
                            "verify": a.status == "HELD" and _has(user, P.ACTIVITY_VERIFY),
                            "archive": a.status != "ARCHIVED" and (_has(user, P.ACTIVITY_VERIFY) or (can_edit and a.status in ("DRAFT", "PROPOSED", "RETURNED"))),
                            "locked": a.status == "VERIFIED"}})
        return out

    async def _history(self, activity_id: uuid.UUID) -> list[dict]:
        from app.audit.models import AuditLog
        from app.auth.models import User
        from app.employees.models import Employee

        words = {"activity.created": "added it", "activity.updated": "changed the details", "activity.submitted": "sent it on",
                 "activity.approved": "approved it", "activity.returned": "returned it", "activity.held": "marked it held",
                 "activity.verified": "verified and locked it", "activity.archived": "archived it", "activity.file_added": "added a file",
                 "activity.file_removed": "removed a file", "activity.photo_removed": "removed a photo", "activity.photo_added": "added a photo",
                 "activity.participants_set": "updated the students", "activity.link_removed": "removed a link"}
        rows = (await self.session.execute(select(AuditLog, func.coalesce(func.nullif(func.trim(func.concat(Employee.first_name, " ", Employee.last_name)), ""), User.username))
                                           .outerjoin(User, User.id == AuditLog.actor_user_id).outerjoin(Employee, Employee.user_id == AuditLog.actor_user_id)
                                           .where(AuditLog.entity_type == "activity", AuditLog.entity_id == activity_id)
                                           .order_by(AuditLog.created_at.desc()).limit(60))).all()
        out = []
        for log, who in rows:
            meta = log.log_metadata or {}
            extra = meta.get("reason") or meta.get("note") or meta.get("file")
            out.append({"at": log.created_at, "who": who or "System", "what": words.get(log.action, log.action), "detail": extra})
        return out

    # ------------------------------------------------------------------ notices, calendar
    async def _tell_approvers(self, a: Activity, user) -> None:
        from app.access.resolve import users_with_permission
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification

        for uid in await users_with_permission(self.session, P.ACTIVITY_APPROVE, exclude=user.id):
            await create_notification(self.session, user_id=uid, category=NotificationCategory.TASK, title=f"Activity to approve: {a.title}",
                                      message=f"{a.start_date:%d %b %Y}" + (f" · {a.venue}" if a.venue else "") + ". Approve it or return it with a note.",
                                      link=f"/dashboard/activities#a/{a.id}")

    async def _tell_team(self, a: Activity, title: str, message: str) -> None:
        from app.employees.models import Employee
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification

        users = set((await self.session.execute(select(Employee.user_id).join(ActivityCoordinator, ActivityCoordinator.employee_id == Employee.id)
                                                .where(ActivityCoordinator.activity_id == a.id, Employee.user_id.is_not(None)))).scalars())
        if a.created_by:
            users.add(a.created_by)
        for uid in users:
            await create_notification(self.session, user_id=uid, category=NotificationCategory.TASK, title=title[:150], message=message[:1000],
                                      link=f"/dashboard/activities#a/{a.id}")

    async def _sync_calendar(self, a: Activity) -> None:
        """Planned and later: on the academic calendar as an event (when the coordinator asked for it); taken off when
        archived. Only the calendar entry this record made is ever touched."""
        from app.calendar.models import CalendarEvent

        ev = await self.session.get(CalendarEvent, a.calendar_event_id) if a.calendar_event_id else None
        if ev is None:
            return
        if a.status == "ARCHIVED":
            await self.session.delete(ev)
            a.calendar_event_id = None
        else:
            ev.title, ev.start_date, ev.end_date = a.title[:150], a.start_date, a.end_date
            ev.details = (a.venue or None)
        await self.session.flush()

    async def put_on_calendar(self, activity_id: uuid.UUID, *, on: bool, user) -> Activity:
        from app.calendar.models import CalendarEvent

        a = await self._editable(activity_id, user)
        if on and a.calendar_event_id is None:
            ev = CalendarEvent(title=a.title[:150], kind="EVENT", start_date=a.start_date, end_date=a.end_date, details=a.venue,
                               for_students=True, for_staff=True, created_by=user.id)
            self.session.add(ev)
            await self.session.flush()
            a.calendar_event_id = ev.id
        elif not on and a.calendar_event_id is not None:
            ev = await self.session.get(CalendarEvent, a.calendar_event_id)
            if ev is not None:
                await self.session.delete(ev)
            a.calendar_event_id = None
        await self.session.flush()
        return a
