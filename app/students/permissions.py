"""Resource-scope checks for the students domain (Section 20).

RBAC (`require_permission`) only proves the user's role CAN view/edit
students in general. It says nothing about WHICH student. That's decided
here, using the caller's identity against the specific record.
"""
from __future__ import annotations

from app.auth.permissions import Permissions, Roles
from app.auth.schemas import CurrentUser
from app.core.exceptions import AuthorizationError
from app.students.models import Student


def assert_can_view_student(current_user: CurrentUser, student: Student) -> None:
    # The offices (Administrator, Accounts, Principal, HOD, Exam Controller by default, or anyone given "See any
    # student's record" on Access control) look any student up; editing still needs student.update.
    if Permissions.STUDENT_LOOKUP in current_user.permissions or Roles.ADMIN in current_user.roles:
        return
    if Roles.STUDENT in current_user.roles:
        if student.user_id != current_user.id:
            raise AuthorizationError("You may only view your own student record.")
        return
    if Roles.TEACHER in current_user.roles:
        # Full section-scoping lands with the academics/course_sections module
        # (Phase B). Until then, teachers get no student-detail access beyond
        # what's explicitly wired through an assigned-section endpoint.
        raise AuthorizationError("Teacher access to student records is scoped by course section.")
    raise AuthorizationError("You do not have access to this student record.")

async def assert_student_in_scope(db, current_user: CurrentUser, student: Student) -> None:
    """Someone limited to some programs (Access control -> People) only opens their programs' students. A student
    opening their own record is never limited."""
    if student.user_id is not None and str(student.user_id) == str(current_user.id):
        return
    from app.access.scope import allows_student_program, get_scope

    if not allows_student_program(await get_scope(db, current_user), student.program_id):
        raise AuthorizationError("This student is outside the programs you are limited to.")


async def assert_student_id_in_scope(db, current_user: CurrentUser, student_id) -> None:
    """The same limit for actions on one student (edit, status, password reset, admission slip, photo, certificates):
    someone limited to some programs acts only on their programs' students. Not found -> the usual 404 from the action."""
    from app.students.models import Student

    student = await db.get(Student, student_id)
    if student is not None:
        await assert_student_in_scope(db, current_user, student)


async def assert_program_in_scope(db, current_user: CurrentUser, program_id) -> None:
    """A bulk action over a program (or every program, program_id None) by someone limited to some programs."""
    from app.access.scope import get_scope

    scope = await get_scope(db, current_user)
    if scope is None or not scope.programs:
        return
    if program_id is None or program_id not in scope.programs:
        raise AuthorizationError("Choose one of the programs you are limited to.")


async def assert_fee_payer_in_scope(db, current_user: CurrentUser, *, assignment_id=None, challan_id=None) -> None:
    """Money actions on one fee (payment, challan marked paid, refund): someone limited to some programs acts only on
    their programs' students. Staff fees and unknown ids fall through to the action's own checks."""
    from app.fees.models import FeeAssignment, PayerType

    if challan_id is not None:
        from app.fees.payment_models import PaymentChallan

        ch = await db.get(PaymentChallan, challan_id)
        assignment_id = ch.fee_assignment_id if ch is not None else None
    a = await db.get(FeeAssignment, assignment_id) if assignment_id is not None else None
    if a is not None and a.payer_type == PayerType.STUDENT:
        await assert_student_id_in_scope(db, current_user, a.payer_id)
