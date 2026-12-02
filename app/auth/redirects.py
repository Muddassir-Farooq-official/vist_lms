"""One place that answers: "after signing in, which page does this person land on?"

Previously the answer was hard-coded in three separate JavaScript files and
depended on which role card the user had clicked BEFORE signing in. The server
knows the user's roles, so it decides -- one sign-in form for everyone.
"""
from __future__ import annotations

from app.auth.permissions import Roles

CHANGE_PASSWORD_PATH = "/change-password"
VERIFY_EMAIL_PATH = "/verify-email"

# First match wins. A person holding several roles lands on the most
# privileged portal they have.
PORTAL_BY_ROLE: tuple[tuple[str, str], ...] = (
    (Roles.ADMIN, "/dashboard/admin"),
    (Roles.ACCOUNTS_OFFICER, "/dashboard/accounts"),
    (Roles.LIBRARIAN, "/dashboard/library"),
    (Roles.PRINCIPAL, "/dashboard/principal"),
    (Roles.HOD, "/dashboard/hod"),
    (Roles.TEACHER, "/dashboard/faculty"),
    (Roles.STUDENT, "/dashboard/student"),
    (Roles.PARENT, "/dashboard/parent"),
    (Roles.EXAM_CONTROLLER, "/dashboard/exam/home"),
    (Roles.HOSTEL_WARDEN, "/dashboard/warden/home"),
    (Roles.SECURITY_GUARD, "/dashboard/gate/home"),
    (Roles.STAFF, "/dashboard/staff"),
    (Roles.CLINICAL_SUPERVISOR, "/dashboard/clinical"),
    (Roles.ALUMNUS, "/dashboard/alumni"),
)


def home_for_roles(roles: list[str] | tuple[str, ...], must_change_password: bool = False, must_verify_email: bool = False) -> str | None:
    """The landing path for these roles, or None if none of them has a portal
    yet (e.g. HOSTEL_WARDEN). A pending forced password change always wins, then a required email verification."""
    if must_change_password:
        return CHANGE_PASSWORD_PATH
    if must_verify_email:
        return VERIFY_EMAIL_PATH
    held = set(roles)
    for role, path in PORTAL_BY_ROLE:
        if role in held:
            return path
    return None

def admin_home_for(extra) -> str | None:
    """The first page of the administration's portal that these extra rights (a custom role, or rights given on Access
    control) open, or None."""
    held = set(extra or ())
    if not held:
        return None
    from app.main import ADMIN_NAV_ITEMS

    first = next((i for i in ADMIN_NAV_ITEMS if held & set(i.get("rights") or [])), None)
    return first["href"] if first else None


def home_with_extra(roles, extra, must_change_password: bool = False, must_verify_email: bool = False) -> str | None:
    """Like home_for_roles, but someone whose work is the administration pages they were given (a custom role such as
    "Admission officer") lands there: when none of their roles has a portal of its own, or only the general staff one.
    Teachers, the accounts office and the other offices keep their own portal (Switch portal opens the rest)."""
    path = home_for_roles(roles, must_change_password, must_verify_email)
    if must_change_password or must_verify_email:
        return path
    if path is None or path == "/dashboard/staff":
        return admin_home_for(extra) or path
    return path


# "My Profile" for each kind of person (a notification about a profile change links here through /dashboard/my-profile).
PROFILE_BY_ROLE: tuple[tuple[str, str], ...] = (
    (Roles.STUDENT, "/dashboard/student/profile"),
    (Roles.TEACHER, "/dashboard/faculty/profile"),
    (Roles.ACCOUNTS_OFFICER, "/dashboard/accounts/profile"),
    (Roles.LIBRARIAN, "/dashboard/library/profile"),
    (Roles.EXAM_CONTROLLER, "/dashboard/exam/profile"),
    (Roles.HOSTEL_WARDEN, "/dashboard/warden/profile"),
    (Roles.SECURITY_GUARD, "/dashboard/gate/profile"),
    (Roles.STAFF, "/dashboard/staff/profile"),
)


def profile_for_roles(roles: list[str] | tuple[str, ...]) -> str | None:
    held = set(roles)
    for role, path in PROFILE_BY_ROLE:
        if role in held:
            return path
    return None