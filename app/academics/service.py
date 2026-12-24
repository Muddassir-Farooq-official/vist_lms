from __future__ import annotations

from app.notifications.changes import silently
from app.core.clock import institute_today

import itertools
import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select

from app.core.config import settings
from sqlalchemy.ext.asyncio import AsyncSession

from app.academics.models import (
    ClassSession,
    ClassSessionResource,
    ClassSessionStatus,
    Course,
    CourseOffering,
    CourseProgram,
    DAY_OF_WEEK_BY_PYTHON_WEEKDAY,
    DayOfWeek,
    Enrollment,
    EnrollmentOutcome,
    EnrollmentStatus,
    LectureResourceType,
    PERIOD_KINDS,
    Period,
    TimetableSlot,
)
from app.academics.repository import (
    ClassSessionRepository,
    ClassSessionResourceRepository,
    CourseOfferingRepository,
    CourseProgramRepository,
    CourseRepository,
    EnrollmentRepository,
    PeriodRepository,
    TimetableSlotRepository,
)
from app.audit.service import AuditService
from app.auth.models import Role, UserRole
from app.auth.permissions import Roles
from app.core.exceptions import BusinessRuleViolationError, DuplicateResourceError, ResourceNotFoundError, ValidationAppError
from app.core.storage import ALLOWED_PDF_CONTENT_TYPES, MAX_CERTIFICATE_PDF_BYTES, delete_file, save_uploaded_file
from app.employees.models import Employee
from app.programs.models import Program
from app.students.models import Student, StudentStatus


class CourseService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = CourseRepository(session)
        self.program_link_repo = CourseProgramRepository(session)
        self.audit = AuditService(session)

    async def get(self, course_id: uuid.UUID) -> Course:
        course = await self.repo.get_by_id(course_id)
        if course is None:
            raise ResourceNotFoundError("Course not found.")
        return course

    @staticmethod
    def _check_lab(credit_hours: int, lab_credit_hours: int) -> None:
        if lab_credit_hours < 0 or lab_credit_hours > credit_hours:
            raise ValidationAppError("Lab credit hours must be between 0 and the course's total credit hours "
                                     f"({credit_hours}). For a 3+1 course enter 3 theory and 1 lab (4 in total).")

    async def create(self, *, code: str, title: str, credit_hours: int, description: str | None, actor_id: uuid.UUID,
                     lab_credit_hours: int = 0) -> Course:
        if await self.repo.get_by_code(code):
            raise DuplicateResourceError(f"A course with code '{code}' already exists.")
        self._check_lab(credit_hours, lab_credit_hours)
        course = Course(code=code.strip().upper(), title=title.strip(), credit_hours=credit_hours, lab_credit_hours=lab_credit_hours,
                        description=description)
        await self.repo.create(course)
        await self.audit.log(actor_user_id=actor_id, action="course.created", entity_type="course", entity_id=course.id, after={"code": course.code})
        return course

    async def update(
        self, course_id: uuid.UUID, *, title: str | None = None, credit_hours: int | None = None,
        description: str | None = ..., is_active: bool | None = None, actor_id: uuid.UUID, lab_credit_hours: int | None = None,
    ) -> Course:
        """Deliberately does NOT allow changing `code` — same reasoning
        as roll_number/employee_code elsewhere in this codebase: a code
        is how the course is referenced everywhere (offerings, curricula,
        transcripts), so changing it after creation is a rename
        operation with far wider blast radius than a normal edit.
        `description` uses the `...` sentinel (not None) so an explicit
        null can clear it, distinct from 'field not provided'."""
        course = await self.get(course_id)
        before = {"title": course.title, "credit_hours": course.credit_hours, "lab_credit_hours": course.lab_credit_hours,
                  "is_active": course.is_active}

        if title is not None:
            course.title = title.strip()
        if credit_hours is not None or lab_credit_hours is not None:
            total = credit_hours if credit_hours is not None else course.credit_hours
            lab = lab_credit_hours if lab_credit_hours is not None else (course.lab_credit_hours or 0)
            self._check_lab(total, lab)
            course.credit_hours, course.lab_credit_hours = total, lab
        if description is not ...:
            course.description = description
        if is_active is not None:
            course.is_active = is_active

        await self.audit.log(
            actor_user_id=actor_id, action="course.updated", entity_type="course", entity_id=course.id,
            before=before, after={"title": course.title, "credit_hours": course.credit_hours, "lab_credit_hours": course.lab_credit_hours,
                                  "is_active": course.is_active},
        )
        return course

    async def link_to_program(self, course_id: uuid.UUID, *, program_id: uuid.UUID, semester_number: int, actor_id: uuid.UUID) -> CourseProgram:
        course = await self.get(course_id)
        program = await self.session.get(Program, program_id)
        if program is None:
            raise ResourceNotFoundError("Program not found.")
        if await self.program_link_repo.get(course_id, program_id):
            raise DuplicateResourceError(f"'{course.code}' is already linked to this program.")
        if semester_number > program.total_semesters:
            raise BusinessRuleViolationError(
                f"Semester {semester_number} exceeds this program's {program.total_semesters} total semesters."
            )
        link = CourseProgram(course_id=course_id, program_id=program_id, semester_number=semester_number)
        await self.program_link_repo.create(link)
        await self.audit.log(
            actor_user_id=actor_id, action="course.linked_to_program", entity_type="course", entity_id=course_id,
            after={"program_id": str(program_id), "semester_number": semester_number},
        )
        return link

    async def unlink_from_program(self, course_id: uuid.UUID, program_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
        link = await self.program_link_repo.get(course_id, program_id)
        if link is None:
            raise ResourceNotFoundError("This course is not linked to that program.")
        before = {"program_id": str(program_id), "semester_number": link.semester_number}
        await self.program_link_repo.delete(link)
        await self.audit.log(actor_user_id=actor_id, action="course.unlinked_from_program", entity_type="course", entity_id=course_id, before=before)

    async def move_in_program(self, course_id: uuid.UUID, program_id: uuid.UUID, *, semester_number: int, actor_id: uuid.UUID) -> CourseProgram:
        """Move a course to another semester of a program's curriculum. Classes already run (offerings, enrolments,
        results) are not touched -- this only changes the plan for the future."""
        link = await self.program_link_repo.get(course_id, program_id)
        if link is None:
            raise ResourceNotFoundError("This course is not linked to that program.")
        program = await self.session.get(Program, program_id)
        if semester_number < 1 or semester_number > program.total_semesters:
            raise BusinessRuleViolationError(f"This program has semesters 1 to {program.total_semesters}.")
        if link.semester_number == semester_number:
            raise BusinessRuleViolationError("It is already in that semester.")
        before = link.semester_number
        link.semester_number = semester_number
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="course.moved_in_program", entity_type="course", entity_id=course_id,
                             before={"program_id": str(program_id), "semester_number": before}, after={"semester_number": semester_number})
        return link

    async def offering_count(self, course_id: uuid.UUID) -> int:
        return (await self.session.execute(select(func.count()).select_from(CourseOffering).where(CourseOffering.course_id == course_id))).scalar_one()

    async def change_code(self, course_id: uuid.UUID, *, code: str, actor_id: uuid.UUID) -> Course:
        """Fix a mistyped course code -- only while the course has never been offered (after that, transcripts,
        results and challans carry the code, so it stays)."""
        course = await self.get(course_id)
        code = (code or "").strip().upper()
        if not code or code == course.code:
            return course
        if await self.offering_count(course_id):
            raise BusinessRuleViolationError("This course has already been offered, so its code is part of results and transcripts and cannot change.")
        if await self.repo.get_by_code(code):
            raise DuplicateResourceError(f"A course with code '{code}' already exists.")
        before = course.code
        course.code = code
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="course.code_changed", entity_type="course", entity_id=course.id,
                             before={"code": before}, after={"code": code})
        return course

    async def delete_course(self, course_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
        """Delete a course created by mistake: only if it has never been offered in any term. It is also taken out of
        every program's curriculum. A course that has been taught is kept; make it inactive instead."""
        from sqlalchemy import delete

        course = await self.get(course_id)
        if await self.offering_count(course_id):
            raise BusinessRuleViolationError("This course has been offered, so it is part of students' records. Make it inactive instead of deleting it.")
        programs = (await self.session.execute(select(CourseProgram.program_id).where(CourseProgram.course_id == course_id))).scalars().all()
        await self.session.execute(delete(CourseProgram).where(CourseProgram.course_id == course_id))
        await self.session.delete(course)
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="course.deleted", entity_type="course", entity_id=course_id,
                             before={"code": course.code, "title": course.title, "credit_hours": course.credit_hours,
                                     "programs": [str(p) for p in programs]})


class CourseOfferingService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = CourseOfferingRepository(session)
        self.course_repo = CourseRepository(session)
        self.audit = AuditService(session)

    async def get(self, offering_id: uuid.UUID) -> CourseOffering:
        offering = await self.repo.get_by_id(offering_id)
        if offering is None:
            raise ResourceNotFoundError("Course offering not found.")
        return offering

    async def _get_teacher_or_raise(self, assigned_teacher_id: uuid.UUID) -> Employee:
        """Confirms the employee exists AND actually holds the TEACHER
        RBAC role — nothing previously stopped assigning a librarian,
        accountant, or admin as an offering's 'teacher'. Checked against
        the employee's real, current role assignment (UserRole), not
        their job role's *default* role — a job role's default is only
        what a new hire gets automatically; the live assignment is the
        one that actually governs what they can do."""
        teacher = await self.session.get(Employee, assigned_teacher_id)
        if teacher is None:
            raise ResourceNotFoundError("Assigned teacher (employee) not found.")
        if teacher.user_id is None:
            raise BusinessRuleViolationError("This employee has no login account and cannot be assigned as a teacher.")

        stmt = (
            select(UserRole)
            .join(Role, UserRole.role_id == Role.id)
            .where(UserRole.user_id == teacher.user_id, Role.code == Roles.TEACHER)
        )
        has_teacher_role = (await self.session.execute(stmt)).scalar_one_or_none() is not None
        if not has_teacher_role:
            raise BusinessRuleViolationError(
                f"{teacher.first_name} {teacher.last_name} does not hold the Teacher role and cannot be assigned to a course offering."
            )
        return teacher

    async def create(
        self, *, course_id: uuid.UUID, term_label: str, assigned_teacher_id: uuid.UUID | None,
        term_start_date: date | None = None, term_end_date: date | None = None,
        section_label: str = "A", capacity: int | None = None, actor_id: uuid.UUID, load_override_reason: str | None = None,
    ) -> CourseOffering:
        course = await self.course_repo.get_by_id(course_id)
        if course is None:
            raise ResourceNotFoundError("Course not found.")
        term_label = await self.repo.canonical_term_label(term_label)
        section_label = " ".join((section_label or "A").split()) or "A"
        if capacity is not None and capacity <= 0:
            raise BusinessRuleViolationError("Capacity must be a positive number (or left empty for unlimited).")
        if await self.repo.get_by_course_and_term(course_id, term_label, section_label):
            raise DuplicateResourceError(
                f"'{course.code}' already has section '{section_label}' for {term_label}."
            )
        if assigned_teacher_id is not None:
            await self._get_teacher_or_raise(assigned_teacher_id)
        if term_start_date is not None and term_end_date is not None and term_start_date > term_end_date:
            raise BusinessRuleViolationError("term_start_date must be before term_end_date.")

        offering = CourseOffering(
            course_id=course_id, term_label=term_label, section_label=section_label, capacity=capacity,
            assigned_teacher_id=assigned_teacher_id,
            term_start_date=term_start_date, term_end_date=term_end_date,
        )
        if assigned_teacher_id is not None:               # the teacher's teaching load (app/timetabling/workload.py), before saving
            from app.timetabling.workload import WorkloadService

            offering.id = offering.id or uuid.uuid4()       # so an allowed override is logged against this section
            offering.assigned_teacher_id = None
            await WorkloadService(self.session).check_assign(offering, assigned_teacher_id, override_reason=load_override_reason, actor_id=actor_id)
            offering.assigned_teacher_id = assigned_teacher_id
        await self.repo.create(offering)
        await self.audit.log(
            actor_user_id=actor_id, action="course_offering.created", entity_type="course_offering", entity_id=offering.id,
            after={"course_id": str(course_id), "term_label": term_label, "section_label": section_label},
        )
        return offering

    async def set_content_lock(
        self, offering_id: uuid.UUID, *, locked: bool, scope: str, actor_id: uuid.UUID
    ) -> tuple[CourseOffering, int]:
        """Admin: protect (or release) course content from the assigned teacher.
        Returns the offering and how many classes were individually changed."""
        offering = await self.get(offering_id)
        now = datetime.now(timezone.utc)
        changed = 0
        if scope == "COURSE":
            offering.content_locked_at = now if locked else None
        else:
            today = institute_today()
            for class_session in await ClassSessionRepository(self.session).list_for_offering(offering_id):
                if scope == "PAST_CLASSES" and class_session.session_date >= today:
                    continue
                already = class_session.content_locked_at is not None
                if locked and not already:
                    class_session.content_locked_at = now
                    changed += 1
                elif not locked and already:
                    class_session.content_locked_at = None
                    changed += 1
        await self.audit.log(
            actor_user_id=actor_id, action="course_offering.content_locked" if locked else "course_offering.content_unlocked",
            entity_type="course_offering", entity_id=offering_id, metadata={"scope": scope, "classes_changed": changed},
        )
        return offering, changed

    async def generate_for_program_semester(
        self, *, term_label: str, program_id: uuid.UUID, semester_number: int, section_label: str = "A",
        term_start_date: date | None, term_end_date: date | None, capacity: int | None = None,
        open_for_enrollment: bool = False, actor_id: uuid.UUID,
    ) -> dict:
        """Opens a whole semester in one action: creates one offering for EVERY
        active course in this program's curriculum at this semester (skipping
        any that already exist). Instead of creating 6-8 offerings by hand per
        program per semester."""
        program = await self.session.get(Program, program_id)
        if program is None:
            raise ResourceNotFoundError("Program not found.")
        if semester_number < 1 or semester_number > program.total_semesters:
            raise BusinessRuleViolationError(
                f"Semester {semester_number} is outside this program's 1-{program.total_semesters} range."
            )
        if term_start_date is not None and term_end_date is not None and term_start_date > term_end_date:
            raise BusinessRuleViolationError("term_start_date must be before term_end_date.")
        links = [
            link for link in await CourseProgramRepository(self.session).list_for_program(program_id)
            if link.semester_number == semester_number
        ]
        if not links:
            raise BusinessRuleViolationError(
                f"No courses are linked to {program.code} semester {semester_number}. Link the curriculum first."
            )
        term_label = await self.repo.canonical_term_label(term_label)
        section_label = " ".join((section_label or "A").split()) or "A"
        created, skipped = [], []
        for link in sorted(links, key=lambda l: str(l.course_id)):
            course = await self.course_repo.get_by_id(link.course_id)
            if course is None or not course.is_active:
                skipped.append({"course_code": course.code if course else "?", "reason": "course is inactive"})
                continue
            if await self.repo.get_by_course_and_term(course.id, term_label, section_label):
                skipped.append({"course_code": course.code, "reason": "already exists"})
                continue
            offering = CourseOffering(
                course_id=course.id, term_label=term_label, section_label=section_label, capacity=capacity,
                term_start_date=term_start_date, term_end_date=term_end_date,
                is_open_for_enrollment=open_for_enrollment,
            )
            await self.repo.create(offering)
            created.append({"offering_id": str(offering.id), "course_code": course.code})
        await self.audit.log(
            actor_user_id=actor_id, action="course_offering.generated_for_semester", entity_type="course_offering",
            entity_id=None,
            metadata={"program": program.code, "semester": semester_number, "term": term_label,
                      "section": section_label, "created": len(created), "skipped": len(skipped)},
        )
        return {"term_label": term_label, "section_label": section_label, "created": created, "skipped": skipped}

    async def deletion_blockers(self, offering_id: uuid.UUID) -> list[str]:
        """What stops this offering from being deleted: anything that is part of a student's academic or fee record."""
        from sqlalchemy import func as _f

        from app.academics.models import Enrollment as _E, EnrollmentResult, StudentMark
        from app.assignments.models import Assignment, AssignmentSubmission
        from app.attendance.models import AttendanceRecord
        from app.exams.models import ExamPaper
        from app.fees.models import AssignmentStatus, FeeAssignment
        from app.supplementary.models import SupplementaryAttempt

        enr = select(_E.id).where(_E.course_offering_id == offering_id)

        async def n(stmt) -> int:
            return int((await self.session.execute(stmt)).scalar_one() or 0)

        out = []
        if (k := await n(select(_f.count()).select_from(AttendanceRecord).join(ClassSession, ClassSession.id == AttendanceRecord.class_session_id)
                             .where(ClassSession.course_offering_id == offering_id))):
            out.append(f"attendance was taken ({k} marks)")
        if (k := await n(select(_f.count()).select_from(StudentMark).where(StudentMark.enrollment_id.in_(enr)))):
            out.append(f"{k} assessment marks were entered")
        if (k := await n(select(_f.count()).select_from(EnrollmentResult).where(EnrollmentResult.enrollment_id.in_(enr)))):
            out.append(f"{k} results exist")
        if (k := await n(select(_f.count()).select_from(SupplementaryAttempt).where(SupplementaryAttempt.enrollment_id.in_(enr)))):
            out.append(f"{k} supplementary attempts exist")
        if (k := await n(select(_f.count()).select_from(AssignmentSubmission).join(Assignment, Assignment.id == AssignmentSubmission.assignment_id)
                             .where(Assignment.course_offering_id == offering_id))):
            out.append(f"students handed in {k} assignments")
        if (k := await n(select(_f.count()).select_from(ExamPaper).where(ExamPaper.course_offering_id == offering_id))):
            out.append("an exam paper is on the datesheet (remove it from the datesheet first)")
        if (k := await n(select(_f.count()).select_from(FeeAssignment).where(FeeAssignment.enrollment_id.in_(enr),
                                                                           FeeAssignment.status == AssignmentStatus.ACTIVE))):
            out.append(f"{k} course fee{'s are' if k != 1 else ' is'} charged for it (cancel them under Fees first)")
        return out

    async def delete_offering(self, offering_id: uuid.UUID, *, actor_id: uuid.UUID, unenroll: bool = False) -> dict:
        """Remove an offering created by mistake (or cancelled before it really started). Never when anything of a
        student's record hangs on it: attendance, marks, results, assignment submissions, a datesheet paper, a course fee.
        With students enrolled, `unenroll` must be given: they are taken out of it first (each is told), then it is deleted.
        Everything is kept in the activity log (who was enrolled)."""
        from app.academics.models import Enrollment as _E
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification
        from app.students.models import Student

        offering = await self.repo.get_by_id(offering_id)
        if offering is None:
            raise ResourceNotFoundError("Course offering not found.")
        blockers = await self.deletion_blockers(offering_id)
        if blockers:
            raise BusinessRuleViolationError("This offering cannot be deleted because " + "; ".join(blockers)
                                             + ". That is part of students' records. Close it to enrolment instead.")
        enrolled = (await self.session.execute(select(_E, Student).join(Student, Student.id == _E.student_id)
                                               .where(_E.course_offering_id == offering_id))).all()
        if enrolled and not unenroll:
            raise BusinessRuleViolationError(f"{len(enrolled)} student{'s are' if len(enrolled) != 1 else ' is'} enrolled. "
                                             "Choose \"unenroll them and delete\" to take them out first.")
        course = await self.course_repo.get_by_id(offering.course_id)
        if enrolled:
            # Enrolments are history: the database refuses to delete them (trigger vist_keep_history, migration
            # a6c2d3e4f567). Here nothing was recorded for any of them (checked just above), the list is kept in the
            # activity log below, and the switch is on for THIS transaction only (SET LOCAL ends with it).
            from sqlalchemy import text as _text

            await self.session.execute(_text("SET LOCAL vist.allow_delete = 'on'"))
        for e, st in enrolled:
            if st.user_id:
                await create_notification(self.session, user_id=st.user_id, category=NotificationCategory.GENERAL,
                                          title="Removed from a course",
                                          message=f"{course.code if course else 'A course'} ({offering.term_label}, section {offering.section_label}) was "
                                                  "cancelled by the administration, so you are no longer enrolled in it.")
            await self.session.delete(e)
        await self.session.flush()
        await self.session.delete(offering)
        await self.session.flush()
        if enrolled:
            from sqlalchemy import text as _text

            await self.session.execute(_text("SET LOCAL vist.allow_delete = 'off'"))   # protected again for the rest of the request
        await self.audit.log(actor_user_id=actor_id, action="course_offering.deleted", entity_type="course_offering", entity_id=offering_id,
                             before={"term_label": offering.term_label, "section": offering.section_label, "course_id": str(offering.course_id),
                                     "course_code": course.code if course else None,
                                     "unenrolled": [{"student_id": str(st.id), "roll_number": st.roll_number} for _e, st in enrolled]})
        return {"unenrolled": len(enrolled)}

    async def update(
        self, offering_id: uuid.UUID, *, assigned_teacher_id: uuid.UUID | None = ..., is_open_for_enrollment: bool | None = None,
        term_start_date: date | None = ..., term_end_date: date | None = ..., actor_id: uuid.UUID,
        capacity: int | None = ..., section_label: str | None = None, load_override_reason: str | None = None,
    ) -> CourseOffering:
        offering = await self.get(offering_id)
        before = {"assigned_teacher_id": str(offering.assigned_teacher_id) if offering.assigned_teacher_id else None, "is_open_for_enrollment": offering.is_open_for_enrollment,
                  "capacity": offering.capacity, "section_label": offering.section_label}
        old_dates, old_section = (offering.term_start_date, offering.term_end_date), offering.section_label
        tt = TimetableService(self.session)
        has_slots = bool(await tt.slot_repo.list_for_offering(offering.id))
        clashes_before = await tt.offering_clashes(offering) if has_slots and (
            term_start_date is not ... or term_end_date is not ... or section_label is not None) else {}

        if assigned_teacher_id is not ...:  # sentinel: only touch it if the caller actually passed something (including None to unassign)
            if assigned_teacher_id is not None:
                await self._get_teacher_or_raise(assigned_teacher_id)
                # Re-assigning a teacher to an offering that ALREADY has timetable
                # slots must not silently double-book that teacher.
                await TimetableService(self.session).assert_teacher_free_for_offering(offering, assigned_teacher_id)
                from app.timetabling.workload import WorkloadService       # the teacher's teaching load

                await WorkloadService(self.session).check_assign(offering, assigned_teacher_id, override_reason=load_override_reason,
                                                                 actor_id=actor_id)
            offering.assigned_teacher_id = assigned_teacher_id
            if offering.combined_group_id is not None:            # one teacher for every section of a combined class
                from app.academics.combined import members

                for other in await members(self.session, offering):
                    other.assigned_teacher_id = assigned_teacher_id
        if capacity is not ...:
            if capacity is not None:
                if capacity <= 0:
                    raise BusinessRuleViolationError("Capacity must be a positive number (or empty for unlimited).")
                current = await self.repo.enrolled_count(offering.id)
                if capacity < current:
                    raise BusinessRuleViolationError(
                        f"{current} students are already enrolled; capacity cannot be set below that."
                    )
            offering.capacity = capacity
        if section_label is not None:
            new_label = " ".join(section_label.split())
            if not new_label:
                raise BusinessRuleViolationError("Section label cannot be empty.")
            if new_label.lower() != offering.section_label.lower():
                clash = await self.repo.get_by_course_and_term(offering.course_id, offering.term_label, new_label)
                if clash is not None and clash.id != offering.id:
                    raise DuplicateResourceError(f"Section '{new_label}' already exists for this course and term.")
            offering.section_label = new_label
        if is_open_for_enrollment is not None:
            offering.is_open_for_enrollment = is_open_for_enrollment
        if term_start_date is not ...:
            offering.term_start_date = term_start_date
        if term_end_date is not ...:
            offering.term_end_date = term_end_date
        if (
            offering.term_start_date is not None and offering.term_end_date is not None
            and offering.term_start_date > offering.term_end_date
        ):
            raise BusinessRuleViolationError("term_start_date must be before term_end_date.")

        # New dates or a new section letter must not put its weekly classes on top of anything (a clash that was already
        # there before is not this change's doing), and the classes follow the new dates.
        self.date_effects = None
        dates_changed = (offering.term_start_date, offering.term_end_date) != old_dates
        if has_slots and (dates_changed or offering.section_label != old_section):
            tt2 = TimetableService(self.session)
            new = await tt2.offering_clashes(offering)
            added = [m for k, m in new.items() if k not in clashes_before]
            if added:
                what = "these dates" if dates_changed else f"section {offering.section_label}"
                raise BusinessRuleViolationError(f"With {what}, its weekly classes would clash: " + " ".join(added[:4]),
                                                 details={"clashes": [{"kind": k[1], "with": k[2], "message": m} for k, m in new.items() if k not in clashes_before]})
            if dates_changed and offering.term_start_date and offering.term_end_date:
                self.date_effects = await tt2.resync_dates(offering)

        await self.audit.log(
            actor_user_id=actor_id, action="course_offering.updated", entity_type="course_offering", entity_id=offering.id,
            before=before,
            after={"assigned_teacher_id": str(offering.assigned_teacher_id) if offering.assigned_teacher_id else None, "is_open_for_enrollment": offering.is_open_for_enrollment,
                   "capacity": offering.capacity, "section_label": offering.section_label},
        )
        return offering

    async def upload_syllabus(self, offering_id: uuid.UUID, *, content: bytes, original_filename: str, content_type: str, actor_id: uuid.UUID) -> CourseOffering:
        offering = await self.get(offering_id)
        try:
            storage_key, safe_name = save_uploaded_file(
                category="course-syllabi", entity_id=offering.id, content=content,
                original_filename=original_filename, content_type=content_type,
                allowed_content_types=ALLOWED_PDF_CONTENT_TYPES, max_bytes=MAX_CERTIFICATE_PDF_BYTES,
            )
        except ValueError as exc:
            raise BusinessRuleViolationError(str(exc)) from exc

        delete_file(offering.syllabus_storage_key)
        offering.syllabus_storage_key = storage_key
        offering.syllabus_original_name = safe_name
        await self.audit.log(actor_user_id=actor_id, action="course_offering.syllabus_uploaded", entity_type="course_offering", entity_id=offering.id)
        return offering

    async def remove_syllabus(self, offering_id: uuid.UUID, *, actor_id: uuid.UUID) -> CourseOffering:
        offering = await self.get(offering_id)
        delete_file(offering.syllabus_storage_key)
        offering.syllabus_storage_key = None
        offering.syllabus_original_name = None
        await self.audit.log(actor_user_id=actor_id, action="course_offering.syllabus_removed", entity_type="course_offering", entity_id=offering.id)
        return offering

    async def can_manage(self, offering: CourseOffering, *, is_admin: bool, own_teacher_id: uuid.UUID | None) -> bool:
        """Shared ownership check: ADMIN always can; a TEACHER only for
        the offering they're actually assigned to. Same role-based
        scoping discipline as app/students/permissions.py — a bare
        LECTURE_MANAGE permission string doesn't imply 'any offering',
        since every TEACHER holds that permission."""
        return is_admin or (own_teacher_id is not None and offering.assigned_teacher_id == own_teacher_id)


class EnrollmentService:
    """The core business logic: what makes an enrollment valid. See the
    approved plan (conversation history) for the exact rules — summarized
    at each check below."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.offering_repo = CourseOfferingRepository(session)
        self.enrollment_repo = EnrollmentRepository(session)
        self.program_link_repo = CourseProgramRepository(session)
        self.audit = AuditService(session)

    async def _refuse_finished_offering(self, offering) -> None:
        """No one joins a course whose attendance is final or whose result is already decided."""
        from app.academics.models import ResultSheet, ResultSheetStatus

        if getattr(offering, "attendance_locked_at", None) is not None:
            raise BusinessRuleViolationError("This course's attendance is already locked (final), so nobody can join it now.")
        decided = (await self.session.execute(select(ResultSheet.status).where(ResultSheet.course_offering_id == offering.id))).scalar_one_or_none()
        if decided in (ResultSheetStatus.APPROVED, ResultSheetStatus.PUBLISHED):
            raise BusinessRuleViolationError("This course's result is already approved or published, so nobody can join it now.")

    async def enroll(
        self, *, student_id: uuid.UUID, course_offering_id: uuid.UUID, actor_id: uuid.UUID, by_admin: bool = False,
        override_reason: str | None = None,
    ) -> Enrollment:
        """by_admin=True lets the registrar enroll a student even while the
        offering is closed for SELF-enrollment (every other rule -- curriculum,
        credit cap, capacity, clashes -- still applies).
        override_reason (administrator only, at least 10 characters): enrol although a prerequisite is not passed or
        the program's credit-hour limit would be exceeded (an overload). Kept in the activity log."""
        override = (override_reason or "").strip() if by_admin else ""
        if override_reason is not None and not by_admin:
            raise BusinessRuleViolationError("Only an administrator can enrol past a prerequisite or the credit-hour limit.")
        if override_reason is not None and len(override) < 10:
            raise BusinessRuleViolationError("Give a reason of at least 10 characters for enrolling past the rule.")
        overridden: list[str] = []
        offering = await self.offering_repo.get_by_id(course_offering_id)
        if offering is None:
            raise ResourceNotFoundError("Course offering not found.")
        if not by_admin and not offering.is_open_for_enrollment:
            raise BusinessRuleViolationError("This course is not open for enrolment now. Ask the office to open it (Courses → the section → Edit → 'Open for student self-enrollment').")
        await self._refuse_finished_offering(offering)

        # The student's row is locked until this enrollment is saved: two enrollments for the same student at the same
        # moment (a double click, two sections of a combined class, two offices) run one after the other, so the
        # "already enrolled in this course" check below always sees the first one.
        await self.session.execute(select(Student.id).where(Student.id == student_id).with_for_update())
        student = await self.session.get(Student, student_id)
        if student is None:
            raise ResourceNotFoundError("Student not found.")
        if student.status != StudentStatus.ACTIVE:
            raise BusinessRuleViolationError(
                f"Only active students can enroll in courses — this student's status is {student.status.value}."
            )

        course = await self.session.get(Course, offering.course_id)  # explicit fetch, not offering.course — see app/academics/router.py's comments for why relationship access here is a real, proven MissingGreenlet risk
        if course is None:
            raise ResourceNotFoundError("Course not found for this offering.")
        if not course.is_active:
            raise BusinessRuleViolationError(f"'{course.code}' has been deactivated and is no longer open for enrollment.")

        # Re-adding after a withdrawal reuses the same row (the unique
        # constraint on (student, offering) means a second INSERT for the
        # same pair would fail outright) rather than creating a new one.
        existing = await self.enrollment_repo.get_by_student_and_offering(student_id, course_offering_id)
        if existing is not None:
            if existing.status == EnrollmentStatus.ENROLLED:
                raise BusinessRuleViolationError("You are already enrolled in this course.")
            if existing.status == EnrollmentStatus.COMPLETED:
                raise BusinessRuleViolationError(
                    "This offering is already completed for you and can't be re-enrolled in — "
                    "look for a later term's offering to retake it instead."
                )
            # else: WITHDRAWN — falls through, re-validated and re-activated below.

        # Can't be concurrently ENROLLED in the same underlying course via
        # a different offering (e.g. two terms open at once by mistake).
        active_elsewhere = await self.enrollment_repo.get_active_for_student_and_course(student_id, offering.course_id)
        if active_elsewhere is not None and (existing is None or active_elsewhere.id != existing.id):
            raise BusinessRuleViolationError("You are already actively enrolled in this course via a different offering.")

        # Retake eligibility: ANY prior Completed or Withdrawn attempt at
        # this course (pass, fail, or dropped — doesn't matter which)
        # makes this a retake, per approved decision. A retake may be
        # taken in any semester; a first-time attempt must match the
        # student's own program's curriculum slot for this course.
        prior_attempts = await self.enrollment_repo.list_prior_for_course(student_id, offering.course_id)
        # Re-joining the very section one withdrew from is the same attempt, not a retake.
        prior_attempts = [p for p in prior_attempts if existing is None or p.id != existing.id]
        is_retake = len(prior_attempts) > 0

        if not is_retake:
            if student.program_id is None:
                raise BusinessRuleViolationError("You must be assigned to a program before enrolling in courses.")
            course_program = await self.program_link_repo.get(offering.course_id, student.program_id)
            if course_program is None:
                raise BusinessRuleViolationError("This course is not part of your program's curriculum.")
            if course_program.semester_number != student.current_semester:
                raise BusinessRuleViolationError(
                    f"'{course.code}' is offered at semester {course_program.semester_number} in your program, "
                    f"but you are currently at semester {student.current_semester}. You can only enroll in your "
                    f"current semester's courses (or retake a course you've already attempted before, in any semester)."
                )

        # Prerequisites: a first attempt needs every required course passed (published result).
        if not is_retake:
            from app.academics.prerequisites import missing_for

            missing = await missing_for(self.session, student_id, offering.course_id)
            if missing:
                names = ", ".join(c.code for c in missing)
                if override:
                    overridden.append(f"prerequisite not passed: {names}")
                else:
                    raise BusinessRuleViolationError(
                        f"'{course.code}' needs {names} passed first." + (" An administrator can enrol the student anyway, with a reason." if by_admin else ""),
                        details={"overridable": "PREREQUISITE", "missing": [c.code for c in missing]} if by_admin else None)

        # Section rule: a student who belongs to Section B attends Section B's
        # offerings (first attempts only -- a retake may join whichever
        # section suits their timetable).
        # The office may still put them in another section, with a reason (e.g. a timetable that suits them better).
        if (
            not is_retake and student.section_label
            and offering.section_label.strip().lower() != student.section_label.strip().lower()
        ):
            if override:
                overridden.append(f"another section ({offering.section_label}; the student's section is {student.section_label})")
            else:
                raise BusinessRuleViolationError(
                    f"'{course.code}' section '{offering.section_label}' is not your section "
                    f"('{student.section_label}'). Enroll in section '{student.section_label}' instead."
                    + (" An administrator can enrol them here anyway, with a reason, or change the student's section first." if by_admin else ""),
                    details={"overridable": "OTHER_SECTION"} if by_admin else None)

        # Combined class: each program has its own section (often in its own batch term) of the same course. A student
        # goes into their own program's section, not the other program's one that happens to have the same label.
        twin = await self._own_program_section(offering, student)
        if twin is not None:
            if override:
                overridden.append(f"put in another program's section of a combined class ({offering.term_label})")
            else:
                raise BusinessRuleViolationError(
                    f"'{course.code}' {offering.term_label} section {offering.section_label} is another program's section of a combined class. "
                    f"Use {twin.term_label} section {twin.section_label} instead." + (" An administrator can enrol them here anyway, with a reason." if by_admin else ""),
                    details={"overridable": "OTHER_PROGRAM_SECTION", "use_offering_id": str(twin.id)} if by_admin else None)

        # Capacity -- the offering row is locked first, so two students taking the last seat at
        # the same moment cannot both get it.
        if offering.capacity is not None:
            from app.academics.models import CourseOffering as _CO

            await self.session.execute(select(_CO.id).where(_CO.id == offering.id).with_for_update())
            already = await self.offering_repo.enrolled_count(offering.id)
            if already >= offering.capacity:
                raise BusinessRuleViolationError(
                    f"'{course.code}' section '{offering.section_label}' is full ({offering.capacity} seats)."
                )

        # Timetable clash: the student cannot be in two classes at once.
        clash = await TimetableService(self.session).student_clash(student_id, offering, ignore_enrollment_id=existing.id if existing else None)
        if clash:
            raise BusinessRuleViolationError(clash)

        # Credit-hour cap — per the student's OWN program, not the
        # course's (approved decision: configurable per program).
        program = await self.session.get(Program, student.program_id) if student.program_id else None
        if program is None:
            raise BusinessRuleViolationError("You must be assigned to a program before enrolling in courses.")

        current_term_enrollments = await self.enrollment_repo.list_active_for_student_in_term(student_id, offering.term_label)
        # Exclude the row being re-activated from its own "current total" —
        # otherwise a withdraw-then-re-add would double-count it.
        current_term_enrollments = [e for e in current_term_enrollments if existing is None or e.id != existing.id]
        # Explicit fetches, not e.course_offering.course — same
        # discipline as everywhere else in this file now, no exceptions.
        current_credit_total = 0
        for e in current_term_enrollments:
            other_offering = await self.offering_repo.get_by_id(e.course_offering_id)
            other_course = await self.session.get(Course, other_offering.course_id) if other_offering else None
            current_credit_total += other_course.credit_hours if other_course else 0
        prospective_total = current_credit_total + course.credit_hours

        if prospective_total > program.max_credit_hours_per_semester:
            if override:
                overridden.append(f"credit hours {prospective_total} over the limit of {program.max_credit_hours_per_semester}")
            else:
                raise BusinessRuleViolationError(
                    f"Enrolling in '{course.code}' ({course.credit_hours} credit hours) would bring your total for "
                    f"{offering.term_label} to {prospective_total}, exceeding your program's "
                    f"{program.max_credit_hours_per_semester}-hour limit." + (" An administrator can allow an overload, with a reason." if by_admin else ""),
                    details={"overridable": "CREDIT_LIMIT", "total": prospective_total, "limit": program.max_credit_hours_per_semester} if by_admin else None,
                )

        now = datetime.now(timezone.utc)
        if existing is not None:
            existing.status = EnrollmentStatus.ENROLLED
            existing.is_retake = is_retake
            existing.enrolled_at = now
            enrollment = existing
        else:
            enrollment = Enrollment(
                student_id=student_id, course_offering_id=course_offering_id,
                status=EnrollmentStatus.ENROLLED, is_retake=is_retake, enrolled_at=now,
            )
            await self.enrollment_repo.create(enrollment)

        await self.audit.log(
            actor_user_id=actor_id, action="enrollment.created" if existing is None else "enrollment.re_enrolled",
            entity_type="enrollment", entity_id=enrollment.id,
            after={"course_offering_id": str(course_offering_id), "is_retake": is_retake},
        )
        if overridden:
            await self.audit.log(actor_user_id=actor_id, action="enrollment.rule_overridden", entity_type="enrollment", entity_id=enrollment.id,
                                 metadata={"rules": overridden, "reason": override, "course": course.code})

        # Subject/course-level fees (approved decision: charged on
        # EVERY enrollment attempt, including retakes) — deferred import,
        # same cross-module pattern as the fee-on-advancement fix in
        # StudentService.advance_semester_bulk.
        from app.fees.service import FeeStructureService

        await FeeStructureService(self.session).assign_course_fee_for_enrollment(
            student_id=student_id, course_id=offering.course_id, enrollment_id=enrollment.id, actor_id=actor_id
        )

        return enrollment

    async def enroll_many(
        self, *, course_offering_id: uuid.UUID, actor_id: uuid.UUID, student_ids: list[uuid.UUID] | None = None,
        program_id: uuid.UUID | None = None, semester_number: int | None = None, section_label: str | None = None,
    ) -> dict:
        """Registrar batch enrollment: either an explicit list of students, or
        every ACTIVE student matching program / semester / section. Each
        student is attempted independently (savepoint), so one ineligible
        student never blocks the rest -- failures come back with the reason."""
        offering = await self.offering_repo.get_by_id(course_offering_id)
        if offering is None:
            raise ResourceNotFoundError("Course offering not found.")
        if not student_ids and program_id is None and semester_number is None and section_label is None:
            raise BusinessRuleViolationError("Choose students, or a program / semester / section to enroll.")

        if student_ids:
            students = [st for st in [await self.session.get(Student, sid) for sid in student_ids] if st is not None]
        else:
            stmt = select(Student).where(Student.status == StudentStatus.ACTIVE)
            if program_id is not None:
                stmt = stmt.where(Student.program_id == program_id)
            if semester_number is not None:
                stmt = stmt.where(Student.current_semester == semester_number)
            if section_label:
                stmt = stmt.where(func.lower(Student.section_label) == section_label.strip().lower())
            students = list((await self.session.execute(stmt.order_by(Student.roll_number).limit(501))).scalars())
        if len(students) > 500:
            raise BusinessRuleViolationError("More than 500 students matched -- narrow the filter (program/semester/section).")

        enrolled, already, failed = 0, 0, []
        for st in students:
            existing = await self.enrollment_repo.get_by_student_and_offering(st.id, offering.id)
            if existing is not None and existing.status == EnrollmentStatus.ENROLLED:
                already += 1
                continue
            try:
                async with self.session.begin_nested():
                    await self.enroll(student_id=st.id, course_offering_id=offering.id, actor_id=actor_id, by_admin=True)
                enrolled += 1
            except (BusinessRuleViolationError, ResourceNotFoundError) as exc:
                failed.append({"roll_number": st.roll_number, "name": f"{st.first_name} {st.last_name}", "reason": exc.message,
                               "student_id": str(st.id), "overridable": (exc.details or {}).get("overridable") if isinstance(exc.details, dict) else None})
        await self.audit.log(
            actor_user_id=actor_id, action="enrollment.batch_enrolled", entity_type="course_offering", entity_id=offering.id,
            metadata={"enrolled": enrolled, "already_enrolled": already, "failed": len(failed)},
        )
        return {"enrolled": enrolled, "already_enrolled": already, "failed": failed[:200], "failed_count": len(failed)}

    async def explain_self_enrollment(self, *, student_id: uuid.UUID, offering_id: uuid.UUID, actor_id: uuid.UUID) -> dict:
        """Would enroll() accept this student into this offering right now, and if not, why?

        It runs the REAL enroll() rules inside a savepoint that is always rolled back, so the answer can
        never drift from what really happens when the student presses Enroll -- and nothing is saved."""
        class _DryRun(Exception):
            pass

        prior = await self.enrollment_repo.list_prior_for_course(
            student_id, (await self.offering_repo.get_by_id(offering_id)).course_id
        )
        is_retake = len(prior) > 0
        current = await self.enrollment_repo.get_by_student_and_offering(student_id, offering_id)
        already = current is not None and current.status == EnrollmentStatus.ENROLLED
        try:
            async with self.session.begin_nested():
                await self.enroll(student_id=student_id, course_offering_id=offering_id, actor_id=actor_id, by_admin=False)
                raise _DryRun()
        except _DryRun:
            return {"can_enroll": True, "reason": None, "is_retake": is_retake, "already_enrolled": False}
        except (BusinessRuleViolationError, ResourceNotFoundError) as exc:
            return {"can_enroll": False, "reason": exc.message, "is_retake": is_retake, "already_enrolled": already}

    async def withdraw(self, enrollment_id: uuid.UUID, *, student_id: uuid.UUID | None, actor_id: uuid.UUID, reason: str = "REQUEST",
                       keep_future_fees: bool = False) -> Enrollment:
        """student_id is provided for self-service withdrawal (ownership
        check); None for an admin-initiated withdrawal (no ownership
        restriction)."""
        enrollment = await self.enrollment_repo.get_by_id(enrollment_id)
        if enrollment is None or (student_id is not None and enrollment.student_id != student_id):
            raise ResourceNotFoundError("Enrollment not found.")
        if enrollment.status != EnrollmentStatus.ENROLLED:
            raise BusinessRuleViolationError(f"This enrollment is already {enrollment.status.value.lower()}.")

        if reason == "REQUEST":
            from app.core.clock import institute_today

            offering = await self.offering_repo.get_by_id(enrollment.course_offering_id)
            start = offering.term_start_date if offering else None
            if start is not None and (institute_today() - start).days > int(settings.withdrawal_deadline_days):
                if student_id is not None:
                    raise BusinessRuleViolationError(
                        f"The withdrawal deadline ({int(settings.withdrawal_deadline_days)} days after the term started) has passed. Ask the office.")
                reason = "LATE"                      # the office can still withdraw; it shows as W

        enrollment.status = EnrollmentStatus.WITHDRAWN
        enrollment.withdrawal_reason = reason
        enrollment.withdrawn_at = datetime.now(timezone.utc)
        await self.audit.log(
            actor_user_id=actor_id, action="enrollment.withdrawn", entity_type="enrollment", entity_id=enrollment.id,
            metadata={"reason": reason},
        )
        if not keep_future_fees and reason != "ATTENDANCE":
            # This course's own fee: installments not yet due are cancelled (owner decision 6). A student struck off for
            # attendance shortage did not leave by choice: that course's fee stays as it is.
            from app.fees.status_rules import cancel_course_fee_after_withdrawal

            await cancel_course_fee_after_withdrawal(self.session, enrollment, actor_id=actor_id)
        return enrollment

    async def _own_program_section(self, offering, student) -> "CourseOffering | None":
        """When `offering` is one section of a combined class whose term belongs to another program, the section of the
        same combined class that belongs to the student's own program (None when there is no such mix-up)."""
        if offering.combined_group_id is None or student.program_id is None:
            return None
        from app.academics.combined import members, section_owners

        group = await members(self.session, offering)
        owners = await section_owners(self.session, group)
        if owners[offering.id][0] == student.program_id:
            return None
        mine = [o for o in group if o.id != offering.id and owners[o.id][0] == student.program_id]
        if student.section_label:
            mine = [o for o in mine if o.section_label.strip().lower() == student.section_label.strip().lower()] or mine
        return mine[0] if mine else None

    async def removal_blockers(self, enrollment) -> list[str]:
        """Why this enrollment cannot simply be removed as a mistake (empty: it can). Anything recorded against it --
        attendance, marks, a result, a payment on its course fee -- means it really happened: withdraw it instead."""
        from app.academics.models import ClassSession as _CS
        from app.attendance.models import AttendanceRecord
        from app.core.database import Base
        from app.fees.models import FeeAssignment, FeeLedgerEntry, LedgerEntryType

        out = []
        att = (await self.session.execute(select(AttendanceRecord.id).join(_CS, _CS.id == AttendanceRecord.class_session_id).where(
            AttendanceRecord.student_id == enrollment.student_id, _CS.course_offering_id == enrollment.course_offering_id).limit(1))).first()
        if att:
            out.append("attendance is recorded")
        for table in Base.metadata.tables.values():
            if table.name == "fee_assignments":
                continue
            for fk in table.foreign_keys:
                if fk.target_fullname == "enrollments.id":      # by name: never needs the other table loaded
                    if (await self.session.execute(select(fk.parent).where(fk.parent == enrollment.id).limit(1))).first():
                        out.append("marks or results are recorded" if table.name != "supplementary_attempts" else "a supplementary exam is recorded")
        paid = (await self.session.execute(select(FeeLedgerEntry.id).join(FeeAssignment, FeeAssignment.id == FeeLedgerEntry.fee_assignment_id).where(
            FeeAssignment.enrollment_id == enrollment.id, FeeLedgerEntry.entry_type == LedgerEntryType.CREDIT).limit(1))).first()
        if paid:
            out.append("a payment is recorded on its course fee")
        return sorted(set(out))

    async def blocked_ids(self, enrollments) -> set:
        """The bulk form of removal_blockers: which of these enrollments have anything recorded against them, in a few
        grouped queries however many there are (the data checker, a student's profile)."""
        from app.academics.models import ClassSession as _CS
        from app.attendance.models import AttendanceRecord
        from app.core.database import Base
        from app.fees.models import FeeAssignment, FeeLedgerEntry, LedgerEntryType

        enrollments = list(enrollments)
        if not enrollments:
            return set()
        ids = [e.id for e in enrollments]
        blocked: set = set()
        pairs = {(e.student_id, e.course_offering_id): e.id for e in enrollments}
        for sid, oid in (await self.session.execute(select(AttendanceRecord.student_id, _CS.course_offering_id).join(
                _CS, _CS.id == AttendanceRecord.class_session_id).where(
                AttendanceRecord.student_id.in_({p[0] for p in pairs}), _CS.course_offering_id.in_({p[1] for p in pairs})).distinct())).all():
            if (sid, oid) in pairs:
                blocked.add(pairs[(sid, oid)])
        for table in Base.metadata.tables.values():
            if table.name == "fee_assignments":
                continue
            for fk in table.foreign_keys:
                if fk.target_fullname == "enrollments.id":      # by name: never needs the other table loaded
                    blocked |= set((await self.session.execute(select(fk.parent).where(fk.parent.in_(ids)).distinct())).scalars())
        blocked |= set((await self.session.execute(select(FeeAssignment.enrollment_id).join(FeeLedgerEntry, FeeLedgerEntry.fee_assignment_id == FeeAssignment.id)
                                                   .where(FeeAssignment.enrollment_id.in_(ids), FeeLedgerEntry.entry_type == LedgerEntryType.CREDIT).distinct())).scalars())
        return blocked

    async def remove_mistaken(self, enrollment_id: uuid.UUID, *, reason: str, actor_id: uuid.UUID) -> dict:
        """Undo an enrollment made by mistake, as if it never happened: no W on the transcript, and taking the course
        later is not a retake. Only while nothing is recorded against it (see removal_blockers). Its unpaid course fee is
        cancelled. The activity log keeps who removed it, when and why."""
        reason = (reason or "").strip()
        if len(reason) < 10:
            raise BusinessRuleViolationError("Give a reason of at least 10 characters (e.g. enrolled in the wrong course by mistake).")
        enrollment = await self.enrollment_repo.get_by_id(enrollment_id)
        if enrollment is None:
            raise ResourceNotFoundError("Enrollment not found.")
        if enrollment.status == EnrollmentStatus.COMPLETED:
            raise BusinessRuleViolationError("This course is completed with a result, so it cannot be removed.")
        blockers = await self.removal_blockers(enrollment)
        if blockers:
            raise BusinessRuleViolationError("This cannot be removed as a mistake because " + " and ".join(blockers) + ". Withdraw the student instead.")
        offering = await self.offering_repo.get_by_id(enrollment.course_offering_id)
        course = await self.session.get(Course, offering.course_id) if offering else None

        from app.fees.models import AssignmentStatus, FeeAssignment
        from app.fees.status_rules import cancel_future_installments

        cancelled = 0.0
        for a in (await self.session.execute(select(FeeAssignment).where(FeeAssignment.enrollment_id == enrollment.id,
                                                                        FeeAssignment.status == AssignmentStatus.ACTIVE))).scalars().all():
            cancelled += await cancel_future_installments(self.session, a, after=date.min, why="enrolled in the course by mistake", actor_id=actor_id)
        snapshot = {"student_id": str(enrollment.student_id), "course_offering_id": str(enrollment.course_offering_id),
                    "course": course.code if course else None, "term_label": offering.term_label if offering else None,
                    "status": enrollment.status.value, "withdrawal_reason": enrollment.withdrawal_reason}
        student_id = enrollment.student_id
        await self.audit.log(actor_user_id=actor_id, action="enrollment.removed_as_mistake", entity_type="enrollment", entity_id=enrollment.id,
                             before=snapshot, metadata={"reason": reason[:300], "fee_cancelled": round(cancelled, 2)})
        await self.session.delete(enrollment)
        await self.session.flush()
        if course is not None:
            await self.recheck_retakes(student_id, course.id)
        return {"removed": True, "fee_cancelled": round(cancelled, 2)}

    async def recheck_retakes(self, student_id: uuid.UUID, course_id: uuid.UUID) -> int:
        """Set each of this student's attempts at a course to retake or not again, from the attempts before it that
        count (see list_prior_for_course). Returns how many changed."""
        from app.academics.models import CourseOffering as _CO

        rows = list((await self.session.execute(select(Enrollment).join(_CO, _CO.id == Enrollment.course_offering_id).where(
            Enrollment.student_id == student_id, _CO.course_id == course_id).order_by(Enrollment.enrolled_at))).scalars())
        counted = {p.id for p in await self.enrollment_repo.list_prior_for_course(student_id, course_id)}
        changed = 0
        for i, e in enumerate(rows):
            want = any(p.id in counted for p in rows[:i])
            if bool(e.is_retake) != want:
                e.is_retake = want
                changed += 1
        if changed:
            await self.session.flush()
        return changed

    async def set_outcome(self, enrollment_id: uuid.UUID, *, outcome: EnrollmentOutcome, actor_id: uuid.UUID) -> Enrollment:
        """Admin-only placeholder ahead of a real Exams/Grading module —
        marks the enrollment COMPLETED with a final Pass/Fail outcome."""
        enrollment = await self.enrollment_repo.get_by_id(enrollment_id)
        if enrollment is None:
            raise ResourceNotFoundError("Enrollment not found.")
        if enrollment.status == EnrollmentStatus.WITHDRAWN:
            raise BusinessRuleViolationError("Can't record an outcome for a withdrawn enrollment.")
        from app.academics.models import EnrollmentResult

        frozen = (await self.session.execute(select(EnrollmentResult.id).where(EnrollmentResult.enrollment_id == enrollment.id))).first()
        if frozen is not None:
            raise BusinessRuleViolationError("This result is already published with a grade. Correct the marks instead "
                                             "(Result sheets \u2192 correction), so the grade and pass/fail stay the same everywhere.")

        enrollment.status = EnrollmentStatus.COMPLETED
        enrollment.outcome = outcome
        await self.audit.log(
            actor_user_id=actor_id, action="enrollment.outcome_set", entity_type="enrollment", entity_id=enrollment.id,
            after={"outcome": outcome.value},
        )
        return enrollment

    async def other_sections(self, enrollment_id: uuid.UUID) -> list[dict]:
        enrollment = await self.enrollment_repo.get_by_id(enrollment_id)
        if enrollment is None:
            raise ResourceNotFoundError("Enrollment not found.")
        here = await self.offering_repo.get_by_id(enrollment.course_offering_id)
        from app.academics.combined import members

        candidates = {o.id: o for o in await self.offering_repo.list_by_term(here.term_label)}
        for o in await members(self.session, here):            # a combined class's sections in other batch terms too
            candidates.setdefault(o.id, o)
        out = []
        for o in candidates.values():
            if o.course_id != here.course_id or o.id == here.id or o.attendance_locked_at is not None:
                continue
            seats = None if o.capacity is None else max(0, o.capacity - await self.offering_repo.enrolled_count(o.id))
            same_term = o.term_label.strip().lower() == here.term_label.strip().lower()
            out.append({"id": o.id, "section_label": o.section_label, "term_label": o.term_label, "seats_left": seats,
                        "name": o.section_label if same_term else f"{o.section_label} · {o.term_label}"})
        return out

    async def move_section(self, enrollment_id: uuid.UUID, target_offering_id: uuid.UUID, *, actor_id: uuid.UUID) -> Enrollment:
        """Move a student to another section of the same course in the same term (timetable, numbers), or to another
        section of the same combined class (the right batch's section, in its own term).
        Only before anything is recorded for them in this section: once attendance or marks exist,
        withdraw and enrol instead so nothing is silently moved or lost."""
        from app.academics.models import CourseOffering as _CO
        from app.academics.models import StudentMark
        from app.attendance.models import AttendanceRecord

        enrollment = await self.enrollment_repo.get_by_id(enrollment_id)
        if enrollment is None or enrollment.status != EnrollmentStatus.ENROLLED:
            raise BusinessRuleViolationError("Only a current enrollment can be moved.")
        here = await self.offering_repo.get_by_id(enrollment.course_offering_id)
        target = await self.offering_repo.get_by_id(target_offering_id)
        from app.academics.combined import same_group

        if target is None or target.course_id != here.course_id or target.id == here.id or (
                target.term_label.strip().lower() != here.term_label.strip().lower() and not same_group(target, here)):
            raise BusinessRuleViolationError("Choose another section of the same course in the same term, or of the same combined class.")
        await self._refuse_finished_offering(target)
        marks = (await self.session.execute(select(StudentMark.id).where(StudentMark.enrollment_id == enrollment.id))).first()
        att = (await self.session.execute(select(AttendanceRecord.id).join(ClassSession, ClassSession.id == AttendanceRecord.class_session_id)
                                          .where(AttendanceRecord.student_id == enrollment.student_id, ClassSession.course_offering_id == here.id))).first()
        if marks or att:
            raise BusinessRuleViolationError("Attendance or marks are already recorded for this student in this section, so it cannot simply be moved. "
                                             "Withdraw them here and enrol them in the other section instead.")
        if await self.enrollment_repo.get_by_student_and_offering(enrollment.student_id, target.id) is not None:
            raise BusinessRuleViolationError("The student already has a record in that section.")
        if target.capacity is not None:
            await self.session.execute(select(_CO.id).where(_CO.id == target.id).with_for_update())
            if await self.offering_repo.enrolled_count(target.id) >= target.capacity:
                raise BusinessRuleViolationError(f"Section {target.section_label} is full.")
        clash = await TimetableService(self.session).student_clash(enrollment.student_id, target, ignore_enrollment_id=enrollment.id)
        if clash:
            raise BusinessRuleViolationError(clash)
        enrollment.course_offering_id = target.id
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action="enrollment.section_moved", entity_type="enrollment", entity_id=enrollment.id,
                             before={"course_offering_id": str(here.id), "section": here.section_label}, after={"course_offering_id": str(target.id), "section": target.section_label})
        return enrollment

    async def list_for_student(self, student_id: uuid.UUID) -> list[Enrollment]:
        return await self.enrollment_repo.list_for_student(student_id)

    async def list_for_offering(self, course_offering_id: uuid.UUID) -> list[Enrollment]:
        return await self.enrollment_repo.list_for_offering(course_offering_id)

    async def _offerings_for_term_or_fail(self, term_label: str) -> list:
        """The offerings of an EXISTING term. A typo ("Fal 2026") used to
        succeed silently with zero offerings; now it is refused, and a
        case/spacing near-match is suggested."""
        offerings = await self.offering_repo.list_by_term(term_label)
        if not offerings:
            known = await self.offering_repo.list_distinct_terms()
            norm = lambda t: "".join(t.lower().split())
            close = [t for t in known if norm(t) == norm(term_label)]
            hint = f' Did you mean "{close[0]}"?' if close else (f" Known terms: {', '.join(known[:6])}." if known else "")
            raise ResourceNotFoundError(f'No course offerings found for term "{term_label}".{hint}')
        return offerings

    async def clearance(self, offerings: list) -> list[dict]:
        """The semester's clearance, course by course: classes held with no attendance taken (with their dates),
        attendance not locked, result not published, the classes still scheduled after today and the teacher who is
        freed. `pending` lists what is not finished (only for courses with students)."""
        from app.academics.models import ClassSession, ClassSessionStatus, ResultSheet
        from app.attendance.service import AttendanceService

        today = institute_today()
        ids = [o.id for o in offerings]
        sheets = {r.course_offering_id: r.status.value for r in (await self.session.execute(
            select(ResultSheet).where(ResultSheet.course_offering_id.in_(ids)))).scalars()} if ids else {}
        remaining = dict((await self.session.execute(
            select(ClassSession.course_offering_id, func.count()).where(ClassSession.course_offering_id.in_(ids), ClassSession.status == ClassSessionStatus.SCHEDULED,
                                                                         ClassSession.session_date > today).group_by(ClassSession.course_offering_id))).all()) if ids else {}
        att = AttendanceService(self.session)
        out = []
        for o in offerings:
            enrolled = sum(1 for e in await self.enrollment_repo.list_for_offering(o.id) if e.status == EnrollmentStatus.ENROLLED)
            unmarked = [sx.session_date for sx in await att.list_overdue_unmarked_sessions(o.id)] if getattr(o, "attendance_locked_at", None) is None else []
            course = await self.session.get(Course, o.course_id)
            teacher = await self.session.get(Employee, o.assigned_teacher_id) if o.assigned_teacher_id else None
            result = sheets.get(o.id)
            pending = []
            if enrolled:
                if unmarked:
                    pending.append(f"{len(unmarked)} class(es) not marked")
                if getattr(o, "attendance_locked_at", None) is None:
                    pending.append("attendance not locked")
                if result != "PUBLISHED":
                    pending.append("result " + ({"DRAFT": "still being entered", "SUBMITTED": "waiting for approval", "RETURNED": "sent back to the teacher",
                                                 "APPROVED": "approved, not published"}.get(result, "not started")))
            out.append({"offering_id": o.id, "course": f"{course.code if course else '?'}{' ' + o.section_label if getattr(o, 'section_label', None) else ''}",
                        "course_title": course.title if course and hasattr(course, "title") else (course.name if course and hasattr(course, "name") else ""),
                        "teacher": f"{teacher.first_name} {teacher.last_name}" if teacher else None, "students": enrolled,
                        "unmarked_count": len(unmarked), "unmarked_dates": [d.isoformat() for d in unmarked[:30]],
                        "attendance_locked": getattr(o, "attendance_locked_at", None) is not None, "result": result or "NONE",
                        "remaining_classes": int(remaining.get(o.id, 0)), "ends_on": o.term_end_date, "pending": pending})
        return out

    async def _end_semester_blockers(self, offerings: list) -> list[str]:
        """Courses with students that are not finished: classes not marked, attendance not locked, result not published."""
        return [f"{c['course']}: {', '.join(c['pending'])}" for c in await self.clearance(offerings) if c["pending"]]

    async def preview_end_semester(self, term_label: str) -> dict:
        """What end_semester() would do, without changing anything: the clearance the admin sees before confirming."""
        offerings = await self._offerings_for_term_or_fail(term_label)
        courses = await self.clearance(offerings)
        blockers = [f"{c['course']}: {', '.join(c['pending'])}" for c in courses if c["pending"]]
        to_complete = ungraded = 0
        for offering in offerings:
            for enrollment in await self.enrollment_repo.list_for_offering(offering.id):
                if enrollment.status == EnrollmentStatus.ENROLLED:
                    to_complete += 1
                    if enrollment.outcome is None:
                        ungraded += 1
        freed = sorted({c["teacher"] for c in courses if c["teacher"]})
        return {"term_label": term_label, "offerings_affected": len(offerings),
                "enrollments_to_complete": to_complete, "ungraded_count": ungraded,
                "not_ready": blockers, "override_needed": bool(blockers and settings.require_results_before_end_semester),
                "clearance": courses,
                "totals": {"classes_not_marked": sum(c["unmarked_count"] for c in courses), "attendance_not_locked": sum(1 for c in courses if c["students"] and not c["attendance_locked"]),
                           "results_not_published": sum(1 for c in courses if c["students"] and c["result"] != "PUBLISHED"),
                           "classes_to_cancel": sum(c["remaining_classes"] for c in courses), "teachers_freed": freed}}

    async def end_semester(self, term_label: str, *, actor_id: uuid.UUID, override_reason: str | None = None) -> dict:
        """The 'reset enrollment for next semester' action: for every
        offering in this term, close it to new enrollment and finalize
        every still-ENROLLED row to COMPLETED. Outcome (Pass/Fail) is
        left as-is — if an admin already recorded it via set_outcome()
        it's preserved; if not, it stays null (a placeholder ahead of
        a real Exams/Grading module, same as everywhere else this
        project defers grading). This does NOT touch WITHDRAWN rows —
        those are already final and shouldn't be reinterpreted as
        completed. Deliberately does NOT block on ungraded enrollments
        — see preview_end_semester() above, which the UI calls first so
        the admin can see and decide, rather than the backend silently
        blocking a real action on an incomplete feature."""
        offerings = await self._offerings_for_term_or_fail(term_label)
        blockers = await self._end_semester_blockers(offerings)
        override_reason = (override_reason or "").strip() or None
        if blockers and settings.require_results_before_end_semester and (override_reason is None or len(override_reason) < 10):
            raise BusinessRuleViolationError(
                f"{len(blockers)} course(s) are not finished: " + "; ".join(blockers[:8]) + ("; ..." if len(blockers) > 8 else "")
                + ". Lock their attendance and publish their results first, or give a reason (at least 10 letters) to end the semester anyway.",
                details={"not_ready": blockers})
        completed_count = 0
        ungraded_count = 0
        today = institute_today()
        freed = {o.assigned_teacher_id for o in offerings if o.assigned_teacher_id}
        cancelled = 0
        tt = TimetableService(self.session)
        for offering in offerings:
            offering.is_open_for_enrollment = False
            # ended early: the term ends today, and its classes after today are cancelled (out of every timetable), so
            # the teachers are free for new classes. Who taught it stays on record (results, workload, reports).
            if offering.term_end_date is not None and offering.term_end_date > today and (offering.term_start_date is None or offering.term_start_date <= today):
                offering.term_end_date = today
                effect = await tt.resync_dates(offering)
                cancelled += int(effect.get("removed", 0)) + int(effect.get("kept_cancelled", 0))
            enrollments = await self.enrollment_repo.list_for_offering(offering.id)
            for enrollment in enrollments:
                if enrollment.status == EnrollmentStatus.ENROLLED:
                    if enrollment.outcome is None:
                        ungraded_count += 1
                    enrollment.status = EnrollmentStatus.COMPLETED
                    completed_count += 1

        result = {
            "term_label": term_label,
            "offerings_closed": len(offerings),
            "enrollments_completed": completed_count,
            "ungraded_count": ungraded_count,
            "classes_cancelled": cancelled,
            "teachers_freed": len(freed),
        }
        if blockers:
            result["ended_with_unfinished_courses"] = blockers
            result["override_reason"] = override_reason
        await self.audit.log(
            actor_user_id=actor_id, action="enrollment.semester_ended", entity_type="course_offering", entity_id=None,
            metadata=result,
        )
        return result


def _times_overlap(start1: time, end1: time, start2: time, end2: time) -> bool:
    return start1 < end2 and start2 < end1


WEEKDAY_VALUES = [d.value for d in DayOfWeek]


def _norm_days(days) -> str | None:
    """["FRIDAY", "monday"] -> "MONDAY,FRIDAY" (week order); empty / every day -> None."""
    if not days:
        return None
    wanted = {str(d).strip().upper() for d in days if str(d).strip()}
    bad = wanted - set(WEEKDAY_VALUES)
    if bad:
        raise BusinessRuleViolationError(f"Unknown day: {', '.join(sorted(bad))}.")
    if len(wanted) == len(WEEKDAY_VALUES):
        return None
    return ",".join(d for d in WEEKDAY_VALUES if d in wanted) or None


def _share_day(days_a: str | None, days_b: str | None) -> bool:
    if not days_a or not days_b:
        return True
    return bool(set(days_a.split(",")) & set(days_b.split(",")))


def _shift(t: time, minutes: int) -> time:
    total = t.hour * 60 + t.minute + minutes
    if total < 0 or total >= 24 * 60:
        raise BusinessRuleViolationError("That would move a period past midnight. Shorten the change or the day.")
    return time(total // 60, total % 60, t.second)


def _minutes(t: time) -> int:
    return t.hour * 60 + t.minute


class PeriodService:
    """Institute-wide daily periods: the same times every day unless a period is limited to some weekdays (e.g. a
    shorter Friday). A period is a class period, a zero period / assembly, a break, or a library / self-study period.
    Both manual slot creation and the auto-schedulers pick a Period instead of typing arbitrary times."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = PeriodRepository(session)
        self.audit = AuditService(session)

    async def list_all(self) -> list[Period]:
        return await self.repo.list_all()

    @staticmethod
    def _check_kind(kind: str) -> str:
        kind = (kind or "CLASS").upper()
        if kind not in PERIOD_KINDS:
            raise BusinessRuleViolationError("Period type must be one of: " + ", ".join(PERIOD_KINDS.values()) + ".")
        return kind

    @staticmethod
    def _clashes(layout: dict, periods: list[Period]) -> str | None:
        """layout: {period_id: (start, end, days)}. The first two periods that share a day and overlap, if any."""
        items = [(p, *layout[p.id]) for p in periods]
        for i, (a, sa, ea, da) in enumerate(items):
            for b, sb, eb, db in items[i + 1:]:
                if _share_day(da, db) and _times_overlap(sa, ea, sb, eb):
                    return (f"Period {a.period_number} ({_hhmm(sa)}\u2013{_hhmm(ea)}) and Period {b.period_number} "
                            f"({_hhmm(sb)}\u2013{_hhmm(eb)}) would overlap.")
                if a.period_number == b.period_number and _share_day(da, db):
                    return f"There are two Period {a.period_number}s on the same day. Give one another number or other days."
        return None

    async def create(self, *, period_number: int, start_time: time, end_time: time, actor_id: uuid.UUID,
                     kind: str = "CLASS", label: str | None = None, days=None) -> Period:
        if start_time >= end_time:
            raise BusinessRuleViolationError("start_time must be before end_time.")
        kind, days_s = self._check_kind(kind), _norm_days(days)
        label = (label or "").strip() or None
        for other in await self.repo.list_all():
            if not _share_day(days_s, other.days):
                continue
            if other.period_number == period_number:
                raise DuplicateResourceError(f"Period {period_number} already exists on those days.")
            if _times_overlap(start_time, end_time, other.start_time, other.end_time):
                raise BusinessRuleViolationError(
                    f"This overlaps with Period {other.period_number} ({other.start_time}\u2013{other.end_time})."
                )

        period = await self.repo.create(Period(period_number=period_number, start_time=start_time, end_time=end_time,
                                               kind=kind, label=label, days=days_s))
        await self.audit.log(
            actor_user_id=actor_id, action="period.created", entity_type="period", entity_id=period.id,
            after={"period_number": period_number, "start_time": str(start_time), "end_time": str(end_time),
                   "kind": kind, "label": label, "days": days_s},
        )
        return period

    async def change(
        self, period_id: uuid.UUID, *, start_time: time, end_time: time, kind: str | None = None, label: str | None = None,
        days=None, from_date: date | None = None, shift_later: bool = True, apply: bool = False, actor_id: uuid.UUID | None = None,
    ) -> dict:
        """Change a period's times, type, name or days. preview (apply=False) changes nothing and says what would happen.

        Classes already on the timetable at this period move with it from `from_date` (default today): every weekly
        slot of the period, and every class of those slots from that date on whose attendance is not taken yet.
        Classes before that date, and classes whose attendance is taken, stay exactly as recorded.
        shift_later: the periods after this one (on the same days) move by the same number of minutes as its end,
        with their classes, so the day keeps its shape and breaks keep their length."""
        target = await self.repo.get_by_id(period_id)
        if target is None:
            raise ResourceNotFoundError("Period not found.")
        if start_time >= end_time:
            raise BusinessRuleViolationError("The period must start before it ends.")
        kind = self._check_kind(kind or target.kind)
        days_s = _norm_days(days) if days is not None else target.days
        label = (label or "").strip() or None if label is not None else target.label
        from_date = from_date or institute_today()

        periods = await self.repo.list_all()
        slots_of = {p.id: list((await self.session.execute(select(TimetableSlot).where(TimetableSlot.period_id == p.id))).scalars())
                    for p in periods}
        mine = slots_of[target.id]
        if mine and kind not in ("CLASS", "ZERO"):
            raise BusinessRuleViolationError(
                f"{len(mine)} class(es) are timetabled in this period. Move or remove them before making it a {PERIOD_KINDS[kind].lower()}.")
        if mine and days_s:
            off = sorted({sl.day_of_week.value.title() for sl in mine if sl.day_of_week.value not in days_s.split(",")})
            if off:
                raise BusinessRuleViolationError(f"Classes are timetabled in this period on {', '.join(off)}. Keep those days or move the classes first.")

        delta = _minutes(end_time) - _minutes(target.end_time)
        layout = {p.id: (p.start_time, p.end_time, p.days) for p in periods}
        layout[target.id] = (start_time, end_time, days_s)
        moved = {target.id}
        if shift_later and delta:
            for p in periods:
                if p.id != target.id and _share_day(days_s, p.days) and p.start_time >= target.end_time:
                    layout[p.id] = (_shift(p.start_time, delta), _shift(p.end_time, delta), p.days)
                    moved.add(p.id)
        problem = self._clashes(layout, periods)
        if problem:
            hint = "" if shift_later else " Tick 'move the later periods too', or change the next period first."
            raise BusinessRuleViolationError(problem + hint)

        # what moves
        changes, slot_count, session_count, kept = [], 0, 0, 0
        to_move_sessions = []
        for p in sorted(periods, key=lambda x: layout[x.id][0]):
            ns, ne, _d = layout[p.id]
            if p.id not in moved or (ns, ne) == (p.start_time, p.end_time):
                continue
            slot_ids = [sl.id for sl in slots_of[p.id]]
            sessions = []
            if slot_ids:
                sessions = list((await self.session.execute(select(ClassSession).where(
                    ClassSession.timetable_slot_id.in_(slot_ids), ClassSession.session_date >= from_date))).scalars())
            movable = [x for x in sessions if x.attendance_taken_at is None]
            kept += len(sessions) - len(movable)
            slot_count += len(slot_ids)
            session_count += len(movable)
            to_move_sessions.append((p, ns, ne, movable))
            changes.append({"period_number": p.period_number, "label": p.label, "kind": p.kind,
                            "from": f"{_hhmm(p.start_time)}\u2013{_hhmm(p.end_time)}", "to": f"{_hhmm(ns)}\u2013{_hhmm(ne)}",
                            "slots": len(slot_ids), "classes": len(movable)})

        # one-off classes (make-up / extra) from that date that would now overlap a moved period: a warning, not a block
        warnings = []
        oneoffs = list((await self.session.execute(select(ClassSession).where(
            ClassSession.timetable_slot_id.is_(None), ClassSession.session_date >= from_date,
            ClassSession.status == ClassSessionStatus.SCHEDULED))).scalars())
        for x in oneoffs:
            day = DAY_OF_WEEK_BY_PYTHON_WEEKDAY[x.session_date.weekday()].value
            for p, ns, ne, _m in to_move_sessions:
                if _share_day(p.days if p.id != target.id else days_s, day) and _times_overlap(ns, ne, x.start_time, x.end_time) \
                        and not _times_overlap(p.start_time, p.end_time, x.start_time, x.end_time):
                    warnings.append(f"A make-up/extra class on {x.session_date:%d %b} at {_hhmm(x.start_time)} now overlaps Period {p.period_number}.")
                    break
        day_end = max((layout[p.id][1] for p in periods), default=None)
        report = {"applied": False, "changes": changes, "slots": slot_count, "classes": session_count, "kept_with_attendance": kept,
                  "from_date": from_date, "warnings": warnings[:20], "day_ends": _hhmm(day_end) if day_end else None}
        if not apply:
            return report

        before = {"start_time": str(target.start_time), "end_time": str(target.end_time), "kind": target.kind, "label": target.label, "days": target.days}
        for p, ns, ne, movable in to_move_sessions:
            for sl in slots_of[p.id]:
                sl.start_time, sl.end_time = ns, ne
            for x in movable:
                x.start_time, x.end_time = ns, ne
        for p in periods:
            if p.id in moved:
                p.start_time, p.end_time = layout[p.id][0], layout[p.id][1]
        target.kind, target.label, target.days = kind, label, days_s
        await self.session.flush()
        await self.audit.log(
            actor_user_id=actor_id, action="period.changed", entity_type="period", entity_id=target.id, before=before,
            after={"start_time": str(start_time), "end_time": str(end_time), "kind": kind, "label": label, "days": days_s,
                   "from_date": str(from_date), "periods_moved": len(changes), "slots_moved": slot_count, "classes_moved": session_count},
        )
        report["applied"] = True
        return report

    async def delete(self, period_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
        period = await self.repo.get_by_id(period_id)
        if period is None:
            raise ResourceNotFoundError("Period not found.")
        await self.repo.delete(period)
        await self.audit.log(actor_user_id=actor_id, action="period.deleted", entity_type="period", entity_id=period_id)


def _hhmm(t: time) -> str:
    from app.core.timefmt import hm12

    return hm12(t)


def _hm(t) -> str:
    from app.core.timefmt import hm12

    return hm12(t)


class TimetableService:
    """The recurring weekly pattern side of the timetable — creating a
    slot runs the full conflict check (room, teacher, student-batch —
    see _check_conflicts) against every OTHER active slot in the
    institute, then immediately generates one ClassSession per matching
    weekday between the offering's term_start_date and term_end_date.
    See TimetableSlot's own docstring for the full reasoning."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.slot_repo = TimetableSlotRepository(session)
        self.session_repo = ClassSessionRepository(session)
        self.offering_repo = CourseOfferingRepository(session)
        self.course_program_repo = CourseProgramRepository(session)
        self.period_repo = PeriodRepository(session)
        # Remembered for the life of this request: the same course links / enrolment lists / weekday
        # slot lists are looked up many times while checking a timetable, and never change mid-request
        # (the weekday slot list is refreshed whenever a slot is created or deleted).
        self._links_memo: dict = {}
        self._enrolled_memo: dict = {}
        self._day_memo: dict = {}
        self._ended_memo: dict = {}
        self._offering_memo: dict = {}
        self._batch_memo: dict = {}
        self.audit = AuditService(session)

    @staticmethod
    def _ranges_overlap(a: CourseOffering, b: CourseOffering) -> bool:
        """Do two offerings run in overlapping date ranges? (Fall 2026 and
        Spring 2027 never compete for the same room/teacher.) Unknown dates
        are treated as overlapping -- the safe assumption."""
        if None in (a.term_start_date, a.term_end_date, b.term_start_date, b.term_end_date):
            return True
        return a.term_start_date <= b.term_end_date and b.term_start_date <= a.term_end_date

    async def _links_for(self, course_id: uuid.UUID) -> set:
        if course_id not in self._links_memo:
            self._links_memo[course_id] = {
                (l.program_id, l.semester_number) for l in await self.course_program_repo.list_for_course(course_id)
            }
        return self._links_memo[course_id]

    async def _enrolled_for(self, offering_id: uuid.UUID) -> set:
        if offering_id not in self._enrolled_memo:
            self._enrolled_memo[offering_id] = await self.offering_repo.enrolled_student_ids(offering_id)
        return self._enrolled_memo[offering_id]

    async def _slots_on(self, day_of_week: DayOfWeek) -> list:
        if day_of_week not in self._day_memo:
            self._day_memo[day_of_week] = list(await self.slot_repo.list_for_day(day_of_week))
        return self._day_memo[day_of_week]

    async def _offering(self, offering_id: uuid.UUID):
        if offering_id not in self._offering_memo:
            self._offering_memo[offering_id] = await self.offering_repo.get_by_id(offering_id)
        return self._offering_memo[offering_id]

    async def _live_neighbours(
        self, offering: CourseOffering, day_of_week: DayOfWeek, start_time: time, end_time: time,
        exclude_slot_id: uuid.UUID | None = None,
    ) -> list[tuple[TimetableSlot, CourseOffering]]:
        """Every OTHER slot on this weekday, at an overlapping time, belonging to
        an offering that runs at the same time of year."""
        out = []
        for slot in await self._slots_on(day_of_week):
            if slot.id == exclude_slot_id:
                continue
            if not _times_overlap(start_time, end_time, slot.start_time, slot.end_time):
                continue
            other = await self._offering(slot.course_offering_id)
            if other is None or not self._ranges_overlap(offering, other):
                continue
            if other.id != offering.id and await self._term_ended(other):
                continue                                   # a semester that has ended no longer holds its rooms or teachers
            out.append((slot, other))
        return out

    async def _term_ended(self, offering: CourseOffering) -> bool:
        """Has this offering's semester ended? Its end date is past, or its term is closed (Terms page)."""
        from app.core.clock import institute_today

        if offering.term_end_date is not None and offering.term_end_date < institute_today():
            return True
        key = (offering.term_label or "").strip().lower()
        if key not in self._ended_memo:
            from sqlalchemy import func, select

            from app.academics.terms import AcademicTerm, TermStatus

            term = (await self.session.execute(select(AcademicTerm).where(func.lower(AcademicTerm.label) == key))).scalars().first()
            self._ended_memo[key] = term is not None and (term.status == TermStatus.CLOSED or (
                term.end_date is not None and term.end_date < institute_today()))
        return self._ended_memo[key]

    async def _term_batch(self, label: str):
        """Which batch (program, semester) a term is for: the program/semester set on the registered term, else the
        program-semesters that EVERY course offered in the term belongs to. None when that cannot be told."""
        key = (label or "").strip().lower()
        if key in self._batch_memo:
            return self._batch_memo[key]
        from sqlalchemy import func, select

        from app.academics.terms import AcademicTerm

        term = (await self.session.execute(select(AcademicTerm).where(func.lower(AcademicTerm.label) == key))).scalars().first()
        found = None
        if term is not None and term.program_id is not None:
            found = {(term.program_id, term.semester)}
        else:
            common = None
            for course_id in set((await self.session.execute(select(CourseOffering.course_id).where(
                    func.lower(CourseOffering.term_label) == key))).scalars()):
                links = await self._links_for(course_id)
                common = set(links) if common is None else common & links
            found = common or None
        self._batch_memo[key] = found
        return found

    async def _different_batches(self, label_a: str, label_b: str) -> bool:
        if (label_a or "").strip().lower() == (label_b or "").strip().lower():
            return False
        a, b = await self._term_batch(label_a), await self._term_batch(label_b)
        if not a or not b:
            return False
        return not any(pa == pb and (sa is None or sb is None or sa == sb) for pa, sa in a for pb, sb in b)

    async def _what(self, other: CourseOffering) -> str:
        """How a clashing class is named in a message: "BIO101 (Fall 2026 BSN 2nd, section A)"."""
        course = await self.session.get(Course, other.course_id)
        return f"{course.code if course else 'a class'} ({other.term_label}, section {other.section_label})"

    async def _people_conflict(self, offering: CourseOffering, neighbours: list, when: str) -> str | None:
        """Everything except the room: teacher, student cohort, actual enrolled students.
        Returns the reason it cannot be placed here, or None if it can."""
        # 2. Teacher -- one person cannot teach two classes at once (sections of one combined class are one class).
        from app.academics.combined import same_group

        if offering.assigned_teacher_id is not None:
            for slot, other in neighbours:
                if other.id != offering.id and not same_group(offering, other) and other.assigned_teacher_id == offering.assigned_teacher_id:
                    return (f"The teacher already teaches {await self._what(other)} on {when.format(_hm(slot.start_time), _hm(slot.end_time))}. "
                            "Choose another period, or another teacher.")

        # 3. Student cohort -- the SAME section of the same program+semester cannot attend two
        # different courses at once. Different sections (A vs B, Morning vs Evening) are different
        # students, and other sections of the SAME course are alternatives, so neither conflicts.
        batch_keys = await self._links_for(offering.course_id)
        if batch_keys:
            for slot, other in neighbours:
                if other.id == offering.id or other.course_id == offering.course_id:
                    continue
                if other.section_label.strip().lower() != offering.section_label.strip().lower():
                    continue
                # One term per batch ("AHS BS Dental 4th", "AHS BS Anesthesia 4th"): a shared course is linked to both
                # programs, but a section in ANOTHER batch's term is another group of students. Skipped only when both
                # terms are known to be different batches; real shared students are still caught by check 4 below.
                if await self._different_batches(offering.term_label, other.term_label):
                    continue
                if batch_keys & await self._links_for(other.course_id):
                    return (
                        f"Students of section {offering.section_label} of this batch already have {await self._what(other)} "
                        f"on {when.format(_hm(slot.start_time), _hm(slot.end_time))}. Choose another period."
                    )

        # 4. Actual enrolled students -- if even ONE student is enrolled in both offerings they
        # cannot attend both, whatever the sections say.
        my_students = await self._enrolled_for(offering.id)
        if my_students:
            for slot, other in neighbours:
                if other.id == offering.id:
                    continue
                shared = my_students & await self._enrolled_for(other.id)
                if shared:
                    return (f"{len(shared)} enrolled student(s) of this class already have {await self._what(other)} "
                            f"on {when.format(_hm(slot.start_time), _hm(slot.end_time))}. Choose another period.")
        return None

    async def _check_conflicts(
        self, *, course_offering_id: uuid.UUID, day_of_week: DayOfWeek, start_time: time, end_time: time,
        room: str, exclude_slot_id: uuid.UUID | None = None,
    ) -> None:
        offering = await self._offering(course_offering_id)
        from app.academics.rooms import RoomService       # once rooms are listed: a listed room with enough seats

        await RoomService(self.session).check_for_class(room, len(await self._enrolled_for(course_offering_id)))
        neighbours = await self._live_neighbours(offering, day_of_week, start_time, end_time, exclude_slot_id)
        when = f"{day_of_week.value.title()} {{}}\u2013{{}}"
        try:
            await self._room_and_people(offering, neighbours, room, when, at=(day_of_week, start_time, end_time))
        except BusinessRuleViolationError as exc:
            # The same course of another batch is already here at this time (e.g. LB101 for BSN and for AHS 1st, one
            # teacher, one room): that is one class taught together. Say so, and offer to combine; nothing is merged unasked.
            from app.academics.combined import concurrent, same_group

            twin = next((other for slot, other in neighbours if other.id != offering.id and other.course_id == offering.course_id
                         and not same_group(offering, other) and concurrent(offering, other)
                         and slot.start_time == start_time and slot.end_time == end_time), None)
            if twin is None:
                # say what IS free: the nearest periods where the room, the teacher and the students are all free
                free = await self.suggest_free(offering, room, day_of_week=day_of_week, exclude_slot_id=exclude_slot_id)
                details = dict(exc.details or {})
                details["suggestions"] = free
                tip = (" Free instead: " + "; ".join(f["label"] for f in free[:3]) + ".") if free else \
                    " No period this week is free for this class in this room: try another room, or move one of the classes named."
                raise BusinessRuleViolationError(exc.message.rstrip() + tip, details=details) from None
            course = await self.session.get(Course, offering.course_id)
            code = course.code if course else "This course"
            tslot = next(sl for sl, o in neighbours if o.id == twin.id)
            raise BusinessRuleViolationError(
                f"{code} for {twin.term_label} (section {twin.section_label}) is already on {when.format(_hm(tslot.start_time), _hm(tslot.end_time))} "
                f"in room {tslot.room} ({exc.message.rstrip('.')}). "
                f"If both batches are taught together, combine {offering.term_label} with it: one teacher, one room, one timetable.",
                details={"combine": {"offering_id": str(offering.id), "with_offering_id": str(twin.id), "course": code,
                                     "term": offering.term_label, "with_term": twin.term_label, "with_section": twin.section_label}}) from None

    async def _room_and_people(self, offering, neighbours, room, when, at=None) -> None:
        """Raise when the class cannot go here, naming EVERY clash (room, teacher, the batch's students, enrolled
        students), each with the class it clashes with (details["clashes"])."""
        clashes = await self._all_clashes(offering, neighbours, room, when, at=at)
        if clashes:
            msg = clashes[0]["message"] if len(clashes) == 1 else \
                f"{len(clashes)} clashes here: " + " ".join(f"({i}) {c['message']}" for i, c in enumerate(clashes, 1))
            raise BusinessRuleViolationError(msg, details={"clashes": clashes})

    async def _all_clashes(self, offering, neighbours, room, when, at=None) -> list[dict]:
        """at = (day, start, end): also the teacher's own "cannot teach then" times (Timetable -> Free times)."""
        from app.academics.combined import same_group

        out: list[dict] = []
        if at is not None and offering.assigned_teacher_id is not None:
            why = await self._teacher_unavailable(offering.assigned_teacher_id, *at)
            if why:
                out.append({"kind": "unavailable", "with": why, "message": why})
        # 1. Room -- a physical resource, whoever owns the booking.
        for slot, other in neighbours:
            if same_group(offering, other):          # a combined class shares its room on purpose
                continue
            if "".join((slot.room or "").split()).lower() == "".join((room or "").split()).lower():     # "Lab 1" and "lab1" are the same room
                out.append({"kind": "room", "with": await self._what(other), "message":
                            f"Room {room} already has {await self._what(other)} on {when.format(_hm(slot.start_time), _hm(slot.end_time))}."})
                break
        # 2-4. Teacher, the batch's students, enrolled students: each checked on its own, so all are named
        for slot, other in neighbours:
            if other.id == offering.id:
                continue
            problem = await self._people_conflict(offering, [(slot, other)], when)
            if problem:
                kind = "teacher" if problem.startswith("The teacher") else "enrolled" if "enrolled student" in problem else "students"
                text = problem.replace(" Choose another period, or another teacher.", "").replace(" Choose another period.", "")
                what = await self._what(other)
                if not any(c["kind"] == kind and c["with"] == what for c in out):
                    out.append({"kind": kind, "with": what, "message": text})
        return out

    async def clash_report(self, *, term_label: str | None = None, max_suggest: int = 30) -> dict:
        """Check the whole live timetable (or one term's): every pair of classes that clash, why, and the nearest free
        periods for the one to move. Semesters that have ended are left out."""
        from app.academics.models import Course

        slots = await self.slot_repo.list_all()
        seen: set = set()
        rows: list[dict] = []
        warns: list[dict] = []
        for slot in slots:
            offering = await self._offering(slot.course_offering_id)
            if offering is None or await self._term_ended(offering):
                continue
            if term_label and (offering.term_label or "").strip().lower() != term_label.strip().lower():
                continue
            neighbours = await self._live_neighbours(offering, slot.day_of_week, slot.start_time, slot.end_time, slot.id)
            when = f"{slot.day_of_week.value.title()} {{}}\u2013{{}}"
            for c in await self._all_clashes(offering, neighbours, slot.room, when, at=(slot.day_of_week, slot.start_time, slot.end_time)):
                other = None
                for sl, o in neighbours:
                    if c["with"] == await self._what(o):
                        other = sl
                        break
                key = frozenset({str(slot.id), str(other.id) if other else c["with"]}) | {c["kind"]}
                if key in seen:
                    continue
                seen.add(key)
                course = await self.session.get(Course, offering.course_id)
                row = {"slot_id": str(slot.id), "offering_id": str(offering.id), "kind": c["kind"], "message": c["message"],
                       "class": f"{course.code if course else ''} ({offering.term_label}, section {offering.section_label})",
                       "when": f"{slot.day_of_week.value.title()} {_hm(slot.start_time)}\u2013{_hm(slot.end_time)}", "room": slot.room,
                       "with": c["with"], "suggestions": []}
                if len(rows) < max_suggest:
                    row["suggestions"] = await self.suggest_free(offering, slot.room, day_of_week=slot.day_of_week, exclude_slot_id=slot.id, limit=3)
                rows.append(row)
            for w in await self.soft_warnings(offering, slot.day_of_week, slot.start_time, slot.end_time, slot.room, slot.id):
                if w["kind"] == "sameday":
                    key = frozenset({str(offering.id), slot.day_of_week.value, "sameday"})
                    if key in seen:
                        continue
                    seen.add(key)
                course = await self.session.get(Course, offering.course_id)
                warns.append({"slot_id": str(slot.id), "offering_id": str(offering.id), "kind": w["kind"], "message": w["message"],
                              "class": f"{course.code if course else ''} ({offering.term_label}, section {offering.section_label})",
                              "when": f"{slot.day_of_week.value.title()} {_hm(slot.start_time)}\u2013{_hm(slot.end_time)}", "room": slot.room})
        return {"clashes": rows, "count": len(rows), "checked": len(slots), "warnings": warns}

    async def offering_clashes(self, offering: CourseOffering) -> dict:
        """Every hard clash of this section's weekly classes as they stand (key -> message), with the section's dates and
        section letter as they are now in memory. Used to refuse a change of dates or section that ADDS a clash."""
        out: dict = {}
        for sl in await self.slot_repo.list_for_offering(offering.id):
            neighbours = await self._live_neighbours(offering, sl.day_of_week, sl.start_time, sl.end_time, sl.id)
            when = f"{sl.day_of_week.value.title()} {{}}\u2013{{}}"
            for c in await self._all_clashes(offering, neighbours, sl.room, when):
                out[(str(sl.id), c["kind"], c["with"])] = c["message"]
        return out

    async def resync_dates(self, offering: CourseOffering) -> dict:
        """The section's dates changed: classes outside the new dates come off (classes already held, or with a topic,
        files or a cover, stay; untouched ones are removed, others cancelled), and the weekly classes are created for
        new days from today on (never in the past)."""
        from sqlalchemy import text

        if offering.term_start_date is None or offering.term_end_date is None:
            return {"added": 0, "removed": 0, "kept_cancelled": 0}
        params = {"o": offering.id, "s": offering.term_start_date, "e": offering.term_end_date}
        outside = "cs.course_offering_id = :o AND cs.timetable_slot_id IS NOT NULL AND (cs.session_date < :s OR cs.session_date > :e)"
        kept = (await self.session.execute(text(
            "UPDATE class_sessions cs SET status = 'CANCELLED', cancelled_reason = 'Outside the term dates' "
            f"WHERE {outside} AND cs.status = 'SCHEDULED' AND cs.attendance_taken_at IS NULL AND {self._KEEP_SQL}"), params)).rowcount
        removed = (await self.session.execute(text(f"DELETE FROM class_sessions cs WHERE {outside} AND NOT {self._KEEP_SQL}"), params)).rowcount
        before = (await self.session.execute(text("SELECT count(*) FROM class_sessions WHERE course_offering_id = :o"), {"o": offering.id})).scalar_one()
        today = institute_today()
        for sl in await self.slot_repo.list_for_offering(offering.id):
            await self._generate_sessions_for_slot(sl, offering, max(today, offering.term_start_date))
        await self.session.flush()
        after = (await self.session.execute(text("SELECT count(*) FROM class_sessions WHERE course_offering_id = :o"), {"o": offering.id})).scalar_one()
        return {"added": int(after - before), "removed": int(removed or 0), "kept_cancelled": int(kept or 0)}

    async def soft_warnings(self, offering: CourseOffering, day_of_week: DayOfWeek, start_time: time, end_time: time, room: str,
                            exclude_slot_id: uuid.UUID | None = None) -> list[dict]:
        """What the smart timetable avoids but a person may choose on purpose: the course twice in a day, the teacher over
        their classes-a-day limit, a lab section outside a lab."""
        from sqlalchemy import select

        out: list[dict] = []
        day = day_of_week.value.title()
        mine = [sl for sl in await self.slot_repo.list_for_offering(offering.id) if sl.id != exclude_slot_id]
        if any(sl.day_of_week == day_of_week for sl in mine):
            out.append({"kind": "sameday", "message": f"This class already meets on {day}; the course would be taught twice that day."})
        if offering.assigned_teacher_id is not None:
            from app.timetabling.models import TeacherAvailability

            a = (await self.session.execute(select(TeacherAvailability).where(
                TeacherAvailability.employee_id == offering.assigned_teacher_id))).scalar_one_or_none()
            if a is not None and a.max_per_day:
                count = 0
                for sl in await self._slots_on(day_of_week):
                    if sl.id == exclude_slot_id:
                        continue
                    other = await self._offering(sl.course_offering_id)
                    if other is not None and other.assigned_teacher_id == offering.assigned_teacher_id and self._ranges_overlap(offering, other) \
                            and not await self._term_ended(other):
                        count += 1
                if count + 1 > a.max_per_day:
                    out.append({"kind": "limit", "message": f"The teacher would have {count + 1} classes on {day}; their limit is {a.max_per_day} a day."})
        if offering.double_period:
            from app.academics.rooms import Room, room_key

            r = (await self.session.execute(select(Room).where(Room.key == room_key(room)))).scalar_one_or_none()
            if r is not None and r.kind != "LAB":
                out.append({"kind": "lab", "message": f"This section is taught as a lab, but {r.name} is not a lab."})
        return out

    async def _warn_or_reason(self, offering, day_of_week, start_time, end_time, room, exclude_slot_id, reason, actor_id) -> None:
        warnings = await self.soft_warnings(offering, day_of_week, start_time, end_time, room, exclude_slot_id)
        if not warnings:
            return
        reason = (reason or "").strip()
        if len(reason) < 5:
            raise BusinessRuleViolationError(
                "Please check: " + " ".join(w["message"] for w in warnings) + " Give a reason to place it anyway.",
                details={"warnings": warnings, "needs_reason": True})
        await self.audit.log(actor_user_id=actor_id, action="timetable_slot.warning_overridden", entity_type="course_offering", entity_id=offering.id,
                             metadata={"warnings": [w["message"] for w in warnings], "reason": reason[:300], "day": day_of_week.value,
                                       "start": str(start_time), "room": room})

    async def _teacher_unavailable(self, teacher_id, day_of_week, start_time, end_time) -> str | None:
        """The teacher marked a period at this time as one they cannot teach (Timetable -> Free times)."""
        if not hasattr(self, "_avail_memo"):
            self._avail_memo = {}
        if teacher_id not in self._avail_memo:
            from sqlalchemy import select

            from app.timetabling.models import TeacherAvailability

            a = (await self.session.execute(select(TeacherAvailability).where(TeacherAvailability.employee_id == teacher_id))).scalar_one_or_none()
            self._avail_memo[teacher_id] = set(a.blocked or []) if a else set()
        blocked = self._avail_memo[teacher_id]
        if not blocked:
            return None
        from sqlalchemy import select

        for p in (await self.session.execute(select(Period))).scalars():
            if f"{day_of_week.value}|{p.id}" in blocked and _times_overlap(start_time, end_time, p.start_time, p.end_time):
                from app.employees.models import Employee

                e = await self.session.get(Employee, teacher_id)
                who = f"{e.first_name} {e.last_name}".strip() if e else "The teacher"
                return (f"{who} marked {day_of_week.value.title()} {_hm(p.start_time)}\u2013{_hm(p.end_time)} as a time they cannot teach "
                        "(Timetable \u2192 Free times).")
        return None

    async def suggest_free(self, offering: CourseOffering, room: str, *, day_of_week: DayOfWeek | None = None,
                           exclude_slot_id: uuid.UUID | None = None, limit: int = 5) -> list[dict]:
        """Periods where this class fits with nothing in the way (room, teacher, students): the same day first, then the
        rest of the week, earliest first. For "use this" buttons beside a clash."""
        from sqlalchemy import distinct, select

        periods = [p for p in (await self.session.execute(select(Period).order_by(Period.start_time))).scalars().all() if p.holds_class]
        used = set((await self.session.execute(select(distinct(TimetableSlot.day_of_week)))).scalars().all())
        days = [d for d in DayOfWeek if d in used] or [d for d in DayOfWeek][:5]      # the institute's working days
        if day_of_week is not None:
            days = [day_of_week] + [d for d in days if d != day_of_week]
        taken = {(sl.day_of_week, sl.start_time) for sl in await self.slot_repo.list_for_offering(offering.id) if sl.id != exclude_slot_id}
        taken_days = {d for d, _t in taken}
        out: list[dict] = []
        for d in days:
            if d in taken_days and d != day_of_week:          # one class of a course a day, where it can be kept
                continue
            for p in sorted(periods, key=lambda x: x.start_time):
                if not p.applies_on(d) or (d, p.start_time) in taken:
                    continue
                neighbours = await self._live_neighbours(offering, d, p.start_time, p.end_time, exclude_slot_id)
                if await self._all_clashes(offering, neighbours, room, f"{d.value.title()} {{}}\u2013{{}}", at=(d, p.start_time, p.end_time)):
                    continue
                out.append({"day_of_week": d.value, "period_id": str(p.id), "period_number": p.period_number,
                            "start": _hm(p.start_time), "end": _hm(p.end_time), "room": room,
                            "label": f"{d.value.title()}, period {p.period_number} ({_hm(p.start_time)}\u2013{_hm(p.end_time)}), room {room}"})
                if len(out) >= limit:
                    return out
        return out

    async def offering_repo_enrolled(self, offering_id: uuid.UUID) -> set[uuid.UUID]:
        return await self._enrolled_for(offering_id)

    @silently                     # building a timetable in bulk: no message per class (app/notifications/changes.py)
    async def auto_schedule_term(
        self, *, term_label: str, rooms: list[str], sessions_per_week: int | None, actor_id: uuid.UUID
    ) -> dict:
        """Timetable a WHOLE term in one action: every offering that has no
        weekly slots yet gets auto-scheduled, trying each supplied room in turn
        until one is free at a conflict-free time. Classes a week follow the course
        catalog: one theory class per theory credit hour and one lab per lab credit
        hour (a 3+1 course: 3 theory classes + 1 lab), unless the section says
        otherwise on the smart timetable. A lab is two back-to-back periods in a
        lab room (rooms listed as labs under Timetable -> Rooms), on a day with no
        theory class of that course. `sessions_per_week`, when given, sets the
        number of THEORY classes; labs still follow the catalog. Each offering is
        all or nothing and independent -- one that cannot be placed is reported
        with the reason and never blocks the rest."""
        rooms = [r.strip() for r in rooms if r and r.strip()]
        if not rooms:
            raise BusinessRuleViolationError("Give at least one room to schedule into.")
        term = await self.offering_repo.canonical_term_label(term_label)
        offerings = await self.offering_repo.list_by_term(term)
        if not offerings:
            raise ResourceNotFoundError(f"No course offerings exist for {term}.")
        periods = await self.period_repo.list_all()
        if not periods:
            raise BusinessRuleViolationError("No periods have been defined yet — define at least one Period first.")
        from app.academics.rooms import Room
        from app.timetabling.labs import default_per_week, labs_for

        lab_names = {r.name.lower() for r in (await self.session.execute(select(Room).where(Room.kind == "LAB", Room.is_active.is_(True)))).scalars()}
        lab_rooms_listed = sorted((await self.session.execute(select(Room.name).where(Room.kind == "LAB", Room.is_active.is_(True)))).scalars())
        theory_rooms = [r for r in rooms if r.lower() not in lab_names] or rooms      # labs are kept for labs, when listed
        lab_rooms = [r for r in rooms if r.lower() in lab_names] or lab_rooms_listed or rooms
        scheduled, skipped, failed = [], [], []
        rows = []
        for o in offerings:
            course = await self.session.get(Course, o.course_id)
            rows.append((course.code if course else "?", o.section_label, o, course))
        for code, section, o, course in sorted(rows, key=lambda r: (r[0], r[1])):
            if await self.slot_repo.list_for_offering(o.id):
                skipped.append({"course_code": code, "section": section, "reason": "already has a timetable"})
                continue
            need = default_per_week(course, o)
            labs = labs_for(o, need, course)
            theory = need - labs
            if sessions_per_week and not o.double_period:
                theory = sessions_per_week
            if theory + labs > 5:
                failed.append({"course_code": code, "section": section,
                               "reason": f"It needs {theory} theory classes and {labs} labs a week, more than one a weekday. Reduce them."})
                continue
            day_rooms: dict = {}
            period = None
            if theory:
                placement = await self._find_placement(o, theory, theory_rooms, periods)
                if placement is None:
                    failed.append({"course_code": code, "section": section,
                                   "reason": f"No {theory}-day slot was free (teacher, students and a room) at any period. "
                                             "Add rooms or periods, or reduce classes per week."})
                    continue
                period, day_rooms = placement
            try:
                async with self.session.begin_nested():
                    generated = 0
                    for day, chosen_room in day_rooms.items():
                        _slot, count = await self.create_slot(
                            course_offering_id=o.id, period_id=period.id, day_of_week=day, room=chosen_room, actor_id=actor_id
                        )
                        generated += count
                    lab_rooms_used = []
                    if labs:
                        found = await self._find_lab_placement(o, labs, lab_rooms, periods, avoid=set(day_rooms))
                        if found is None:
                            raise BusinessRuleViolationError(
                                f"Its {labs} lab{'s' if labs > 1 else ''} (two back-to-back periods in a lab) could not be placed: no day "
                                "without its theory class had two free periods in a row with a free lab. Add a lab or periods, "
                                "or place the lab by hand. Nothing was placed for this course.")
                        for day, p1, p2, lab_room in found:
                            for p in (p1, p2):
                                _slot, count = await self.create_slot(
                                    course_offering_id=o.id, period_id=p.id, day_of_week=day, room=lab_room, actor_id=actor_id)
                                generated += count
                            lab_rooms_used.append(lab_room)
                scheduled.append({"course_code": code, "section": section,
                                  "room": ", ".join(sorted(set(day_rooms.values()) | set(lab_rooms_used))),
                                  "classes_per_week": theory + labs, "theory": theory, "labs": labs, "sessions_generated": generated})
            except BusinessRuleViolationError as exc:
                self._day_memo.clear()          # the rolled-back slots must not linger in the remembered lists
                failed.append({"course_code": code, "section": section, "reason": exc.message})
        await self.audit.log(
            actor_user_id=actor_id, action="timetable.term_auto_scheduled", entity_type="course_offering", entity_id=None,
            metadata={"term": term, "scheduled": len(scheduled), "skipped": len(skipped), "failed": len(failed)},
        )
        return {"scheduled": scheduled, "skipped": skipped, "failed": failed}

    @silently                     # building a timetable in bulk: no message per class (app/notifications/changes.py)
    async def copy_from_term(self, *, source_term: str, target_term: str, actor_id: uuid.UUID) -> dict:
        """Repeat last term's timetable: for each offering of the target term
        that has no slots, copy the weekly slots (day, period, room) of the SAME
        course and section from the source term. Every copied slot goes through
        the normal conflict checks; anything that cannot be copied is reported."""
        source = await self.offering_repo.canonical_term_label(source_term)
        target = await self.offering_repo.canonical_term_label(target_term)
        if source.lower() == target.lower():
            raise BusinessRuleViolationError("Choose two different terms.")
        source_offerings = await self.offering_repo.list_by_term(source)
        if not source_offerings:
            raise ResourceNotFoundError(f"No course offerings exist for {source}.")
        by_key = {(o.course_id, o.section_label.strip().lower()): o for o in source_offerings}
        targets = await self.offering_repo.list_by_term(target)
        if not targets:
            raise ResourceNotFoundError(f"No course offerings exist for {target}. Open the semester first.")
        scheduled, skipped, failed = [], [], []
        for o in targets:
            course = await self.session.get(Course, o.course_id)
            code = course.code if course else "?"
            if await self.slot_repo.list_for_offering(o.id):
                skipped.append({"course_code": code, "section": o.section_label, "reason": "already has a timetable"})
                continue
            src = by_key.get((o.course_id, o.section_label.strip().lower()))
            if src is None:
                failed.append({"course_code": code, "section": o.section_label, "reason": f"not offered in {source}"})
                continue
            src_slots = await self.slot_repo.list_for_offering(src.id)
            if not src_slots:
                failed.append({"course_code": code, "section": o.section_label, "reason": f"had no timetable in {source}"})
                continue
            copied, problems = 0, []
            for sl in src_slots:
                try:
                    async with self.session.begin_nested():
                        await self.create_slot(course_offering_id=o.id, period_id=sl.period_id,
                                               day_of_week=sl.day_of_week, room=sl.room, actor_id=actor_id)
                    copied += 1
                except (BusinessRuleViolationError, ResourceNotFoundError) as exc:
                    problems.append(f"{sl.day_of_week.value}: {exc.message}")
            if copied and not problems:
                scheduled.append({"course_code": code, "section": o.section_label, "slots_copied": copied})
            elif copied:
                failed.append({"course_code": code, "section": o.section_label,
                               "reason": f"copied {copied} of {len(src_slots)} slots; " + "; ".join(problems)[:200]})
            else:
                failed.append({"course_code": code, "section": o.section_label, "reason": "; ".join(problems)[:240]})
        await self.audit.log(
            actor_user_id=actor_id, action="timetable.copied_from_term", entity_type="course_offering", entity_id=None,
            metadata={"from": source, "to": target, "scheduled": len(scheduled), "failed": len(failed)},
        )
        return {"scheduled": scheduled, "skipped": skipped, "failed": failed}

    async def assert_teacher_free_for_offering(self, offering: CourseOffering, teacher_id: uuid.UUID) -> None:
        """Before (re)assigning a teacher to an offering that already has
        timetable slots: none of those slots may overlap the teacher's other
        classes."""
        clashes = await self._teacher_clashes(offering, teacher_id)
        if not clashes:
            return
        from app.employees.models import Employee

        e = await self.session.get(Employee, teacher_id)
        who = f"{e.first_name} {e.last_name}".strip() if e else "That teacher"
        # who IS free at every one of this section's times (teachers, least busy first is the list above the box)
        free = []
        from app.timetabling.workload import WorkloadService

        for t in await WorkloadService(self.session).teachers():
            if t.id == teacher_id or t.id == offering.assigned_teacher_id:
                continue
            if not await self._teacher_clashes(offering, t.id):
                free.append({"id": str(t.id), "name": f"{t.first_name} {t.last_name}".strip()})
            if len(free) >= 5:
                break
        # to keep THIS teacher: times this section's clashing class could move to, where the teacher, the students and
        # the room are all free (the teacher is put on the section in memory only, never saved, to ask that question)
        keep = []
        from app.core.clock import institute_today

        start = max(institute_today(), offering.term_start_date) if offering.term_start_date else institute_today()
        with self.session.no_autoflush:
            was = offering.assigned_teacher_id
            offering.assigned_teacher_id = teacher_id
            try:
                for c in clashes:
                    slot = c["slot"]
                    if any(k["slot_id"] == str(slot.id) for k in keep):
                        continue
                    times = await self.suggest_free(offering, slot.room, day_of_week=slot.day_of_week, exclude_slot_id=slot.id, limit=3)
                    keep.append({"slot_id": str(slot.id), "when": c["mine"], "from_date": str(start), "suggestions": times})
            finally:
                offering.assigned_teacher_id = was
        for c in clashes:
            c.pop("slot", None)
        msg = f"{who} already teaches " + "; and ".join(c["text"] for c in clashes) + "."
        msg += (" Free at this section's times: " + ", ".join(f["name"] for f in free[:3]) + "." if free
                else " No other teacher is free at all of this section's times.")
        moves = [k for k in keep if k["suggestions"]]
        if moves:
            msg += f" To keep {who}, move this section's {moves[0]['when']} class to " + moves[0]["suggestions"][0]["label"] + " (or another free time below)."
        else:
            msg += " Or first move this section's class to another time (its Timetable: Change)."
        raise BusinessRuleViolationError(msg, details={"clashes": clashes, "free_teachers": free, "keep_teacher": keep, "teacher_name": who})

    async def _teacher_clashes(self, offering: CourseOffering, teacher_id: uuid.UUID) -> list[dict]:
        """This section's weekly classes that `teacher_id` cannot take: they teach another class then."""
        from app.academics.combined import same_group

        out = []
        for slot in await self.slot_repo.list_for_offering(offering.id):
            for other_slot, other in await self._live_neighbours(offering, slot.day_of_week, slot.start_time, slot.end_time, slot.id):
                if other.id != offering.id and not same_group(offering, other) and other.assigned_teacher_id == teacher_id:
                    when = f"{slot.day_of_week.value.title()} {_hm(other_slot.start_time)}\u2013{_hm(other_slot.end_time)}"
                    mine = f"{slot.day_of_week.value.title()} {_hm(slot.start_time)}"
                    out.append({"when": when, "with": await self._what(other), "slot": slot, "mine": mine,
                                "text": f"{await self._what(other)} on {when}, the same time as this section's class"})
        return out

    async def student_clash(
        self, student_id: uuid.UUID, offering: CourseOffering, ignore_enrollment_id: uuid.UUID | None = None
    ) -> str | None:
        """A message if enrolling this student in `offering` would put them in
        two classes at the same time, else None."""
        my_slots = await self.slot_repo.list_for_offering(offering.id)
        if not my_slots:
            return None
        for enrollment in await EnrollmentRepository(self.session).list_for_student(student_id):
            if enrollment.status != EnrollmentStatus.ENROLLED or enrollment.id == ignore_enrollment_id:
                continue
            other = await self.offering_repo.get_by_id(enrollment.course_offering_id)
            if other is None or other.id == offering.id or not self._ranges_overlap(offering, other):
                continue
            for mine in my_slots:
                for theirs in await self.slot_repo.list_for_offering(other.id):
                    if mine.day_of_week == theirs.day_of_week and _times_overlap(
                        mine.start_time, mine.end_time, theirs.start_time, theirs.end_time
                    ):
                        other_course = await self.session.get(Course, other.course_id)
                        return (
                            f"Timetable clash: {mine.day_of_week.value} {mine.start_time}\u2013{mine.end_time} "
                            f"overlaps '{other_course.code if other_course else 'another course'}' which you are already enrolled in."
                        )
        return None

    async def _generate_sessions_for_slot(self, slot: TimetableSlot, offering: CourseOffering, from_date: date | None = None) -> int:
        """from_date: only classes from that day on (a slot added or changed in the middle of a term must not create classes
        in the past -- they never happened and would show up as 'attendance never taken')."""
        from app.calendar.service import student_holidays

        holidays = await student_holidays(self.session, offering.term_start_date, offering.term_end_date)   # from the academic calendar
        count = 0
        # A removed slot leaves its sessions behind (detached, cancelled), so
        # re-creating the same day/period must adopt them, not insert twins.
        from sqlalchemy import select

        existing = {
            row.session_date: row
            for row in (await self.session.execute(
                select(ClassSession).where(
                    ClassSession.course_offering_id == offering.id,
                    ClassSession.start_time == slot.start_time,
                    ClassSession.session_date >= offering.term_start_date,
                    ClassSession.session_date <= offering.term_end_date,
                )
            )).scalars().all()
        }
        current = max(offering.term_start_date, from_date) if from_date else offering.term_start_date
        while current <= offering.term_end_date:
            if DAY_OF_WEEK_BY_PYTHON_WEEKDAY[current.weekday()] == slot.day_of_week:
                off = holidays.get(current)
                prior = existing.get(current)
                if prior is not None:
                    if from_date is not None and prior.attendance_taken_at is not None:
                        pass                       # a class already held stays exactly as it was recorded
                    elif prior.timetable_slot_id is None:
                        prior.timetable_slot_id = slot.id
                        prior.end_time = slot.end_time
                        prior.room = slot.room
                        if not off and prior.status == ClassSessionStatus.CANCELLED \
                                and prior.cancelled_reason == "Timetable slot removed":
                            prior.status = ClassSessionStatus.SCHEDULED
                            prior.cancelled_reason = None
                        count += 1
                    current += timedelta(days=1)
                    continue
                await self.session_repo.create(
                    ClassSession(
                        course_offering_id=offering.id, timetable_slot_id=slot.id, session_date=current,
                        start_time=slot.start_time, end_time=slot.end_time, room=slot.room,
                        status=ClassSessionStatus.CANCELLED if off else ClassSessionStatus.SCHEDULED,
                        cancelled_reason=f"Holiday: {off}" if off else None,
                    )
                )
                count += 1
            current += timedelta(days=1)
        return count

    async def create_slot(
        self, *, course_offering_id: uuid.UUID, period_id: uuid.UUID, day_of_week: DayOfWeek,
        room: str, actor_id: uuid.UUID, starts_from: date | None = None, mirror: bool = True,
        check_warnings: bool = False, override_reason: str | None = None,
    ) -> tuple[TimetableSlot, int]:
        offering = await self.offering_repo.get_by_id(course_offering_id)
        if offering is None:
            raise ResourceNotFoundError("Course offering not found.")
        if offering.term_start_date is None or offering.term_end_date is None:
            raise BusinessRuleViolationError(
                "Set this offering's term start/end dates before creating a timetable slot."
            )
        if offering.term_start_date > offering.term_end_date:
            raise BusinessRuleViolationError("term_start_date must be before term_end_date.")

        if starts_from is not None and starts_from > offering.term_end_date:
            raise BusinessRuleViolationError("That date is after the end of the term.")

        period = await self.period_repo.get_by_id(period_id)
        if period is None:
            raise ResourceNotFoundError("Period not found.")
        if not period.holds_class:
            raise BusinessRuleViolationError(f"Period {period.period_number} is a {PERIOD_KINDS[period.kind].lower()}; no class can be placed in it.")
        if not period.applies_on(day_of_week):
            raise BusinessRuleViolationError(f"Period {period.period_number} is not used on {day_of_week.value.title()}.")
        start_time, end_time = period.start_time, period.end_time

        await self._check_conflicts(
            course_offering_id=course_offering_id, day_of_week=day_of_week,
            start_time=start_time, end_time=end_time, room=room,
        )
        if check_warnings:
            await self._warn_or_reason(offering, day_of_week, start_time, end_time, room, None, override_reason, actor_id)

        slot = TimetableSlot(
            course_offering_id=course_offering_id, period_id=period_id, day_of_week=day_of_week,
            start_time=start_time, end_time=end_time, room=room, created_by=actor_id,
        )
        await self.slot_repo.create(slot)
        self._day_memo.pop(day_of_week, None)
        generated_count = await self._generate_sessions_for_slot(slot, offering, starts_from)

        await self.audit.log(
            actor_user_id=actor_id, action="timetable_slot.created", entity_type="timetable_slot", entity_id=slot.id,
            after={
                "course_offering_id": str(course_offering_id), "period_number": period.period_number,
                "day_of_week": day_of_week.value, "start_time": str(start_time), "end_time": str(end_time),
                "room": room, "sessions_generated": generated_count,
                "starts_from": str(starts_from) if starts_from else None,
            },
        )
        if mirror and offering.combined_group_id is not None:          # a combined class: the same slot in every section
            from app.academics.combined import members

            for other in await members(self.session, offering):
                if other.id == offering.id:
                    continue
                if any(sl.day_of_week == day_of_week and sl.start_time == start_time for sl in await self.slot_repo.list_for_offering(other.id)):
                    continue
                await self.create_slot(course_offering_id=other.id, period_id=period_id, day_of_week=day_of_week, room=room,
                                       actor_id=actor_id, starts_from=starts_from, mirror=False)
        return slot, generated_count

    async def _combined_twins(self, slot: TimetableSlot) -> list[TimetableSlot]:
        """The same weekly slot in the other sections of a combined class."""
        from app.academics.combined import members

        offering = await self.offering_repo.get_by_id(slot.course_offering_id)
        if offering is None or offering.combined_group_id is None:
            return []
        out = []
        for other in await members(self.session, offering):
            if other.id == offering.id:
                continue
            out += [sl for sl in await self.slot_repo.list_for_offering(other.id)
                    if sl.day_of_week == slot.day_of_week and sl.start_time == slot.start_time and sl.end_time == slot.end_time]
        return out

    async def _find_placement(self, offering: CourseOffering, per_week: int, rooms: list[str], periods: list):
        """The greedy search shared by "auto-assign one course" and "auto-schedule the whole term".

        For each period in order: which weekdays are free of teacher / student clashes AND have at
        least one free room? The first period with enough such days wins, and the classes are spread
        across the week. Working out the people-clashes ONCE per (period, day) -- and only then
        looking at rooms -- keeps this fast even with hundreds of courses and dozens of rooms.
        Returns (period, {weekday: room}) or None."""
        weekdays = [DayOfWeek.MONDAY, DayOfWeek.TUESDAY, DayOfWeek.WEDNESDAY, DayOfWeek.THURSDAY, DayOfWeek.FRIDAY]
        teacher_busy_days: set[DayOfWeek] = set()
        if offering.assigned_teacher_id is not None:
            teacher_busy_days = {sl.day_of_week for sl in await self.slot_repo.list_for_teacher(offering.assigned_teacher_id)}
        for period in [p for p in periods if p.kind == "CLASS"]:      # never into a break, study or zero period
            usable: dict[DayOfWeek, list[str]] = {}
            for day in weekdays:
                if not period.applies_on(day):
                    continue
                neighbours = await self._live_neighbours(offering, day, period.start_time, period.end_time)
                when = f"{day.value.title()} {{}}\u2013{{}}"
                if await self._people_conflict(offering, neighbours, when) is not None:
                    continue
                taken = {sl.room for sl, _o in neighbours}
                free = [r for r in rooms if r not in taken]
                if free:
                    usable[day] = free
            if len(usable) < per_week:
                continue
            chosen = self._select_spread_days([d for d in weekdays if d in usable], per_week, teacher_busy_days)
            common = [r for r in rooms if all(r in usable[d] for d in chosen)]      # one room all week, if possible
            return period, {d: (common[0] if common else usable[d][0]) for d in chosen}
        return None

    async def _find_lab_placement(self, offering: CourseOffering, labs: int, rooms: list[str], periods: list, *, avoid: set):
        """Labs for the term tool: each lab is two back-to-back class periods (the second starting within 15 minutes of
        the first's end) on a weekday with no other class of this course, with the teacher and students free for both
        and one room free for both. Spread over the week where possible. Returns [(day, period1, period2, room)] or None."""
        weekdays = [DayOfWeek.MONDAY, DayOfWeek.TUESDAY, DayOfWeek.WEDNESDAY, DayOfWeek.THURSDAY, DayOfWeek.FRIDAY]
        cls = sorted([p for p in periods if p.kind == "CLASS"], key=lambda p: (p.start_time, p.period_number))

        def _m(t):
            return t.hour * 60 + t.minute

        out: list = []
        used = set(avoid)
        # days farthest from the theory days first, so a lab does not sit next to them when it need not
        order = sorted([d for d in weekdays if d not in used],
                       key=lambda d: -min([abs(weekdays.index(d) - weekdays.index(x)) for x in used] or [9]))
        for day in order:
            if len(out) == labs:
                break
            day_periods = [p for p in cls if p.applies_on(day)]
            for p1, p2 in zip(day_periods, day_periods[1:]):
                if not 0 <= _m(p2.start_time) - _m(p1.end_time) <= 15:
                    continue
                taken: set = set()
                ok = True
                for p in (p1, p2):
                    neighbours = await self._live_neighbours(offering, day, p.start_time, p.end_time)
                    if await self._people_conflict(offering, neighbours, f"{day.value.title()} {{}}\u2013{{}}") is not None:
                        ok = False
                        break
                    taken |= {sl.room for sl, _o in neighbours}
                if not ok:
                    continue
                free = [r for r in rooms if r not in taken]
                if free:
                    out.append((day, p1, p2, free[0]))
                    used.add(day)
                    break
        return out if len(out) == labs else None

    @silently                     # building a timetable in bulk: no message per class (app/notifications/changes.py)
    async def auto_assign(
        self, *, course_offering_id: uuid.UUID, sessions_per_week: int, room: str, actor_id: uuid.UUID, starts_from: date | None = None,
    ) -> tuple[list[TimetableSlot], int]:
        """A simple greedy auto-scheduler, not a full optimizer — see
        the conversation this was scoped in. Tries each defined Period
        in order (lowest period_number first); the first Period with
        at least `sessions_per_week` conflict-free weekdays (Mon-Fri)
        wins, and every session for this course lands on that SAME
        period (one consistent time, e.g. 'always 9am') rather than
        mixing periods across days. Among the conflict-free weekdays,
        picks the subset that spreads the sessions most evenly across
        the week (e.g. Mon/Wed/Fri over three days in a row) — see
        _select_spread_days for the actual tiebreak logic."""
        if sessions_per_week < 1 or sessions_per_week > 5:
            raise BusinessRuleViolationError("sessions_per_week must be between 1 and 5 (Monday through Friday).")

        offering = await self.offering_repo.get_by_id(course_offering_id)
        if offering is None:
            raise ResourceNotFoundError("Course offering not found.")
        if offering.term_start_date is None or offering.term_end_date is None:
            raise BusinessRuleViolationError(
                "Set this offering's term start/end dates before auto-assigning a timetable."
            )

        periods = await self.period_repo.list_all()
        if not periods:
            raise BusinessRuleViolationError("No periods have been defined yet — define at least one Period first.")

        placement = await self._find_placement(offering, sessions_per_week, [room], periods)
        if placement is None:
            raise BusinessRuleViolationError(
                f"Could not find {sessions_per_week} conflict-free weekday(s) in room '{room}' at any single "
                "period. Try a different room, add more periods, or reduce sessions per week."
            )
        chosen_period, day_rooms = placement
        chosen_days = list(day_rooms)

        created_slots = []
        total_sessions = 0
        for day in chosen_days:
            slot, count = await self.create_slot(
                course_offering_id=course_offering_id, period_id=chosen_period.id, day_of_week=day,
                room=day_rooms[day], actor_id=actor_id, starts_from=starts_from,
            )
            created_slots.append(slot)
            total_sessions += count

        await self.audit.log(
            actor_user_id=actor_id, action="timetable.auto_assigned", entity_type="course_offering",
            entity_id=course_offering_id,
            after={
                "period_number": chosen_period.period_number, "days": [d.value for d in chosen_days],
                "sessions_generated": total_sessions,
            },
        )
        return created_slots, total_sessions

    def _select_spread_days(
        self, available: list[DayOfWeek], n: int, teacher_busy_days: set[DayOfWeek],
    ) -> list[DayOfWeek]:
        """Picks n days out of `available` that spread as evenly as
        possible across the week — maximizes the smallest gap between
        consecutive chosen days, so a 3x/week course lands on
        Mon/Wed/Fri rather than three days running. Ties broken by
        preferring the combination that reuses more of the teacher's
        already-busy days, per the approved decision: course spacing
        is the priority, minimizing the teacher's distinct days worked
        is the tiebreak, not the other way around."""
        day_order = [DayOfWeek.MONDAY, DayOfWeek.TUESDAY, DayOfWeek.WEDNESDAY, DayOfWeek.THURSDAY, DayOfWeek.FRIDAY]
        if n >= len(available):
            return list(available)

        indices = sorted(day_order.index(d) for d in available)
        best_combo = None
        best_score = None
        for combo in itertools.combinations(indices, n):
            min_gap = min((combo[i + 1] - combo[i] for i in range(len(combo) - 1)), default=0)
            teacher_overlap = len({day_order[i] for i in combo} & teacher_busy_days)
            score = (min_gap, teacher_overlap)
            if best_score is None or score > best_score:
                best_score = score
                best_combo = combo

        return [day_order[i] for i in best_combo]

    async def list_slots(self, course_offering_id: uuid.UUID) -> list[TimetableSlot]:
        return await self.slot_repo.list_for_offering(course_offering_id)

    async def delete_slot(self, slot_id: uuid.UUID, *, actor_id: uuid.UUID, mirror: bool = True) -> int:
        """Cancels this slot's not-yet-occurred SCHEDULED sessions
        (today or later), then deletes the slot itself — past sessions,
        and their attendance/content history, are untouched (ON DELETE
        SET NULL just detaches their timetable_slot_id)."""
        slot = await self.slot_repo.get_by_id(slot_id)
        if slot is None:
            raise ResourceNotFoundError("Timetable slot not found.")
        if mirror:
            for twin in await self._combined_twins(slot):
                await self.delete_slot(twin.id, actor_id=actor_id, mirror=False)

        today = institute_today()
        future_sessions = await self.session_repo.list_scheduled_from_slot_on_or_after(slot_id, today)
        for class_session in future_sessions:
            class_session.status = ClassSessionStatus.CANCELLED
            class_session.cancelled_reason = "Timetable slot removed"

        # FUTURE sessions that never had any attendance, content, resources or correction requests are just empty
        # calendar rows: remove them. Past ones stay (audit ACAD-01): a past class with no attendance is a gap that must
        # still be marked or cancelled, and deleting it would hide the gap and change everyone's attendance %.
        from sqlalchemy import text

        await self.session.execute(
            text(
                "DELETE FROM class_sessions cs WHERE cs.timetable_slot_id = :slot AND cs.session_date >= :today "
                "AND cs.attendance_taken_at IS NULL AND cs.content_locked_at IS NULL "
                "AND cs.topic_completed = false AND cs.title IS NULL AND cs.description IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM attendance_records a WHERE a.class_session_id = cs.id) "
                "AND NOT EXISTS (SELECT 1 FROM attendance_correction_requests r WHERE r.class_session_id = cs.id) "
                "AND NOT EXISTS (SELECT 1 FROM class_session_resources x WHERE x.class_session_id = cs.id) "
                "AND NOT EXISTS (SELECT 1 FROM class_covers c WHERE c.class_session_id = cs.id)"
            ),
            {"slot": slot_id, "today": today},
        )

        # Detach ALL of this slot's sessions (past ones keep their
        # attendance/content history, just no longer point at a slot that
        # is about to stop existing). Explicit rather than relying only on
        # the FK's ON DELETE SET NULL so ORM-cached rows stay consistent.
        from sqlalchemy import update

        await self.session.execute(
            update(ClassSession)
            .where(ClassSession.timetable_slot_id == slot_id)
            .values(timetable_slot_id=None)
            .execution_options(synchronize_session="fetch")
        )
        self._day_memo.pop(slot.day_of_week, None)
        await self.slot_repo.delete(slot)
        await self.audit.log(
            actor_user_id=actor_id, action="timetable_slot.deleted", entity_type="timetable_slot", entity_id=slot_id,
            after={"future_sessions_cancelled": len(future_sessions), "course_offering_id": str(slot.course_offering_id),
                   "day_of_week": slot.day_of_week.value, "start_time": str(slot.start_time), "end_time": str(slot.end_time), "room": slot.room},
        )
        return len(future_sessions)

    # ------------------------------------------------------------------ changing a slot in the middle of a term
    _KEEP_SQL = ("(cs.attendance_taken_at IS NOT NULL OR cs.content_locked_at IS NOT NULL OR cs.topic_completed = true "
                 "OR cs.title IS NOT NULL OR cs.description IS NOT NULL "
                 "OR EXISTS (SELECT 1 FROM attendance_records a WHERE a.class_session_id = cs.id) "
                 "OR EXISTS (SELECT 1 FROM attendance_correction_requests r WHERE r.class_session_id = cs.id) "
                 "OR EXISTS (SELECT 1 FROM class_session_resources x WHERE x.class_session_id = cs.id) "
                 "OR EXISTS (SELECT 1 FROM class_covers c WHERE c.class_session_id = cs.id))")

    async def change_preview(self, slot_id: uuid.UUID, *, from_date: date) -> dict:
        """What changing (or removing) this slot from a date would do -- nothing is changed. Classes before the date, and
        every attendance mark ever taken, stay exactly as they are; students' attendance % only counts classes whose
        attendance was taken, so it does not move."""
        from sqlalchemy import text

        slot = await self.slot_repo.get_by_id(slot_id)
        if slot is None:
            raise ResourceNotFoundError("Timetable slot not found.")
        offering = await self.offering_repo.get_by_id(slot.course_offering_id)
        row = (await self.session.execute(text(
            "SELECT "
            " count(*) FILTER (WHERE cs.session_date < :d) AS before_total,"
            " count(*) FILTER (WHERE cs.session_date < :d AND cs.attendance_taken_at IS NOT NULL) AS before_taken,"
            " count(*) FILTER (WHERE cs.session_date < :d AND cs.attendance_taken_at IS NULL AND cs.status = 'SCHEDULED') AS before_untaken,"
            " count(*) FILTER (WHERE cs.session_date >= :d AND cs.status = 'SCHEDULED') AS after_total,"
            f" count(*) FILTER (WHERE cs.session_date >= :d AND cs.status = 'SCHEDULED' AND {self._KEEP_SQL}) AS after_with_work,"
            " (SELECT count(*) FROM attendance_records a JOIN class_sessions s2 ON s2.id = a.class_session_id WHERE s2.timetable_slot_id = :slot) AS marks"
            " FROM class_sessions cs WHERE cs.timetable_slot_id = :slot"), {"slot": slot_id, "d": from_date})).mappings().one()
        return {
            "slot_id": slot.id, "from_date": from_date, "term_start_date": offering.term_start_date if offering else None,
            "term_end_date": offering.term_end_date if offering else None,
            "classes_before": row["before_total"], "classes_before_taken": row["before_taken"], "classes_before_not_taken": row["before_untaken"],
            "classes_from_date": row["after_total"], "classes_from_date_with_work": row["after_with_work"],
            "attendance_marks_kept": row["marks"],
            "explanation": (
                f"Classes before {from_date:%d %b %Y} stay exactly as they are, with all their attendance. "
                f"From {from_date:%d %b %Y}: {row['after_total']} upcoming class(es) of this slot are taken off the timetable"
                + (f" ({row['after_with_work']} already have a topic, files or marks, so they are kept as cancelled, not deleted)" if row["after_with_work"] else "")
                + ". Students' attendance % does not change: it only counts classes whose attendance was taken."),
        }

    async def change_slot(
        self, slot_id: uuid.UUID, *, from_date: date, day_of_week: DayOfWeek, period_id: uuid.UUID, room: str, actor_id: uuid.UUID,
        mirror: bool = True, check_warnings: bool = False, override_reason: str | None = None,
    ) -> dict:
        """Move a recurring slot (day, period or room) from a date on. Classes before the date are never touched; this slot's
        upcoming classes are taken off (deleted if empty, cancelled if they already have a topic / files / marks) and the
        new pattern's classes are created from the date to the end of the term. All in one transaction: if the new time
        clashes with anything, nothing changes."""
        from sqlalchemy import text, update

        slot = await self.slot_repo.get_by_id(slot_id)
        if slot is None:
            raise ResourceNotFoundError("Timetable slot not found.")
        twins = await self._combined_twins(slot) if mirror else []
        offering = await self.offering_repo.get_by_id(slot.course_offering_id)
        today = institute_today()
        if from_date < today:
            raise BusinessRuleViolationError("A change can start today or later. Classes that already happened cannot be moved.")
        if offering.term_end_date is None or from_date > offering.term_end_date:
            raise BusinessRuleViolationError("That date is after the end of the term.")
        period = await self.period_repo.get_by_id(period_id)
        if period is None:
            raise ResourceNotFoundError("Period not found.")
        room = (room or "").strip()
        if not room:
            raise BusinessRuleViolationError("Enter the room.")
        if (day_of_week, period.start_time, period.end_time, room) == (slot.day_of_week, slot.start_time, slot.end_time, slot.room):
            raise BusinessRuleViolationError("Nothing would change: pick a different day, period or room.")
        await self._check_conflicts(course_offering_id=offering.id, day_of_week=day_of_week, start_time=period.start_time,
                                    end_time=period.end_time, room=room, exclude_slot_id=slot.id)
        if check_warnings:
            await self._warn_or_reason(offering, day_of_week, period.start_time, period.end_time, room, slot.id, override_reason, actor_id)
        before = {"day_of_week": slot.day_of_week.value, "start_time": str(slot.start_time), "end_time": str(slot.end_time), "room": slot.room}
        params = {"slot": slot_id, "d": from_date}
        kept = (await self.session.execute(text(
            "UPDATE class_sessions cs SET status = 'CANCELLED', cancelled_reason = 'Timetable slot removed' "
            f"WHERE cs.timetable_slot_id = :slot AND cs.session_date >= :d AND cs.status = 'SCHEDULED' AND cs.attendance_taken_at IS NULL AND {self._KEEP_SQL}"),
            params)).rowcount
        removed = (await self.session.execute(text(
            f"DELETE FROM class_sessions cs WHERE cs.timetable_slot_id = :slot AND cs.session_date >= :d AND NOT {self._KEEP_SQL}"), params)).rowcount
        await self.session.execute(update(ClassSession).where(ClassSession.timetable_slot_id == slot_id).values(timetable_slot_id=None)
                                   .execution_options(synchronize_session="fetch"))
        self._day_memo.pop(slot.day_of_week, None)
        self._day_memo.pop(day_of_week, None)
        await self.slot_repo.delete(slot)
        new = TimetableSlot(course_offering_id=offering.id, period_id=period.id, day_of_week=day_of_week, start_time=period.start_time,
                            end_time=period.end_time, room=room, created_by=actor_id)
        await self.slot_repo.create(new)
        created = await self._generate_sessions_for_slot(new, offering, from_date)
        after = {"day_of_week": day_of_week.value, "start_time": str(period.start_time), "end_time": str(period.end_time), "room": room}
        await self.audit.log(actor_user_id=actor_id, action="timetable_slot.changed", entity_type="timetable_slot", entity_id=new.id, before=before,
                             after={**after, "from_date": str(from_date), "old_slot_id": str(slot_id), "upcoming_removed": removed,
                                    "upcoming_kept_cancelled": kept, "sessions_generated": created})
        for twin in twins:                                           # the other sections of a combined class move too
            await self.change_slot(twin.id, from_date=from_date, day_of_week=day_of_week, period_id=period_id, room=room,
                                   actor_id=actor_id, mirror=False)
        return {"slot": new, "from_date": from_date, "removed": removed, "kept_cancelled": kept, "sessions_generated": created}


class ClassSessionService:
    """The generated, dated occurrence — what attendance attaches to,
    and where per-session content (topic/description/uploaded
    notes-slides) lives. See ClassSession's own docstring."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.session_repo = ClassSessionRepository(session)
        self.resource_repo = ClassSessionResourceRepository(session)
        self.offering_repo = CourseOfferingRepository(session)
        self.audit = AuditService(session)

    async def get(self, class_session_id: uuid.UUID) -> ClassSession:
        class_session = await self.session_repo.get_by_id(class_session_id)
        if class_session is None:
            raise ResourceNotFoundError("Class session not found.")
        return class_session

    async def list_for_offering(self, course_offering_id: uuid.UUID) -> list[ClassSession]:
        return await self.session_repo.list_for_offering(course_offering_id)

    async def update(
        self, class_session_id: uuid.UUID, *, session_date: date | None = None, start_time: time | None = None,
        end_time: time | None = None, room: str | None = None, title: str | None = ..., description: str | None = ...,
        actor_id: uuid.UUID,
    ) -> ClassSession:
        """Per-session override — edits THIS one occurrence only. Never
        touches the generating TimetableSlot or any other session it
        produced (e.g. moving one class to a different room for a
        one-off reason doesn't move every future occurrence)."""
        class_session = await self.get(class_session_id)
        if class_session.status == ClassSessionStatus.CANCELLED:
            raise BusinessRuleViolationError("Cannot edit a cancelled session.")
        before = {
            "session_date": str(class_session.session_date), "start_time": str(class_session.start_time),
            "end_time": str(class_session.end_time), "room": class_session.room,
        }

        if session_date is not None:
            class_session.session_date = session_date
        if start_time is not None:
            class_session.start_time = start_time
        if end_time is not None:
            class_session.end_time = end_time
        if class_session.start_time >= class_session.end_time:
            raise BusinessRuleViolationError("start_time must be before end_time.")
        if room is not None:
            class_session.room = room
        if title is not ...:
            class_session.title = title
        if description is not ...:
            class_session.description = description

        await self.audit.log(
            actor_user_id=actor_id, action="class_session.updated", entity_type="class_session",
            entity_id=class_session.id, before=before,
            after={
                "session_date": str(class_session.session_date), "start_time": str(class_session.start_time),
                "end_time": str(class_session.end_time), "room": class_session.room,
            },
        )
        return class_session

    async def cancel(self, class_session_id: uuid.UUID, *, reason: str, actor_id: uuid.UUID) -> ClassSession:
        class_session = await self.get(class_session_id)
        if class_session.status == ClassSessionStatus.CANCELLED:
            raise BusinessRuleViolationError("This session is already cancelled.")
        class_session.status = ClassSessionStatus.CANCELLED
        class_session.cancelled_reason = reason
        await self.audit.log(
            actor_user_id=actor_id, action="class_session.cancelled", entity_type="class_session",
            entity_id=class_session.id, after={"reason": reason},
        )
        return class_session

    async def set_titles(
        self, offering_id: uuid.UUID, items: list[tuple[uuid.UUID, str | None]], *, actor_id: uuid.UUID,
        skip_locked: bool = False,
    ) -> tuple[int, int]:
        """Save the topic of many sessions of ONE offering at once (a course
        plan). Every session must belong to this offering; cancelled sessions
        are skipped, and -- for a teacher (skip_locked) -- so are classes the
        admin has locked. Returns (updated, skipped_because_locked)."""
        updated = skipped_locked = 0
        for session_id, title in items:
            class_session = await self.get(session_id)
            if class_session.course_offering_id != offering_id:
                raise BusinessRuleViolationError("One of the sessions does not belong to this course offering.")
            if class_session.status == ClassSessionStatus.CANCELLED:
                continue
            if skip_locked and class_session.content_locked_at is not None:
                skipped_locked += 1
                continue
            cleaned = (title or "").strip() or None
            if class_session.title != cleaned:
                class_session.title = cleaned
                updated += 1
        await self.audit.log(
            actor_user_id=actor_id, action="class_session.lecture_plan_saved", entity_type="course_offering",
            entity_id=offering_id, metadata={"sessions_updated": updated, "skipped_locked": skipped_locked},
        )
        return updated, skipped_locked

    async def set_content_lock(self, class_session_id: uuid.UUID, *, locked: bool, actor_id: uuid.UUID) -> ClassSession:
        """Lock or unlock ONE class's content (admin)."""
        class_session = await self.get(class_session_id)
        class_session.content_locked_at = datetime.now(timezone.utc) if locked else None
        await self.audit.log(
            actor_user_id=actor_id, action="class_session.content_locked" if locked else "class_session.content_unlocked",
            entity_type="class_session", entity_id=class_session_id,
        )
        return class_session

    async def cancel_day(
        self, session_date: date, *, reason: str, term_label: str | None, actor_id: uuid.UUID
    ) -> dict:
        """Public holiday / strike / weather: cancel EVERY still-scheduled
        class on this date in one action instead of one by one. Classes whose
        attendance has already been taken are left alone (cancel those
        individually if truly needed) and reported back."""
        stmt = (
            select(ClassSession)
            .join(CourseOffering, ClassSession.course_offering_id == CourseOffering.id)
            .where(ClassSession.session_date == session_date, ClassSession.status == ClassSessionStatus.SCHEDULED)
        )
        if term_label:
            stmt = stmt.where(
                CourseOffering.term_label == await CourseOfferingRepository(self.session).canonical_term_label(term_label)
            )
        cancelled = skipped = 0
        for class_session in (await self.session.execute(stmt)).scalars().all():
            if class_session.attendance_taken_at is not None:
                skipped += 1
                continue
            class_session.status = ClassSessionStatus.CANCELLED
            class_session.cancelled_reason = reason
            cancelled += 1
        await self.audit.log(
            actor_user_id=actor_id, action="class_session.day_cancelled", entity_type="class_session", entity_id=None,
            metadata={"date": str(session_date), "reason": reason, "cancelled": cancelled,
                      "skipped_attendance_taken": skipped, "term": term_label},
        )
        return {"date": str(session_date), "cancelled": cancelled, "skipped_attendance_already_taken": skipped}

    async def add_file_resource(
        self, class_session_id: uuid.UUID, *, resource_type: LectureResourceType, content: bytes,
        original_filename: str, content_type: str, actor_id: uuid.UUID,
    ) -> ClassSessionResource:
        class_session = await self.get(class_session_id)
        try:
            storage_key, safe_name = save_uploaded_file(
                category="class-session-resources", entity_id=class_session.id, content=content,
                original_filename=original_filename, content_type=content_type,
                allowed_content_types=ALLOWED_PDF_CONTENT_TYPES, max_bytes=MAX_CERTIFICATE_PDF_BYTES,
            )
        except ValueError as exc:
            raise BusinessRuleViolationError(str(exc)) from exc

        resource = ClassSessionResource(
            class_session_id=class_session_id, resource_type=resource_type,
            storage_key=storage_key, original_name=safe_name,
        )
        await self.resource_repo.create(resource)
        await self.audit.log(
            actor_user_id=actor_id, action="class_session_resource.uploaded",
            entity_type="class_session_resource", entity_id=resource.id,
        )
        return resource

    async def add_link_resource(
        self, class_session_id: uuid.UUID, *, resource_type: LectureResourceType, external_url: str,
        title: str, actor_id: uuid.UUID,
    ) -> ClassSessionResource:
        """A link (Slides, a video, any external URL) instead of an
        uploaded file — same list, same resource_type categorization,
        just no file behind it. See ClassSessionResource's own
        docstring for why exactly one of storage_key/external_url is
        ever set."""
        await self.get(class_session_id)  # 404s if the session doesn't exist
        if not (external_url.startswith("http://") or external_url.startswith("https://")):
            raise BusinessRuleViolationError("Link must start with http:// or https://.")

        resource = ClassSessionResource(
            class_session_id=class_session_id, resource_type=resource_type,
            external_url=external_url, original_name=title.strip(),
        )
        await self.resource_repo.create(resource)
        await self.audit.log(
            actor_user_id=actor_id, action="class_session_resource.link_added",
            entity_type="class_session_resource", entity_id=resource.id,
        )
        return resource

    async def get_resource(self, resource_id: uuid.UUID) -> ClassSessionResource:
        resource = await self.resource_repo.get_by_id(resource_id)
        if resource is None:
            raise ResourceNotFoundError("Resource not found.")
        return resource

    async def remove_resource(self, resource_id: uuid.UUID, *, actor_id: uuid.UUID) -> None:
        resource = await self.get_resource(resource_id)
        delete_file(resource.storage_key)
        await self.resource_repo.delete(resource)
        await self.audit.log(
            actor_user_id=actor_id, action="class_session_resource.removed",
            entity_type="class_session_resource", entity_id=resource_id,
        )

    async def list_resources(self, class_session_id: uuid.UUID) -> list[ClassSessionResource]:
        return await self.resource_repo.list_for_session(class_session_id)


class CourseProgressService:
    """How far along an offering actually is versus where it should be
    by now — 'on time, delayed, or missing classes', per the approved
    request. Deliberately keyed off topic_completed (a real signal the
    teacher set), not attendance-taken, since a class can have
    attendance marked without the topic being finished, or vice versa."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.session_repo = ClassSessionRepository(session)

    async def compute_for_offering(self, course_offering_id: uuid.UUID) -> dict:
        sessions = await self.session_repo.list_for_offering(course_offering_id)
        scheduled = [s for s in sessions if s.status == ClassSessionStatus.SCHEDULED]
        today = institute_today()  # institute-local -- see AttendanceService.mark_session's own note on why
        due = [s for s in scheduled if s.session_date <= today]
        completed_count = sum(1 for s in due if s.topic_completed)
        missing_count = len(due) - completed_count

        if not due:
            status = "NOT_STARTED"
        elif missing_count == 0:
            status = "ON_TRACK"
        elif completed_count / len(due) >= 0.8:
            status = "SLIGHTLY_DELAYED"
        else:
            status = "DELAYED"

        return {
            "course_offering_id": course_offering_id,
            "total_sessions": len(scheduled),
            "sessions_due": len(due),
            "sessions_completed": completed_count,
            "sessions_missing": missing_count,
            "completion_percentage": 100.0 if not due else round(completed_count / len(due) * 100, 2),
            "status": status,
        }

class AllocationService:
    """The registrar's 'is this term ready?' view. For one term it lists every
    section with what is still missing (teacher, timetable, dates), each
    teacher's weekly load, and curriculum courses that have NO offering at all
    even though students are sitting in that program/semester."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.offering_repo = CourseOfferingRepository(session)
        self.slot_repo = TimetableSlotRepository(session)

    @staticmethod
    def _hours(slot: TimetableSlot) -> float:
        start = datetime.combine(date.min, slot.start_time)
        end = datetime.combine(date.min, slot.end_time)
        return max((end - start).total_seconds() / 3600.0, 0.0)

    async def overview(self, term_label: str) -> dict:
        term_label = await self.offering_repo.canonical_term_label(term_label)
        offerings = await self.offering_repo.list_by_term(term_label)
        rows, teacher_load = [], {}
        covered_course_ids = set()
        from sqlalchemy import or_

        from app.academics.batch import enrolled_counts, load_by_ids

        # Everything the loop needs, fetched together (one query each) instead of several per section.
        offering_ids = [o.id for o in offerings]
        courses = await load_by_ids(self.session, Course, [o.course_id for o in offerings])
        teachers = await load_by_ids(self.session, Employee, [o.assigned_teacher_id for o in offerings])
        enrolled_by_offering = await enrolled_counts(self.session, offering_ids)
        slots_by_offering: dict = {}
        no_topic_by_offering: dict = {}
        if offering_ids:
            for sl in (await self.session.execute(select(TimetableSlot).where(TimetableSlot.course_offering_id.in_(offering_ids)))).scalars():
                slots_by_offering.setdefault(sl.course_offering_id, []).append(sl)
            today = institute_today()
            horizon = today + timedelta(days=14)
            no_topic_by_offering = {
                oid: n for oid, n in (await self.session.execute(
                    select(ClassSession.course_offering_id, func.count()).where(
                        ClassSession.course_offering_id.in_(offering_ids),
                        ClassSession.status == ClassSessionStatus.SCHEDULED,
                        ClassSession.session_date >= today, ClassSession.session_date <= horizon,
                        or_(ClassSession.title.is_(None), func.trim(ClassSession.title) == ""),
                    ).group_by(ClassSession.course_offering_id)
                )).all()
            }
        for o in offerings:
            covered_course_ids.add(o.course_id)
            course = courses.get(o.course_id)
            teacher = teachers.get(o.assigned_teacher_id) if o.assigned_teacher_id else None
            slots = slots_by_offering.get(o.id, [])
            enrolled = enrolled_by_offering.get(o.id, 0)
            weekly_hours = round(sum(self._hours(sl) for sl in slots), 2)
            issues = []
            if teacher is None:
                issues.append("NO_TEACHER")
            if not slots:
                issues.append("NO_TIMETABLE")
            if o.term_start_date is None or o.term_end_date is None:
                issues.append("NO_TERM_DATES")
            if o.capacity is not None and enrolled > o.capacity:
                issues.append("OVER_CAPACITY")
            upcoming_no_topic = no_topic_by_offering.get(o.id, 0)
            if upcoming_no_topic:
                issues.append("TOPICS_MISSING")
            if enrolled == 0:
                issues.append("NO_STUDENTS")
            if teacher is not None:
                load = teacher_load.setdefault(
                    teacher.id, {"teacher_id": str(teacher.id), "teacher_name": f"{teacher.first_name} {teacher.last_name}",
                                 "sections": 0, "weekly_hours": 0.0}
                )
                load["sections"] += 1
                load["weekly_hours"] = round(load["weekly_hours"] + weekly_hours, 2)
            rows.append({
                "offering_id": str(o.id), "course_code": course.code if course else "?",
                "course_title": course.title if course else "?", "section_label": o.section_label,
                "teacher_name": f"{teacher.first_name} {teacher.last_name}" if teacher else None,
                "enrolled": enrolled, "capacity": o.capacity, "slots": len(slots), "weekly_hours": weekly_hours,
                "topics_missing_next_14_days": upcoming_no_topic,
                "is_open_for_enrollment": o.is_open_for_enrollment, "issues": issues,
            })

        # Curriculum courses nobody has opened this term, for cohorts that exist.
        gaps = []
        program_students = {}
        for program_id, semester, count in (
            await self.session.execute(
                select(Student.program_id, Student.current_semester, func.count())
                .where(Student.status == StudentStatus.ACTIVE, Student.program_id.is_not(None), Student.current_semester.is_not(None))
                .group_by(Student.program_id, Student.current_semester)
            )
        ).all():
            program_students[(program_id, semester)] = count
        for (program_id, semester), count in program_students.items():
            program = await self.session.get(Program, program_id)
            for link in await CourseProgramRepository(self.session).list_for_program(program_id):
                if link.semester_number != semester or link.course_id in covered_course_ids:
                    continue
                course = await self.session.get(Course, link.course_id)
                if course is not None and course.is_active:
                    gaps.append({
                        "program_code": program.code if program else "?", "semester": semester,
                        "course_code": course.code, "course_title": course.title, "students_waiting": count,
                    })

        with_issues = sum(1 for r in rows if any(i != "NO_STUDENTS" for i in r["issues"]))
        return {
            "term_label": term_label, "sections": rows, "teacher_loads": sorted(teacher_load.values(), key=lambda t: t["teacher_name"]),
            "courses_without_offering": gaps,
            "summary": {"sections": len(rows), "sections_with_problems": with_issues, "uncovered_courses": len(gaps)},
        }