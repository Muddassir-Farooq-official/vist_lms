"""Datesheets and admit cards.

The exam office builds a datesheet (one paper per course: date, time, room,
teachers on duty) while it is a DRAFT. It cannot be published while any clash exists:
  - a student with two papers at overlapping times,
  - a room with two papers at overlapping times (across every datesheet),
  - a teacher on duty in two places at once.
Duties, the exam roll and unfair means cases: app/exams/duty.py.
Once PUBLISHED, students, teachers and parents see it, and admit cards (roll-number
slips) can be printed. A changed paper is re-checked for clashes before it is saved.

Admit card rules (what an exam office in Pakistan normally applies):
  - a paper is marked NOT ELIGIBLE if attendance in that course is below the minimum
    to pass (Settings -> Institute Policy);
  - the whole card is WITHHELD while the student has an unpaid attendance fine, or
    (policy: admit_card_requires_fees_cleared = 1) overdue fees.
The exam office can still print any student's card; it shows the same status.
"""
from __future__ import annotations

from app.core.timefmt import hm12

import uuid
from collections import defaultdict
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.academics.models import Course, CourseOffering, Enrollment, EnrollmentStatus
from app.core.config import settings
from app.core.exceptions import BusinessRuleViolationError, DuplicateResourceError, ResourceNotFoundError, ValidationAppError
from app.exams.models import ExamPaper, ExamSchedule, ScheduleStatus


def _overlap(a: ExamPaper, b: ExamPaper) -> bool:
    return a.exam_date == b.exam_date and a.start_time < b.end_time and b.start_time < a.end_time


class ExamScheduleService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ---------------------------------------------------------------- schedules
    async def create(self, *, term_label: str | None, name: str, instructions: str | None, actor_id: uuid.UUID,
                     assessment_type_id: uuid.UUID | None = None, session_id: uuid.UUID | None = None) -> ExamSchedule:
        name = " ".join(name.split())
        if not name:
            raise ValidationAppError("Give the datesheet a name, for example Midterm.")
        from app.academics.terms import AcademicSession, AcademicTermService

        if session_id is not None:                  # one datesheet for every batch term of a session
            ses = await self.session.get(AcademicSession, session_id)
            if ses is None:
                raise ResourceNotFoundError("Session not found.")
            term_label = ses.name
        elif not term_label:
            raise ValidationAppError("Choose the term or the session.")
        else:
            await AcademicTermService(self.session).require_usable(term_label)
        dup = (await self.session.execute(select(ExamSchedule).where(ExamSchedule.term_label == term_label, ExamSchedule.name == name))).scalar_one_or_none()
        if dup:
            raise DuplicateResourceError(f'A "{name}" datesheet for {term_label} already exists.')
        if assessment_type_id is not None:
            from app.academics.models import AssessmentType

            if await self.session.get(AssessmentType, assessment_type_id) is None:
                raise ResourceNotFoundError("Result type not found.")
        sched = ExamSchedule(term_label=term_label, name=name, instructions=instructions, created_by=actor_id, assessment_type_id=assessment_type_id,
                             session_id=session_id)
        self.session.add(sched)
        await self.session.flush()
        return sched

    async def get(self, schedule_id: uuid.UUID) -> ExamSchedule:
        sched = await self.session.get(ExamSchedule, schedule_id)
        if sched is None:
            raise ResourceNotFoundError("Datesheet not found.")
        return sched

    async def list(self) -> list[ExamSchedule]:
        return list((await self.session.execute(select(ExamSchedule).order_by(ExamSchedule.created_at.desc()))).scalars())

    async def papers(self, schedule_id: uuid.UUID) -> list[ExamPaper]:
        return list((await self.session.execute(select(ExamPaper).where(ExamPaper.schedule_id == schedule_id)
                                                .order_by(ExamPaper.exam_date, ExamPaper.start_time))).scalars())

    # ---------------------------------------------------------------- papers
    async def _validate(self, sched: ExamSchedule, paper: ExamPaper) -> None:
        offering = await self.session.get(CourseOffering, paper.course_offering_id)
        if offering is None:
            raise ResourceNotFoundError("Course offering not found.")
        if sched.session_id is not None:
            from app.academics.terms import AcademicTerm

            ok = (await self.session.execute(select(AcademicTerm.id).where(AcademicTerm.label == offering.term_label,
                                                                           AcademicTerm.session_id == sched.session_id))).first()
            if ok is None:
                raise BusinessRuleViolationError(f"That course is in {offering.term_label}, which is not in the {sched.term_label} session.")
        elif offering.term_label != sched.term_label:
            raise BusinessRuleViolationError(f"That course is in {offering.term_label}, not {sched.term_label}.")
        if paper.end_time <= paper.start_time:
            raise ValidationAppError("The paper must end after it starts.")
        if offering.term_start_date and paper.exam_date < offering.term_start_date:
            raise ValidationAppError("The exam date is before the term starts.")
        if offering.term_end_date and paper.exam_date > offering.term_end_date:
            raise ValidationAppError(f"The exam date is after the term ends ({offering.term_end_date:%d %b %Y}).")
        if not paper.room.strip():
            raise ValidationAppError("Give the room or hall.")
        # not on a day the calendar closes for students (Eid, a public holiday, a strike day ...)
        from app.calendar.models import CalendarEvent

        hol = (await self.session.execute(select(CalendarEvent).where(
            CalendarEvent.kind == "HOLIDAY", CalendarEvent.for_students.is_(True),
            CalendarEvent.start_date <= paper.exam_date, CalendarEvent.end_date >= paper.exam_date))).scalars().first()
        if hol is not None:
            raise BusinessRuleViolationError(f"{paper.exam_date:%a %d %b %Y} is a holiday on the calendar ({hol.title}). Choose another day.")

    async def add_paper(self, schedule_id: uuid.UUID, *, course_offering_id: uuid.UUID, exam_date: date, start_time, end_time,
                        room: str, invigilator_employee_id: uuid.UUID | None = None, actor_id: uuid.UUID | None = None) -> ExamPaper:
        from app.academics.combined import member_ids

        sched = await self.get(schedule_id)
        if sched.assessment_type_id:              # an affiliated program's mid / final is on the university's datesheet
            from app.academics.affiliation import check_part_allowed
            from app.academics.models import AssessmentType

            at = await self.session.get(AssessmentType, sched.assessment_type_id)
            await check_part_allowed(self.session, course_offering_id, at.component if at else None, doing="put it on the institute's datesheet")
        group = await member_ids(self.session, course_offering_id)
        exists = (await self.session.execute(select(ExamPaper).where(ExamPaper.schedule_id == schedule_id,
                                                                     ExamPaper.course_offering_id.in_(group)))).scalars().first()
        if exists:
            if exists.course_offering_id != course_offering_id:
                raise DuplicateResourceError("This is a combined class and it already has one paper on this datesheet for all its sections. "
                                             "Change that paper instead.")
            raise DuplicateResourceError("This course already has a paper on this datesheet. Change that paper instead.")
        paper = ExamPaper(schedule_id=schedule_id, course_offering_id=course_offering_id, exam_date=exam_date, start_time=start_time,
                          end_time=end_time, room=room.strip())
        await self._validate(sched, paper)
        self.session.add(paper)
        await self.session.flush()
        if invigilator_employee_id:
            from app.exams.duty import ExamDutyService

            await ExamDutyService(self.session).assign(paper.id, employee_ids=[invigilator_employee_id], in_charge_id=invigilator_employee_id,
                                                      actor_id=actor_id)
        if sched.status == ScheduleStatus.PUBLISHED:
            await self._refuse_new_clashes(sched, paper)
        return paper

    async def update_paper(self, paper_id: uuid.UUID, actor_id: uuid.UUID | None = None, **changes) -> ExamPaper:
        """Change the date, time or room (and, the old way, the teacher in charge). Teachers on duty are told of a change
        to a published paper."""
        from app.exams.duty import ExamDutyService

        paper = await self.session.get(ExamPaper, paper_id)
        if paper is None:
            raise ResourceNotFoundError("Paper not found.")
        sched = await self.get(paper.schedule_id)
        duty = ExamDutyService(self.session)
        if "invigilator_employee_id" in changes:
            eid = changes.pop("invigilator_employee_id")
            others = [a["employee_id"] for a in (await duty.duties([paper.id]))[paper.id] if a["role"] != "IN_CHARGE"]
            await duty.assign(paper.id, employee_ids=([eid] if eid else []) + ([o for o in others if o != eid] if eid else others),
                              in_charge_id=eid, actor_id=actor_id)
        before = (paper.exam_date, paper.start_time, paper.end_time, paper.room)
        for k, v in changes.items():
            if v is not None:
                setattr(paper, k, v.strip() if isinstance(v, str) else v)
        await self._validate(sched, paper)
        await self.session.flush()
        if sched.status == ScheduleStatus.PUBLISHED:
            await self._refuse_new_clashes(sched, paper)
            if before != (paper.exam_date, paper.start_time, paper.end_time, paper.room):
                label = (await self._labels([paper.course_offering_id]))[paper.course_offering_id]
                for a in (await duty.duties([paper.id]))[paper.id]:
                    await duty.tell(a["employee_id"], f"Exam duty changed: {label}",
                                    f"The {sched.name} paper of {label} you are on duty for is now on {paper.exam_date:%a %d %b %Y}, "
                                    f"{hm12(paper.start_time)}–{hm12(paper.end_time)}, room {paper.room}.")
        return paper

    async def delete_paper(self, paper_id: uuid.UUID) -> None:
        paper = await self.session.get(ExamPaper, paper_id)
        if paper is None:
            raise ResourceNotFoundError("Paper not found.")
        await self.session.delete(paper)

    # ---------------------------------------------------------------- clashes
    async def clashes(self, schedule_id: uuid.UUID) -> list[dict]:
        from app.exams.duty import ExamDutyService

        papers = await self.papers(schedule_id)
        if not papers:
            return []
        on_duty = {pid: {a["employee_id"]: a["name"] for a in rows} for pid, rows in (await ExamDutyService(self.session).duties([p.id for p in papers])).items()}
        label = await self._labels([p.course_offering_id for p in papers])
        out: list[dict] = []
        # students: who is enrolled in each paper's course
        students = defaultdict(set)          # a combined class's paper: the students of every section
        for p in papers:
            students[p.course_offering_id] = await self.paper_students(p.course_offering_id)
        for i, a in enumerate(papers):
            for b in papers[i + 1:]:
                if not _overlap(a, b):
                    continue
                shared = students[a.course_offering_id] & students[b.course_offering_id]
                if shared:
                    out.append({"kind": "STUDENT", "papers": [label[a.course_offering_id], label[b.course_offering_id]],
                                "date": a.exam_date, "detail": f"{len(shared)} student(s) sit both papers at the same time"})
                both = set(on_duty[a.id]) & set(on_duty[b.id])
                if both:
                    names = ", ".join(sorted(on_duty[a.id][e] for e in both))
                    out.append({"kind": "INVIGILATOR", "papers": [label[a.course_offering_id], label[b.course_offering_id]],
                                "date": a.exam_date, "detail": f"{names} on duty in two rooms at once"})
        # rooms: against every paper on those dates, in every datesheet
        dates = {p.exam_date for p in papers}
        others = list((await self.session.execute(select(ExamPaper).where(ExamPaper.exam_date.in_(dates)))).scalars())
        olabel = await self._labels([p.course_offering_id for p in others])
        # students: also against papers of OTHER datesheets on those dates (e.g. a supplementary or another exam's paper)
        mine = {p.id for p in papers}
        seen_pairs = set()
        for a in papers:
            for b in others:
                if b.id in mine or b.schedule_id == schedule_id or not _overlap(a, b):
                    continue
                if b.course_offering_id not in students:
                    students[b.course_offering_id] = await self.paper_students(b.course_offering_id)
                shared = students[a.course_offering_id] & students[b.course_offering_id]
                key = tuple(sorted((str(a.id), str(b.id))))
                if shared and key not in seen_pairs:
                    seen_pairs.add(key)
                    other = await self.session.get(ExamSchedule, b.schedule_id)
                    out.append({"kind": "STUDENT", "papers": [label[a.course_offering_id], olabel[b.course_offering_id]],
                                "date": a.exam_date, "detail": f"{len(shared)} student(s) also sit this paper of "
                                                               f"{other.name if other else 'another datesheet'} at the same time"})
        seen = set()
        for a in papers:
            for b in others:
                if a.id == b.id or a.room.lower() != b.room.lower() or not _overlap(a, b):
                    continue
                key = tuple(sorted((str(a.id), str(b.id))))
                if key in seen:
                    continue
                seen.add(key)
                out.append({"kind": "ROOM", "papers": [label[a.course_offering_id], olabel[b.course_offering_id]],
                            "date": a.exam_date, "detail": f"room {a.room} is booked twice"})
        return out

    async def _refuse_new_clashes(self, sched: ExamSchedule, paper: ExamPaper) -> None:
        label = (await self._labels([paper.course_offering_id]))[paper.course_offering_id]
        mine = [c for c in await self.clashes(sched.id) if label in c["papers"]]
        if mine:
            raise BusinessRuleViolationError("This change would clash: " + "; ".join(f"{' / '.join(c['papers'])}: {c['detail']}" for c in mine),
                                             details={"clashes": [{**c, "date": str(c["date"])} for c in mine]})

    async def _labels(self, offering_ids) -> dict:
        rows = (await self.session.execute(select(CourseOffering.id, Course.code, CourseOffering.section_label)
                                           .join(Course, Course.id == CourseOffering.course_id).where(CourseOffering.id.in_(set(offering_ids))))).all()
        return {oid: f"{code}-{sec}" if sec and sec != "A" else code for oid, code, sec in rows}

    # ---------------------------------------------------------------- publish
    async def publish(self, schedule_id: uuid.UUID, *, actor_id: uuid.UUID) -> ExamSchedule:
        sched = await self.get(schedule_id)
        if not await self.papers(schedule_id):
            raise BusinessRuleViolationError("Add the papers before publishing the datesheet.")
        found = await self.clashes(schedule_id)
        if found:
            raise BusinessRuleViolationError(f"Fix {len(found)} clash(es) before publishing.", details={"clashes": [{**c, "date": str(c["date"])} for c in found]})
        sched.status = ScheduleStatus.PUBLISHED
        sched.published_at = datetime.now(timezone.utc)
        from app.audit.service import AuditService

        await AuditService(self.session).log(actor_user_id=actor_id, action="exam_schedule.published", entity_type="exam_schedule",
                                             entity_id=sched.id, after={"term": sched.term_label, "name": sched.name})
        await self._notify_students(sched)
        from app.exams.duty import ExamDutyService

        await ExamDutyService(self.session).tell_on_publish(sched)
        return sched

    async def _notify_students(self, sched: ExamSchedule) -> None:
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification
        from app.students.models import Student

        offering_ids = [m for p in await self.papers(sched.id) for m in await self._group(p.course_offering_id)]
        user_ids = set((await self.session.execute(select(Student.user_id).join(Enrollment, Enrollment.student_id == Student.id).where(
            Enrollment.course_offering_id.in_(offering_ids), Enrollment.status == EnrollmentStatus.ENROLLED, Student.user_id.is_not(None)))).scalars())
        from app.sms.service import SmsService

        sms = SmsService(self.session)
        student_ids = set((await self.session.execute(select(Enrollment.student_id).where(
            Enrollment.course_offering_id.in_(offering_ids), Enrollment.status == EnrollmentStatus.ENROLLED))).scalars())
        for sid in student_ids:
            await sms.queue_for_student(sid, event="DATESHEET",
                                        body=f"{settings.app_name}: {sched.name} datesheet ({sched.term_label}) published. Dates, rooms and admit card: My Exams in the portal.")
        for uid in user_ids:
            await create_notification(self.session, user_id=uid, category=NotificationCategory.RESULT,
                                      title=f"{sched.name} datesheet published",
                                      message=f"The {sched.name} datesheet for {sched.term_label} is out. See My Exams for dates, rooms and your admit card.",
                                      link="/dashboard/student/exams")

    # ---------------------------------------------------------------- what people see
    async def _paper_rows(self, papers: list[ExamPaper], *, with_duty: bool = False, sched: ExamSchedule | None = None) -> list[dict]:
        from app.employees.models import Employee
        from app.exams.duty import ExamDutyService

        if not papers:
            return []
        duty = ExamDutyService(self.session)
        on_duty = await duty.duties([p.id for p in papers])
        rows = {o.id: (o, c) for o, c in (await self.session.execute(select(CourseOffering, Course).join(Course, Course.id == CourseOffering.course_id)
                                                                      .where(CourseOffering.id.in_([p.course_offering_id for p in papers])))).all()}
        inv_ids = [p.invigilator_employee_id for p in papers if p.invigilator_employee_id]
        inv = {e.id: f"{e.first_name} {e.last_name}" for e in (await self.session.execute(select(Employee).where(Employee.id.in_(inv_ids)))).scalars()} if inv_ids else {}
        out = []
        for p in papers:
            o, c = rows[p.course_offering_id]
            out.append({"id": p.id, "course_offering_id": o.id, "course_code": c.code, "course_title": c.title, "section": o.section_label,
                        "exam_date": p.exam_date, "start_time": p.start_time.strftime("%H:%M"), "end_time": p.end_time.strftime("%H:%M"),
                        "room": p.room, "invigilator_employee_id": p.invigilator_employee_id, "invigilator": inv.get(p.invigilator_employee_id),
                        "on_duty": [{"name": a["name"], "role": a["role"]} for a in on_duty[p.id]]})
            if with_duty:
                n = await duty.students_sitting(o.id)
                out[-1].update({"on_duty": on_duty[p.id], "students": n, "needed": duty.needed(n),
                                "started": bool(sched) and duty.locked(p, sched)})
        return out

    async def detail(self, schedule_id: uuid.UUID) -> dict:
        sched = await self.get(schedule_id)
        from app.exams.duty import ExamDutyService

        terms = [sched.term_label]
        if sched.session_id is not None:
            from app.academics.sessions import SessionService

            terms = await SessionService(self.session).labels_of([sched.session_id])
        return {**self.summary(sched), "terms": terms,
                "papers": await self._paper_rows(await self.papers(schedule_id), with_duty=True, sched=sched),
                "clashes": await self.clashes(schedule_id), "cases": await ExamDutyService(self.session).cases(schedule_id=schedule_id)}

    @staticmethod
    def summary(s: ExamSchedule) -> dict:
        return {"id": s.id, "term_label": s.term_label, "name": s.name, "status": s.status.value, "instructions": s.instructions,
                "published_at": s.published_at, "assessment_type_id": s.assessment_type_id, "session_id": s.session_id}

    async def _group(self, offering_id: uuid.UUID) -> list[uuid.UUID]:
        from app.academics.combined import member_ids

        return await member_ids(self.session, offering_id)

    async def paper_students(self, offering_id: uuid.UUID) -> set[uuid.UUID]:
        """Who sits the paper of this course section: its students, and for a combined class every section's."""
        return set((await self.session.execute(select(Enrollment.student_id).where(
            Enrollment.course_offering_id.in_(await self._group(offering_id)), Enrollment.status == EnrollmentStatus.ENROLLED))).scalars())

    async def _my_offerings(self, student_id: uuid.UUID) -> dict[uuid.UUID, uuid.UUID]:
        """{offering id: the student's own section} for the student's sections and their combined-class partners."""
        out = {}
        for oid in (await self.session.execute(select(Enrollment.course_offering_id).where(
                Enrollment.student_id == student_id, Enrollment.status == EnrollmentStatus.ENROLLED))).scalars():
            for m in await self._group(oid):
                out[m] = oid
        return out

    async def for_student(self, student_id: uuid.UUID) -> list[dict]:
        """Every PUBLISHED datesheet with at least one paper for a course this student is enrolled in."""
        mine = set(await self._my_offerings(student_id))
        out = []
        for s in await self.list():
            if s.status != ScheduleStatus.PUBLISHED:
                continue
            papers = [p for p in await self.papers(s.id) if p.course_offering_id in mine]
            if papers:
                out.append({**self.summary(s), "papers": await self._paper_rows(papers)})
        return out

    async def for_teacher(self, employee_id: uuid.UUID) -> list[dict]:
        """Published papers of courses this person teaches, or is on duty for."""
        from app.exams.models import ExamDuty

        mine = set((await self.session.execute(select(ExamDuty.paper_id).where(ExamDuty.employee_id == employee_id))).scalars())
        out = []
        for s in await self.list():
            if s.status != ScheduleStatus.PUBLISHED:
                continue
            papers = []
            for p in await self.papers(s.id):
                o = await self.session.get(CourseOffering, p.course_offering_id)
                if p.id in mine or o.assigned_teacher_id == employee_id:
                    papers.append(p)
            if papers:
                out.append({**self.summary(s), "papers": await self._paper_rows(papers)})
        return out

    # ---------------------------------------------------------------- admit card
    async def course_eligibility(self, student_id: uuid.UUID, offering_id: uuid.UUID) -> tuple[bool, str | None, float]:
        """(may sit, reason when not, attendance %) for one course: attendance at or above the minimum, or a cleared shortfall."""
        from app.attendance.service import AttendanceService

        pct = await AttendanceService(self.session).compute_percentage(student_id, offering_id)
        ok = pct["total_sessions_taken"] == 0 or pct["percentage"] >= settings.attendance_eligibility_threshold_percent
        reason = None
        if not ok:
            from app.attendance.shortfall import cleared, not_cleared_reason

            ok = await cleared(self.session, student_id, offering_id, pct["percentage"])
            reason = None if ok else await not_cleared_reason(self.session, student_id, offering_id, pct["percentage"])
        return ok, reason, pct["percentage"]

    async def withheld(self, student_id: uuid.UUID) -> list[str]:
        """Why the whole admit card is held: an unpaid attendance fine, (by policy) overdue fees unless the student is exempted
        or promised to pay by a date that has not passed, or a missing university Reg No after the batch's deadline
        (affiliated programs; the administration can exempt one student)."""
        from app.attendance.holds import unpaid_attendance_fines
        from app.fees.assignment_service import FeeStatusCalculator, late_pause, late_rate
        from app.fees.models import AssignmentStatus, FeeAssignment, FeeStructure, PayerType

        withheld = []
        n_fines, fine_total = await unpaid_attendance_fines(self.session, student_id)
        if n_fines:
            withheld.append(f"unpaid attendance fine of Rs. {fine_total:,.0f}")
        lifted = None
        if settings.admit_card_requires_fees_cleared:
            from app.fees.defaulters import fee_hold_lifted

            lifted = await fee_hold_lifted(self.session, student_id)       # exempted, or promised to pay by a date
        if settings.admit_card_requires_fees_cleared and lifted is None:
            overdue = 0.0
            assignments = (await self.session.execute(select(FeeAssignment).where(
                FeeAssignment.payer_type == PayerType.STUDENT, FeeAssignment.payer_id == student_id, FeeAssignment.status == AssignmentStatus.ACTIVE))).scalars().all()
            from app.fees.repository import FeeAssignmentRepository

            repo = FeeAssignmentRepository(self.session)
            for a in assignments:
                structure = await self.session.get(FeeStructure, a.fee_structure_id)
                for row in FeeStatusCalculator.installments(await repo.get_ledger(a.id), late_rate(structure),
                                                            pause=late_pause(a)):
                    if row["status"] == "OVERDUE":
                        overdue += row["remaining"]
            if overdue > 0.005:
                withheld.append(f"overdue fees of Rs. {overdue:,.0f}")
        from app.students.regdeadline import regno_hold

        reg = await regno_hold(self.session, student_id)
        if reg:
            withheld.append(reg)
        return withheld

    async def admit_card(self, schedule_id: uuid.UUID, student_id: uuid.UUID) -> dict:
        from app.programs.models import Program
        from app.students.models import Student

        sched = await self.get(schedule_id)
        if sched.status != ScheduleStatus.PUBLISHED:
            raise BusinessRuleViolationError("Admit cards are available once the datesheet is published.")
        student = await self.session.get(Student, student_id)
        if student is None:
            raise ResourceNotFoundError("Student not found.")
        from app.students.standing import ensure_not_locked

        await ensure_not_locked(self.session, student, "the admit card")
        own = await self._my_offerings(student_id)
        papers = [p for p in await self.papers(schedule_id) if p.course_offering_id in own]
        if not papers:
            raise ResourceNotFoundError("This student has no paper on this datesheet.")
        rows = await self._paper_rows(papers)
        for r in rows:
            ok, reason, pct = await self.course_eligibility(student_id, own[r["course_offering_id"]])
            r["attendance_percent"] = pct
            r["eligible"] = ok
            r["reason"] = reason
        withheld = await self.withheld(student_id)
        from app.exams.seating import SeatingService

        seats = await SeatingService(self.session).seat_of(student_id, [r["id"] for r in rows])
        for r in rows:                                       # the room and seat when the seating is made
            if r["id"] in seats:
                r["room"], r["seat"] = f"{seats[r['id']][0]} {seats[r['id']][1]}", seats[r["id"]][1]
        prog = await self.session.get(Program, student.program_id) if student.program_id else None
        return {"schedule": self.summary(sched), "student": {"id": student.id, "name": f"{student.first_name} {student.last_name}",
                "roll_number": student.roll_number, "reg_number": student.reg_number, "program": prog.code if prog else None,
                "semester": student.current_semester},
                "papers": rows, "withheld": withheld, "issued_at": datetime.now(timezone.utc)}