from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.service import AuditService
from app.core.exceptions import BusinessRuleViolationError, DuplicateResourceError, ResourceNotFoundError
from app.programs.models import Program
from app.programs.repository import ProgramRepository
from app.programs.schemas import ProgramCreate, ProgramUpdate


class ProgramService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = ProgramRepository(session)
        self.audit = AuditService(session)

    async def create_program(self, data: ProgramCreate, *, actor_id: uuid.UUID) -> Program:
        if await self.repo.get_by_code(data.code):
            raise DuplicateResourceError(f"Program code '{data.code}' already exists.")
        if await self.repo.get_by_normalized_name(data.name):
            raise DuplicateResourceError(f"Program name '{data.name}' already exists.")

        program = Program(
            code=data.code.strip().upper(),
            name=data.name.strip(),
            duration_years=data.duration_years,
            total_semesters=data.total_semesters,
            max_credit_hours_per_semester=data.max_credit_hours_per_semester,
        )
        await self.repo.create(program)
        await self.audit.log(
            actor_user_id=actor_id,
            action="program.created",
            entity_type="program",
            entity_id=program.id,
            after={"code": program.code, "name": program.name},
        )
        return program

    async def get_program(self, program_id: uuid.UUID) -> Program:
        program = await self.repo.get_by_id(program_id)
        if program is None:
            raise ResourceNotFoundError("Program not found.")
        return program

    async def list_programs(self, *, active_only: bool = False) -> list[Program]:
        return await self.repo.list_all(active_only=active_only)

    async def update_program(
        self, program_id: uuid.UUID, data: ProgramUpdate, *, actor_id: uuid.UUID
    ) -> Program:
        program = await self.get_program(program_id)
        before = {
            "name": program.name,
            "duration_years": program.duration_years,
            "total_semesters": program.total_semesters,
            "is_active": program.is_active,
            "max_credit_hours_per_semester": program.max_credit_hours_per_semester,
        }
        if data.name is not None:
            if any(o.id != program.id for o in await self.repo.get_by_normalized_name(data.name)):
                raise DuplicateResourceError(f"Another program is already called '{data.name.strip()}'.")
            program.name = data.name.strip()
        if data.duration_years is not None:
            program.duration_years = data.duration_years
        if data.total_semesters is not None and data.total_semesters < program.total_semesters:
            # fewer semesters must still hold the curriculum and every student's current semester
            from sqlalchemy import func, select

            from app.academics.models import CourseProgram
            from app.students.models import Student, StudentStatus

            top_course = (await self.session.execute(select(func.max(CourseProgram.semester_number)).where(
                CourseProgram.program_id == program.id))).scalar_one() or 0
            top_student = (await self.session.execute(select(func.max(Student.current_semester)).where(
                Student.program_id == program.id, Student.status.in_((StudentStatus.ACTIVE, StudentStatus.SUSPENDED))))).scalar_one() or 0
            if data.total_semesters < max(top_course, top_student):
                why = (f"its curriculum has courses in semester {top_course}" if top_course >= top_student
                       else f"students are in semester {top_student}")
                raise BusinessRuleViolationError(f"{program.code} cannot have only {data.total_semesters} semesters: {why}. "
                                                 "Move those courses (or students) first.")
        if data.total_semesters is not None:
            program.total_semesters = data.total_semesters
        if data.is_active is not None:
            program.is_active = data.is_active
        if data.max_credit_hours_per_semester is not None:
            program.max_credit_hours_per_semester = data.max_credit_hours_per_semester
        if data.intake_limit is not None:
            program.intake_limit = data.intake_limit or None
        if data.degree_awarded_by is not None:
            program.degree_awarded_by = " ".join(data.degree_awarded_by.split()) or None

        await self.audit.log(
            actor_user_id=actor_id,
            action="program.updated",
            entity_type="program",
            entity_id=program.id,
            before=before,
            after={
                "name": program.name,
                "duration_years": program.duration_years,
                "total_semesters": program.total_semesters,
                "is_active": program.is_active,
                "max_credit_hours_per_semester": program.max_credit_hours_per_semester,
                "intake_limit": program.intake_limit,
                "degree_awarded_by": program.degree_awarded_by,
            },
        )
        return program