"""SMS to students and guardians.

Queueing: other modules call queue_for_student(...) when something happens
(attendance fine, datesheet published, results published, fee overdue). Each
event can be switched off in Settings -> Institute Policy (SMS costs money),
and so can copies to the guardian. Messages are rows in sms_messages, so the
administration can see exactly what went out and retry failures.

Sending: send_pending() is called by the sender process (scripts/sms_sender.py,
every 30 seconds) and by the "Send now" button. It works with any provider that
takes a plain web request (most Pakistani bulk-SMS companies, Twilio-style
gateways). Configure in .env:

  SMS_PROVIDER_URL      e.g. https://api.example.pk/send?api_key={api_key}&to={to}&from={sender}&text={message}
  SMS_PROVIDER_METHOD   GET (default) or POST
  SMS_PROVIDER_BODY     for POST: form body template, e.g. to={to}&message={message}&sender={sender}
  SMS_API_KEY, SMS_SENDER_ID
  SMS_SUCCESS_MARKER    optional text the provider's reply must contain to count as sent
  SMS_NUMBER_FORMAT     92 (923001234567, default), +92 (+923001234567) or 0 (03001234567)

With no SMS_PROVIDER_URL every message is recorded as LOGGED and nothing is sent,
so the system can go live before the SMS contract is signed.

WhatsApp (app/sms/whatsapp.py, set up in Settings): when it is on, every message is offered to WhatsApp first and
goes by SMS only if WhatsApp could not take it. A message can carry a document (challan, receipt, result card,
certificate) that is sent on WhatsApp only.
"""
from __future__ import annotations

import time
import re
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, quote_plus

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ValidationAppError
from app.sms.models import SmsMessage, SmsStatus

MAX_ATTEMPTS = 3
MAX_BODY = 300
URGENT = frozenset({"SECURITY", "TEST", "PASSWORD_RESET", "FEE_PAID", "FEE_PAID_ONLINE"})   # go even in the quiet hours
RETRY_DAYS = 3                       # "Retry failed" re-sends only this recent: an old reminder is no longer true
SAME_WITHIN_MINUTES = 10             # the same text to the same number again this soon is dropped (a double click, an event run twice)


def quiet_now(now_local: datetime | None = None) -> bool:
    """Inside the quiet hours (Settings -> SMS)? From 21 to 8 means 21:00 to 07:59."""
    from app.core.clock import institute_now

    a, b = int(settings.sms_quiet_from_hour or 0) % 24, int(settings.sms_quiet_to_hour or 0) % 24
    if a == b:
        return False
    h = (now_local or institute_now()).hour
    return (a <= h < b) if a < b else (h >= a or h < b)
EVENT_SWITCH = {"ATTENDANCE_FINE": "sms_on_attendance_fine", "ATTENDANCE_WARNING": "sms_on_attendance_warning", "DATESHEET": "sms_on_datesheet",
                "RESULTS": "sms_on_results", "FEE_OVERDUE": "sms_on_fee_overdue",
                "SECURITY": "sms_on_security_alert", "FEE_REMINDER": "sms_on_fee_reminder", "PARENT_WEEKLY": "sms_on_parent_weekly",
                "FEE_PAID": "sms_on_fee_paid", "WARNING": "sms_on_warning", "CERTIFICATE_READY": "sms_on_certificate_ready",
                "EXAM_DUTY": "sms_on_exam_duty", "REG_NO": "sms_on_reg_no_reminder"}


def normalize_pk_mobile(raw: str | None) -> str | None:
    """A Pakistani mobile number as the provider wants it, or None when it is not a mobile number.
    Accepts 0300-1234567, 03001234567, 3001234567, 923001234567, +92 300 1234567, 0092300..."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("0092"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("03"):
        core = digits[1:]
    elif len(digits) == 12 and digits.startswith("923"):
        core = digits[2:]
    elif len(digits) == 10 and digits.startswith("3"):
        core = digits
    else:
        return None
    fmt = settings.sms_number_format
    return {"+92": "+92" + core, "0": "0" + core}.get(fmt, "92" + core)


LOGIN_EVENT = "LOGIN_DETAILS"                     # a student's username and one-time password (app/students/logins.py)
_PASSWORD = re.compile(r"Password: \S+")


def hide_login_password(text: str) -> str:
    """A login message's password, hidden: in the SMS log it is shown only to the student it was sent to."""
    return _PASSWORD.sub("Password: (hidden)", text or "")


def _hide_sent_logins(msgs) -> None:
    """Once a login message has left the queue (sent, failed or only logged), its password is not kept in the log."""
    for m in msgs:
        if m.event == LOGIN_EVENT and m.status != SmsStatus.QUEUED:
            m.body = hide_login_password(m.body)


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_BODY else text[: MAX_BODY - 1] + "…"


class SmsService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---------------------------------------------------------------- queueing
    async def _same_recently(self, number: str | None, body: str, student_id: uuid.UUID | None = None) -> bool:
        """The same text already queued or sent to this number (about the same student) in the last few minutes.
        Per student: siblings who share a parent's number each get their own message, even when the words are the same."""
        norm = normalize_pk_mobile(number)
        if not norm:
            return False
        since = datetime.now(timezone.utc) - timedelta(minutes=SAME_WITHIN_MINUTES)
        rows = (await self.session.execute(select(SmsMessage.to_number).where(
            SmsMessage.body == _clip(body), SmsMessage.created_at >= since,
            SmsMessage.student_id == student_id if student_id is not None else SmsMessage.student_id.is_(None),
            SmsMessage.status.in_((SmsStatus.QUEUED, SmsStatus.SENT))))).scalars().all()
        return any(normalize_pk_mobile(n) == norm for n in rows)

    async def queue_for_student(self, student_id: uuid.UUID, *, event: str, body: str, guardian_body: str | None = None,
                                once_within_days: int | None = None, attachment: str | None = None, to_guardian: bool = True) -> int:
        """Queue to the student's mobile and (policy permitting) the primary guardian's. Returns how many were queued.
        once_within_days: skip if this event already went to this student that recently (reminders).
        to_guardian=False: the student only (something only the student can do, such as giving their Reg No)."""
        switch = EVENT_SWITCH.get(event)
        if switch and not int(getattr(settings, switch, 1)):
            return 0
        from app.students.models import Student, StudentGuardian

        student = await self.session.get(Student, student_id)
        if student is None:
            return 0
        if once_within_days:
            since = datetime.now(timezone.utc) - timedelta(days=once_within_days)
            recent = (await self.session.execute(select(func.count()).select_from(SmsMessage).where(
                SmsMessage.student_id == student_id, SmsMessage.event == event, SmsMessage.created_at >= since))).scalar_one()
            if recent:
                return 0
        targets = [("STUDENT", student.contact_no, body)] if student.contact_no else []
        if to_guardian and int(settings.sms_to_guardian):
            g = (await self.session.execute(select(StudentGuardian).where(StudentGuardian.student_id == student_id)
                                            .order_by(StudentGuardian.is_primary.desc()))).scalars().first()
            if g is not None and g.contact_no:
                targets.append(("GUARDIAN", g.contact_no, guardian_body or body))
        seen, n = set(), 0
        for who, number, text in targets:
            norm = normalize_pk_mobile(number)
            if norm in seen and norm is not None:
                continue                                  # student and guardian share a phone: one message
            seen.add(norm)
            if await self._same_recently(number, text, student_id):
                continue
            self.session.add(SmsMessage(to_number=(number or "")[:20], recipient=who, body=_clip(text), event=event, student_id=student_id,
                                        attachment=attachment, status=SmsStatus.QUEUED if norm else SmsStatus.SKIPPED,
                                        last_error=None if norm else "Not a valid Pakistani mobile number"))
            n += 1 if norm else 0
        await self.session.flush()
        return n

    async def queue_to_guardian(self, student_id: uuid.UUID, *, event: str, body: str, attachment: str | None = None) -> int:
        """To the student's primary guardian only (a note meant for the family, not the student)."""
        switch = EVENT_SWITCH.get(event)
        if (switch and not int(getattr(settings, switch, 1))) or not int(settings.sms_to_guardian):
            return 0
        from app.students.models import StudentGuardian

        g = (await self.session.execute(select(StudentGuardian).where(StudentGuardian.student_id == student_id)
                                        .order_by(StudentGuardian.is_primary.desc()))).scalars().first()
        if g is None or not g.contact_no:
            return 0
        norm = normalize_pk_mobile(g.contact_no)
        if await self._same_recently(g.contact_no, body, student_id):
            return 0
        self.session.add(SmsMessage(to_number=g.contact_no[:20], recipient="GUARDIAN", body=_clip(body), event=event, student_id=student_id,
                                    attachment=attachment, status=SmsStatus.QUEUED if norm else SmsStatus.SKIPPED,
                                    last_error=None if norm else "Not a valid Pakistani mobile number"))
        await self.session.flush()
        return 1 if norm else 0

    async def queue_to_number(self, number: str, *, event: str, body: str) -> int:
        """To someone who is not (yet) a student, e.g. an applicant. Uses the same on/off switch as the event."""
        switch = EVENT_SWITCH.get(event)
        if switch and not int(getattr(settings, switch, 1)):
            return 0
        norm = normalize_pk_mobile(number)
        if await self._same_recently(number, body):
            return 0
        self.session.add(SmsMessage(to_number=(number or "")[:20], recipient="APPLICANT", body=_clip(body), event=event,
                                    status=SmsStatus.QUEUED if norm else SmsStatus.SKIPPED,
                                    last_error=None if norm else "Not a valid Pakistani mobile number"))
        await self.session.flush()
        return 1 if norm else 0

    async def queue_to_staff(self, employee, *, event: str, body: str) -> int:
        """To a member of staff's own mobile (their employee record)."""
        switch = EVENT_SWITCH.get(event)
        if switch and not int(getattr(settings, switch, 1)):
            return 0
        norm = normalize_pk_mobile(employee.contact_no)
        if not norm or await self._same_recently(norm, body):
            return 0
        self.session.add(SmsMessage(to_number=norm[:20], recipient="STAFF", body=_clip(body), event=event, status=SmsStatus.QUEUED))
        await self.session.flush()
        return 1

    async def queue_to_admins(self, *, event: str, body: str, admin_user_ids: list) -> int:
        """To the administrators' own mobiles (their employee record) and the institute phone when it is a mobile."""
        switch = EVENT_SWITCH.get(event)
        if switch and not int(getattr(settings, switch, 1)):
            return 0
        from app.employees.models import Employee

        numbers = list((await self.session.execute(select(Employee.contact_no).where(Employee.user_id.in_(admin_user_ids)))).scalars().all()) if admin_user_ids else []
        numbers.append(settings.institute_phone or "")
        seen, n = set(), 0
        for number in numbers:
            norm = normalize_pk_mobile(number)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            self.session.add(SmsMessage(to_number=number[:20], recipient="ADMIN", body=_clip(body), event=event, status=SmsStatus.QUEUED))
            n += 1
        await self.session.flush()
        return n

    async def bulk(self, *, audience: str, message: str, program_id=None, semester: int | None = None, section: str | None = None,
                   defaulters_only: bool = False, job_role_id=None, dry_run: bool = True, actor_id=None) -> dict:
        """One message to many: all students (narrowed by program / semester / section / fee defaulters) or all staff (optionally one job role).
        `dry_run` only counts who would receive it. A phone number that appears twice (e.g. two siblings, one guardian) is sent to once."""
        from app.core.exceptions import ValidationAppError

        message = (message or "").strip()
        if not 5 <= len(message) <= 300:
            raise ValidationAppError("The message must be between 5 and 300 characters.")
        if audience not in ("STUDENTS", "STAFF"):
            raise ValidationAppError("Choose who the message is for: students or staff.")
        numbers: list[tuple[str, str]] = []                                  # (raw number, who)
        if audience == "STAFF":
            from app.employees.models import Employee, EmployeeStatus

            stmt = select(Employee.contact_no).where(Employee.status.in_((EmployeeStatus.ACTIVE, EmployeeStatus.ON_LEAVE)))
            if job_role_id:
                stmt = stmt.where(Employee.job_role_id == job_role_id)
            numbers = [(n, "STAFF") for n in (await self.session.execute(stmt)).scalars()]
        else:
            from app.academics.models import CourseOffering, Enrollment, EnrollmentStatus
            from app.students.models import Student, StudentGuardian, StudentStatus

            stmt = select(Student.id, Student.contact_no).where(Student.status == StudentStatus.ACTIVE)
            if program_id:
                stmt = stmt.where(Student.program_id == program_id)
            if semester:
                stmt = stmt.where(Student.current_semester == semester)
            if section:
                stmt = stmt.where(Student.id.in_(select(Enrollment.student_id).join(CourseOffering, CourseOffering.id == Enrollment.course_offering_id).where(
                    func.lower(CourseOffering.section_label) == section.strip().lower(), Enrollment.status == EnrollmentStatus.ENROLLED)))
            rows = (await self.session.execute(stmt)).all()
            if defaulters_only:
                from app.reports.finance_service import FinanceReportService

                owing = {p["student_id"] for p in (await FinanceReportService(self.session).defaulters(program_id=program_id, semester=semester))["students"]}
                rows = [r for r in rows if r[0] in owing]
            ids = [r[0] for r in rows]
            numbers = [(r[1], "STUDENT") for r in rows]
            if ids and int(settings.sms_to_guardian):
                g = (await self.session.execute(select(StudentGuardian.student_id, StudentGuardian.contact_no).where(
                    StudentGuardian.student_id.in_(ids), StudentGuardian.is_primary.is_(True)))).all()
                numbers += [(n, "GUARDIAN") for _, n in g]
        valid, seen, invalid = [], set(), 0
        for raw, who in numbers:
            norm = normalize_pk_mobile(raw)
            if not norm:
                invalid += 1
            elif norm not in seen:
                seen.add(norm)
                valid.append((raw, who))
        result = {"recipients": len(valid), "sample": [r for r, _ in valid[:6]], "without_valid_number": invalid, "queued": 0}
        if dry_run:
            return result
        for raw, who in valid:
            self.session.add(SmsMessage(to_number=(raw or "")[:20], recipient=who, body=_clip(message), event="BULK", status=SmsStatus.QUEUED))
        await self.session.flush()
        from app.audit.service import AuditService

        await AuditService(self.session).log(actor_user_id=actor_id, action="sms.bulk_queued", entity_type="sms", entity_id=None,
                                             metadata={"audience": audience, "recipients": len(valid), "program_id": str(program_id) if program_id else None,
                                                       "semester": semester, "section": section, "defaulters_only": defaulters_only})
        result["queued"] = len(valid)
        return result

    async def queue_test(self, number: str, body: str) -> SmsMessage:
        if normalize_pk_mobile(number) is None:
            raise ValidationAppError("Enter a Pakistani mobile number, e.g. 0300-1234567.")
        msg = SmsMessage(to_number=number[:20], recipient="TEST", body=_clip(body), event="TEST", status=SmsStatus.QUEUED, channel="SMS")   # SMS only
        self.session.add(msg)
        await self.session.flush()
        return msg

    # ---------------------------------------------------------------- sending
    @staticmethod
    def _request(number: str, body: str) -> tuple[str, str, str | None]:
        enc = {"to": quote(number), "message": quote(body), "sender": quote(settings.sms_sender_id or ""), "api_key": quote(settings.sms_api_key or "")}
        url = settings.sms_provider_url
        for k, v in enc.items():
            url = url.replace("{" + k + "}", v)
        method = (settings.sms_provider_method or "GET").upper()
        data = None
        if method == "POST" and settings.sms_provider_body:
            data = settings.sms_provider_body
            for k, v in {"to": number, "message": body, "sender": settings.sms_sender_id or "", "api_key": settings.sms_api_key or ""}.items():
                data = data.replace("{" + k + "}", quote_plus(v))
        return method, url, data

    async def _deliver(self, client: httpx.AsyncClient, msg: SmsMessage) -> None:
        number = normalize_pk_mobile(msg.to_number)
        msg.attempts += 1
        try:
            method, url, data = self._request(number, msg.body)
            resp = await client.request(method, url, content=data,
                                        headers={"Content-Type": "application/x-www-form-urlencoded"} if data else None)
            text = resp.text[:2000]
            ok = 200 <= resp.status_code < 300 and (not settings.sms_success_marker or settings.sms_success_marker in text)
            if ok:
                msg.status, msg.sent_at, msg.last_error = SmsStatus.SENT, datetime.now(timezone.utc), None
                msg.provider_reference = text.strip()[:120] or None
                return
            msg.last_error = f"HTTP {resp.status_code}: {text.strip()[:250]}"
        except httpx.HTTPError as exc:
            msg.last_error = f"{type(exc).__name__}: {str(exc)[:250]}"
        if msg.attempts >= MAX_ATTEMPTS:
            msg.status = SmsStatus.FAILED

    async def send_pending(self, *, limit: int = 100, client: httpx.AsyncClient | None = None, time_budget: float | None = None) -> dict:
        """Send queued messages. With `time_budget` (seconds), stop starting new deliveries once it is used up; the rest stay queued for the next round."""
        stmt = select(SmsMessage).where(SmsMessage.status == SmsStatus.QUEUED)
        if quiet_now():                                   # night: only what can't wait (Settings -> SMS, quiet hours)
            stmt = stmt.where(SmsMessage.event.in_(URGENT))
        daily = int(settings.sms_daily_limit or 0)
        if daily > 0:
            from zoneinfo import ZoneInfo

            from app.core.clock import institute_today

            start = datetime.combine(institute_today(), datetime.min.time(), tzinfo=ZoneInfo(settings.institute_timezone)).astimezone(timezone.utc)
            sent_today = (await self.session.execute(select(func.count()).select_from(SmsMessage).where(
                SmsMessage.status == SmsStatus.SENT, SmsMessage.sent_at >= start))).scalar_one()
            room = daily - sent_today
            if room <= 0:
                stmt = stmt.where(SmsMessage.event.in_(URGENT))   # the day's limit is used: the rest wait for tomorrow
            else:
                limit = min(limit, room)
        msgs = list((await self.session.execute(stmt.order_by(SmsMessage.created_at).limit(limit).with_for_update(skip_locked=True))).scalars())
        if not msgs:
            return {"processed": 0, "sent": 0, "failed": 0, "logged": 0}
        from app.licence.state import load as load_licence

        lic = await load_licence(self.session)
        if lic.set and lic.modules is not None and "messaging" not in lic.modules:     # switched off by the plan (owner console)
            for m in msgs:
                m.status, m.last_error = SmsStatus.LOGGED, "SMS & WhatsApp is not part of this institute's plan"
            _hide_sent_logins(msgs)
            return {"processed": len(msgs), "sent": 0, "failed": 0, "logged": len(msgs)}
        from app.sms import whatsapp

        wa = await whatsapp.load_config(self.session)
        if not settings.sms_provider_url and not wa.ready:
            for m in msgs:
                m.status, m.last_error = SmsStatus.LOGGED, "No SMS provider configured (SMS_PROVIDER_URL)"
            _hide_sent_logins(msgs)
            await self.session.flush()
            return {"processed": len(msgs), "sent": 0, "failed": 0, "logged": len(msgs)}
        own = client is None
        client = client or httpx.AsyncClient(timeout=15)
        try:
            started = time.monotonic()
            done = []
            for m in msgs:
                if time_budget is not None and done and time.monotonic() - started >= time_budget:
                    break
                await self._send_one(client, wa, m)
                done.append(m)
            msgs = done
        finally:
            if own:
                await client.aclose()
        _hide_sent_logins(msgs)
        await self.session.flush()
        return {"processed": len(msgs), "sent": sum(m.status == SmsStatus.SENT for m in msgs),
                "failed": sum(m.status == SmsStatus.FAILED for m in msgs), "logged": 0}

    async def _send_one(self, client: httpx.AsyncClient, wa, m: SmsMessage) -> None:
        """WhatsApp first (when it is on and this message has not already been passed to SMS), then SMS."""
        from app.sms import whatsapp

        if wa.ready and m.channel != "SMS":
            ok, info = await whatsapp.send(client, wa, normalize_pk_mobile(m.to_number), m.body, m.attachment)
            if ok:
                m.status, m.channel, m.sent_at, m.last_error = SmsStatus.SENT, "WHATSAPP", datetime.now(timezone.utc), None
                m.provider_reference = info or None
                m.attempts += 1
                return
            m.whatsapp_error = info[:300]
            if not settings.sms_provider_url:                     # nothing to fall back to: retry WhatsApp in the next rounds
                m.attempts += 1
                m.last_error = f"WhatsApp: {info}"[:300]
                if m.attempts >= MAX_ATTEMPTS:
                    m.status = SmsStatus.FAILED
                return
            m.channel = "SMS"
        await self._deliver(client, m)
        if m.status == SmsStatus.SENT:
            m.channel = "SMS"

    async def retry_failed(self) -> int:
        # only recent ones: a fee reminder or a result from weeks ago (e.g. logged before the SMS company was set up) is
        # out of date, and re-sending all of them at once would cost money for nothing
        since = datetime.now(timezone.utc) - timedelta(days=RETRY_DAYS)
        failed = list((await self.session.execute(select(SmsMessage).where(SmsMessage.status.in_([SmsStatus.FAILED, SmsStatus.LOGGED]),
                                                                           SmsMessage.created_at >= since,
                                                                           SmsMessage.event != LOGIN_EVENT))).scalars())  # password hidden: send again from Students
        for m in failed:
            m.status, m.attempts = SmsStatus.QUEUED, 0
            if m.recipient != "TEST":
                m.channel = None                                   # WhatsApp gets another chance first
        await self.session.flush()
        return len(failed)

    # ---------------------------------------------------------------- reminders
    async def queue_fee_overdue_reminders(self) -> int:
        """One reminder per student with any overdue instalment, at most once a week; none while a promise to pay runs
        (app/fees/defaulters.py) or when the office already sent a fee SMS today."""
        from app.fees.assignment_service import FeeStatusCalculator
        from app.fees.models import AssignmentStatus, FeeAssignment, FeeLedgerEntry, FeeStructure, PayerType

        rows = (await self.session.execute(select(FeeAssignment, FeeStructure).join(FeeStructure, FeeStructure.id == FeeAssignment.fee_structure_id)
                                           .where(FeeAssignment.payer_type == PayerType.STUDENT, FeeAssignment.status == AssignmentStatus.ACTIVE))).all()
        overdue: dict = {}
        for a, s in rows:
            entries = list((await self.session.execute(select(FeeLedgerEntry).where(FeeLedgerEntry.fee_assignment_id == a.id))).scalars())
            amount = sum(r["remaining"] for r in FeeStatusCalculator.installments(entries, None) if r["status"] == "OVERDUE")
            if amount > 0.005:
                overdue[a.payer_id] = overdue.get(a.payer_id, 0.0) + amount
        if overdue:                                       # a promise to pay running, or a fee SMS sent by the office today: skip
            from app.fees.defaulters import active_promises, day_start_utc

            promised = set(await active_promises(self.session, list(overdue)))
            today = set((await self.session.execute(select(SmsMessage.student_id).where(
                SmsMessage.student_id.in_(list(overdue)), SmsMessage.event == "FEE_DEFAULTER", SmsMessage.created_at >= day_start_utc()))).scalars())
            overdue = {k: v for k, v in overdue.items() if k not in promised and k not in today}
        n = 0
        for sid, amount in overdue.items():
            n += await self.queue_for_student(
                sid, event="FEE_OVERDUE", once_within_days=7,
                body=f"{settings.app_name}: fee of Rs. {amount:,.0f} is overdue. Please pay at the bank or accounts office. Challan: My Fees in the portal.")
        return n

    # ---------------------------------------------------------------- what admin sees
    async def overview(self, *, status: SmsStatus | None = None, limit: int = 200) -> dict:
        since = datetime.now(timezone.utc) - timedelta(days=7)
        counts = {(k.value if hasattr(k, "value") else k): n for k, n in (await self.session.execute(
            select(SmsMessage.status, func.count()).where(SmsMessage.created_at >= since).group_by(SmsMessage.status))).all()}
        stmt = select(SmsMessage).order_by(SmsMessage.created_at.desc()).limit(limit)
        if status:
            stmt = stmt.where(SmsMessage.status == status)
        items = [{"id": m.id, "created_at": m.created_at, "to_number": m.to_number, "recipient": m.recipient, "event": m.event,
                  "status": m.status.value, "attempts": m.attempts, "body": hide_login_password(m.body) if m.event == LOGIN_EVENT else m.body, "last_error": m.last_error, "sent_at": m.sent_at,
                  "channel": m.channel, "attachment": (m.attachment or "").split(":", 1)[0] or None, "whatsapp_error": m.whatsapp_error}
                 for m in (await self.session.execute(stmt)).scalars()]
        from app.sms import whatsapp

        wa = await whatsapp.load_config(self.session)
        by_channel = {k or "NONE": n for k, n in (await self.session.execute(select(SmsMessage.channel, func.count()).where(
            SmsMessage.created_at >= since, SmsMessage.status == SmsStatus.SENT).group_by(SmsMessage.channel))).all()}
        return {"provider_configured": bool(settings.sms_provider_url), "whatsapp_on": wa.ready, "last_7_days": counts,
                "sent_by_channel": {"WHATSAPP": by_channel.get("WHATSAPP", 0), "SMS": by_channel.get("SMS", 0) + by_channel.get("NONE", 0)},
                "messages": items}