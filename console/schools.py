"""School portals (school_vist) in the owner console. A school is told apart by its status reply ("kind": "school") and
kept as institutes.kind = 'school'. Schools have their own page (Schools), their own plans built from the school
modules below, and only the controls school_vist has: licence, plan and modules; administrators' password and two-step
reset; backups (back up now, restore test); billing (kept here in the console). The LMS-only controls stay hidden for a
school until school_vist has them.

The modules must match school_vist's own list (app/console/router.py CATALOG in the school_vist repository)."""
from __future__ import annotations

LMS, SCHOOL = "lms", "school"
KINDS = (LMS, SCHOOL)

MODULES: dict[str, dict] = {
    "setup": {"label": "School setup", "about": "Campuses, sessions, classes, groups, subjects and sections."},
    "admissions": {"label": "Admissions", "about": "Admission form, entry test, interview, Class 11 merit list."},
    "students": {"label": "Students and families", "about": "Student records, families and siblings, leaving certificates."},
    "fees": {"label": "Fees", "about": "Monthly family vouchers, discounts, fines, counter and bank challan payments."},
    "attendance": {"label": "Attendance", "about": "Roll call, absent SMS, leave, staff attendance."},
    "timetable": {"label": "Timetable and diary", "about": "Timetable, substitutes, diary and homework."},
    "exams": {"label": "Exams and results", "about": "Marks, report cards, promotion, board and Cambridge results."},
    "payroll": {"label": "Staff and payroll", "about": "Staff records, leave, salaries and payslips."},
    "messages": {"label": "Communication", "about": "SMS and WhatsApp to parents, announcements, PTM."},
    "reports": {"label": "Reports", "about": "The principal's dashboard and printable lists."},
}
ALL = tuple(MODULES)


def kind_of(inst: dict | None) -> str:
    return SCHOOL if (inst or {}).get("kind") == SCHOOL else LMS


def is_school(inst: dict | None) -> bool:
    return kind_of(inst) == SCHOOL


def lms_only(insts: list[dict]) -> list[dict]:
    """For the parts that only LMS portals have (support tickets, videos, usage, notices, messages to all)."""
    return [i for i in insts if not is_school(i)]
