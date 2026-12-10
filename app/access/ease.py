"""Access control made easier for administrators (1.82):

- Ready-made roles: a starting set of rights for common office jobs; the administrator adds one, changes ticks if they
  like, and saves it as a custom role.
- Request access: staff who open a page they cannot use ask for it in one click; any administrator approves (choosing
  View / Edit / Approve and how long) or rejects. Stored as an approval request of kind ACCESS_REQUEST (no new table),
  kept off the general Approvals page and decided on Access control.
- Leavers: the day after someone's last working day, their extra roles and own rights are taken away (their account
  and records stay; the job title's role stays for payslips and history).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import catalog
from app.auth.permissions import Permissions as P
from app.auth.permissions import Roles
from app.core.clock import institute_today
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError, ValidationAppError

REQUEST_KIND = "ACCESS_REQUEST"

TEMPLATES: list[dict] = [
    # Ready-made roles to start from (Access control -> New role -> from a template). Each keeps the money and control
    # decisions with someone else: who records does not approve, who prepares does not pay.
    {"key": "admission_desk", "name": "Admission officer", "description": "Adds (one by one or from a spreadsheet) and edits students, enrols and withdraws them, keeps their documents and parent logins; sees their fee challans.",
     "rights": [P.STUDENT_LOOKUP, P.STUDENT_CREATE, P.STUDENT_IMPORT, P.STUDENT_UPDATE, P.ENROLLMENT_MANAGE, P.ENROLLMENT_VIEW, P.RECORDS_DOCUMENTS, P.PARENT_ACCESS_MANAGE,
                P.PROGRAM_VIEW, P.COURSE_VIEW, P.FEE_VIEW]},
    {"key": "fee_clerk", "name": "Fee clerk (cashier)", "description": "Takes fee payments, issues fines and proposes scholarships; sees every student's fee account. Cannot reverse or forgive.",
     "rights": [P.FEE_OFFICE, P.FEE_VIEW, P.FINE_VIEW, P.PAYMENT_RECORD, P.FINE_ISSUE, P.SCHOLARSHIP_PROPOSE, P.STUDENT_LOOKUP]},
    {"key": "accountant", "name": "Accountant", "description": "Records expenses and other income, keeps the day book, cash and bank books and reports; takes payments. Does not approve.",
     "rights": [P.ACCOUNT_VIEW, P.ACCOUNT_RECORD, P.FEE_OFFICE, P.FEE_VIEW, P.FINE_VIEW, P.PAYMENT_RECORD, P.REPORTS_VIEW, P.STUDENT_LOOKUP, P.AUDIT_VIEW_FINANCIAL]},
    {"key": "finance_manager", "name": "Finance manager", "description": "Approves expenses, refunds, monthly charges and payroll; sets budgets; signs off cash day-closes. Does not record them.",
     "rights": [P.ACCOUNT_VIEW, P.ACCOUNT_APPROVE, P.FEE_REFUND_APPROVE, P.CHARGES_APPROVE, P.PAYROLL_VIEW, P.PAYROLL_APPROVE, P.FEE_OFFICE, P.FEE_VIEW,
                P.REPORTS_VIEW, P.AUDIT_VIEW_FINANCIAL]},
    {"key": "hr_officer", "name": "HR officer", "description": "Adds and edits staff, job titles, staff attendance and leave, and warnings. No salaries, bonuses or payroll.",
     "rights": [P.EMPLOYEE_VIEW, P.EMPLOYEE_CREATE, P.EMPLOYEE_UPDATE, P.JOB_ROLE_MANAGE, P.STAFF_ATTENDANCE_VIEW, P.STAFF_ATTENDANCE_MANAGE, P.WARNING_ISSUE]},
    {"key": "payroll_officer", "name": "Payroll officer", "description": "Prepares the monthly payroll, sets salaries and bonuses, asks for advances. Approving and paying stay with the administration.",
     "rights": [P.PAYROLL_VIEW, P.PAYROLL_MANAGE, P.SALARY_MANAGE, P.BONUS_MANAGE, P.EMPLOYEE_VIEW, P.STAFF_ATTENDANCE_VIEW]},
    {"key": "registrar", "name": "Registrar / records", "description": "Issues certificates and transcripts, keeps students' documents, looks after alumni.",
     "rights": [P.STUDENT_LOOKUP, P.RECORDS_ISSUE, P.RECORDS_DOCUMENTS, P.DOCUMENT_ISSUE, P.ALUMNI_MANAGE, P.ENROLLMENT_VIEW, P.PROGRAM_VIEW, P.COURSE_VIEW]},
    {"key": "exam_clerk", "name": "Exam office clerk", "description": "Date sheets, seating and duties, and marks the office enters. Approving and publishing results stay with the exam controller.",
     "rights": [P.EXAM_SCHEDULE_MANAGE, P.MARKS_ENTER, P.COURSE_VIEW, P.ENROLLMENT_VIEW, P.STUDENT_LOOKUP]},
    {"key": "timetable_coordinator", "name": "Timetable coordinator", "description": "Builds and publishes the timetable: periods, rooms, sections and teachers' classes.",
     "rights": [P.TIMETABLE_MANAGE, P.COURSE_VIEW, P.PROGRAM_VIEW, P.ENROLLMENT_VIEW]},
    {"key": "attendance_clerk", "name": "Attendance clerk", "description": "Marks and corrects student attendance and marks staff in and out. No fines or pay.",
     "rights": [P.ATTENDANCE_VIEW, P.ATTENDANCE_MARK, P.STAFF_ATTENDANCE_VIEW, P.STAFF_ATTENDANCE_MARK, P.COURSE_VIEW]},
    {"key": "transport_incharge", "name": "Transport incharge", "description": "Routes, seats and riders, and the monthly transport charges (approved by the accounts).",
     "rights": [P.TRANSPORT_MANAGE, P.HOSTEL_VIEW, P.STUDENT_LOOKUP]},
    {"key": "store_keeper", "name": "Store keeper", "description": "Stock in and out, goods received against purchases, and the asset register. Approving purchases and disposals stays with others.",
     "rights": [P.INVENTORY_VIEW, P.INVENTORY_MANAGE, P.ASSET_VIEW, P.ASSET_MANAGE]},
    {"key": "it_support", "name": "IT support", "description": "Resets staff and students' passwords and two-step sign-in (never an administrator's). Sees who is who, changes no records.",
     "rights": [P.ACCOUNT_SUPPORT, P.EMPLOYEE_VIEW, P.STUDENT_LOOKUP]},
    {"key": "receptionist", "name": "Receptionist", "description": "Looks students up, keeps the visitors' register, takes complaints and applications.",
     "rights": [P.STUDENT_LOOKUP, P.GATE_OPERATE, P.GATE_MANAGE, P.COMPLAINT_MANAGE, P.APPLICATION_MANAGE]},
    {"key": "activity_coordinator", "name": "Activity coordinator", "description": "Records seminars, workshops, tours and other activities with their photos, files and report.",
     "rights": [P.ACTIVITY_RECORD]},
]
LEVELS = ("view", "edit", "approve")


def templates() -> list[dict]:
    return [{**t, "rights": [c for c in t["rights"] if c in catalog.GRANTABLE],
             "labels": [catalog.label(c) for c in t["rights"] if c in catalog.GRANTABLE],
             "pages": sorted(p for p, r in catalog.page_rights().items() if set(r) & set(t["rights"]))} for t in TEMPLATES]


def _page_of(path: str) -> tuple[str, dict]:
    """(menu slug, module) for an /dashboard/admin/... address."""
    from app.main import ADMIN_NAV_ITEMS

    path = (path or "").split("?")[0].split("#")[0].rstrip("/")
    item = next((i for i in ADMIN_NAV_ITEMS if i["href"].rstrip("/") == path), None)
    if item is None:
        raise ValidationAppError("This page cannot be asked for.")
    module = next((m for m in catalog.MODULES if item["slug"] in m["pages"]), None)
    if module is None:
        raise ValidationAppError(f"{item['label']} stays with administrators; it cannot be given on Access control.")
    return item["slug"], module


def level_rights(module: dict, level: str) -> list[str]:
    """View; Edit = view + edit; Approve = view + edit + approve. Only rights that can be given."""
    if level not in LEVELS:
        raise ValidationAppError("Choose View, Edit or Approve.")
    out = list(module["view"])
    if level in ("edit", "approve"):
        out += module["edit"]
    if level == "approve":
        out += module["approve"]
    out = [c for c in dict.fromkeys(out) if c in catalog.GRANTABLE]
    if not out:                                   # a module with no View level (e.g. Timetable): its Edit is the smallest
        out = [c for c in module["edit"] if c in catalog.GRANTABLE]
    return out


async def _admins(session: AsyncSession) -> list[uuid.UUID]:
    from app.access.resolve import users_with_permission

    return await users_with_permission(session, P.ROLE_MANAGE)


async def _tell(session: AsyncSession, user_ids, title: str, message: str, link: str | None) -> None:
    from app.notifications.models import NotificationCategory
    from app.notifications.service import create_notification

    category = getattr(NotificationCategory, "TASK", None) or list(NotificationCategory)[0]
    for uid in user_ids:
        await create_notification(session, user_id=uid, category=category, title=title, message=message[:500], link=link)


async def request_access(session: AsyncSession, user, *, path: str, reason: str) -> dict:
    """A staff member asks for an administration page. Never for administrators, students, parents or alumni."""
    from app.access.service import NOT_STAFF
    from app.approvals.models import ApprovalRequest
    from app.audit.service import AuditService

    if Roles.ADMIN in user.roles:
        raise BusinessRuleViolationError("Administrators already have every page.")
    if not user.roles or set(user.roles) <= NOT_STAFF:
        raise BusinessRuleViolationError("Access can be asked for by staff accounts only.")
    reason = (reason or "").strip()
    if len(reason) < 5:
        raise ValidationAppError("Say what you need it for (at least 5 characters).")
    slug, module = _page_of(path)
    from app.main import ADMIN_NAV_ITEMS

    label = next(i["label"] for i in ADMIN_NAV_ITEMS if i["slug"] == slug)
    open_ = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.kind == REQUEST_KIND, ApprovalRequest.status == "REQUESTED", ApprovalRequest.requested_by == user.id))).scalars().all()
    if any((r.payload or {}).get("module") == module["key"] for r in open_):
        raise BusinessRuleViolationError(f"You already asked for {module['label']}; an administrator will decide it.")
    from app.access.service import AccessService

    who = (await AccessService(session)._names([uuid.UUID(str(user.id))])).get(uuid.UUID(str(user.id))) or user.username
    r = ApprovalRequest(kind=REQUEST_KIND, target_id=uuid.UUID(str(user.id)), summary=f"{who} asks for {label} ({module['label']})"[:300],
                        payload={"page": slug, "page_label": label, "module": module["key"]}, reason=reason[:1000], status="REQUESTED",
                        requested_by=uuid.UUID(str(user.id)))
    session.add(r)
    await session.flush()
    await AuditService(session).log(actor_user_id=user.id, action="access.requested", entity_type="approval_request", entity_id=r.id,
                                    metadata={"page": slug, "module": module["key"]})
    await _tell(session, await _admins(session), "Access asked for", f"{r.summary}: {reason}", "/dashboard/admin/access#requests")
    return {"id": r.id, "message": f"Asked. An administrator will decide; you get a notification. ({module['label']})"}


async def my_requests(session: AsyncSession, user_id) -> list[dict]:
    from app.approvals.models import ApprovalRequest

    rows = (await session.execute(select(ApprovalRequest).where(ApprovalRequest.kind == REQUEST_KIND, ApprovalRequest.requested_by == user_id)
                                  .order_by(ApprovalRequest.created_at.desc()).limit(20))).scalars().all()
    return [{"id": r.id, "page": (r.payload or {}).get("page"), "status": r.status, "at": r.created_at, "note": r.decision_note} for r in rows]


async def requests_waiting(session: AsyncSession) -> list[dict]:
    from app.access.service import AccessService
    from app.approvals.models import ApprovalRequest

    rows = (await session.execute(select(ApprovalRequest).where(ApprovalRequest.kind == REQUEST_KIND, ApprovalRequest.status == "REQUESTED")
                                  .order_by(ApprovalRequest.created_at))).scalars().all()
    names = await AccessService(session)._names({r.requested_by for r in rows})
    by_key = {m["key"]: m for m in catalog.MODULES}
    out = []
    for r in rows:
        m = by_key.get((r.payload or {}).get("module"))
        if m is None:
            continue
        levels = {lvl: [catalog.label(c) for c in level_rights(m, lvl)] for lvl in LEVELS}
        out.append({"id": r.id, "user_id": r.requested_by, "name": names.get(r.requested_by), "at": r.created_at, "reason": r.reason,
                    "page": (r.payload or {}).get("page_label"), "module": m["label"], "levels": levels,
                    "has_approve": bool([c for c in m["approve"] if c in catalog.GRANTABLE])})
    return out


async def decide_request(session: AsyncSession, request_id, *, approve: bool, level: str | None, until: date | None, note: str | None,
                         actor_id) -> dict:
    from app.access.service import AccessService
    from app.approvals.models import ApprovalRequest
    from app.audit.service import AuditService

    r = (await session.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id, ApprovalRequest.kind == REQUEST_KIND)
                               .with_for_update())).scalar_one_or_none()
    if r is None:
        raise ResourceNotFoundError("Request not found.")
    if r.status != "REQUESTED":
        raise BusinessRuleViolationError(f"This request is already {r.status.lower()}.")
    note = (note or "").strip() or None
    page = (r.payload or {}).get("page_label") or "the page"
    if not approve:
        if not note or len(note) < 3:
            raise ValidationAppError("Say why it is refused (the person is told).")
        r.status = "REJECTED"
        message = f"Your request for {page} was refused: {note}"
    else:
        if until is not None and until < institute_today():
            raise ValidationAppError("The end date has passed.")
        module = next((m for m in catalog.MODULES if m["key"] == (r.payload or {}).get("module")), None)
        if module is None:
            raise BusinessRuleViolationError("That part of the system no longer exists.")
        give = level_rights(module, level or "view")
        svc = AccessService(session)
        today = institute_today()
        current = [svc._ov_dict(o) for o in await svc._overrides(r.requested_by) if not (o.until and o.until < today)]
        merged = {o["code"]: o for o in current}
        for c in give:
            old = merged.get(c)
            if old and old["effect"] == "GRANT" and old["until"] is None:
                continue                                  # already given for good: keep it so
            merged[c] = {"code": c, "effect": "GRANT", "until": until.isoformat() if until else None,
                         "reason": f"Asked for {page}" + (f": {note}" if note else "")}
        # the administrator chose this level for this request: that decision (logged) is the reason for any rights kept apart elsewhere
        res = await svc.set_person(r.requested_by, overrides=list(merged.values()), actor_id=actor_id,
                                   conflict_reason=f"Access request for {page} ({level or 'view'}) approved" + (f": {note}" if note else ""))
        r.status, r.result = "APPROVED", {"level": level or "view", "until": until.isoformat() if until else None, "rights": give, **res}
        message = f"You can now use {page}" + (f" until {until.strftime('%d %b %Y')}" if until else "") + ". Open it from Switch portal → Administration."
    r.decided_by, r.decided_at, r.decision_note = actor_id, datetime.now(timezone.utc), note
    await session.flush()
    await AuditService(session).log(actor_user_id=actor_id, action=f"access.request_{r.status.lower()}", entity_type="approval_request",
                                    entity_id=r.id, metadata={"page": page, "level": level, "until": str(until) if until else None, "note": note})
    await _tell(session, [r.requested_by], "Access request " + ("approved" if r.status == "APPROVED" else "refused"), message, None)
    return {"id": r.id, "status": r.status}


async def leaver_round(session: AsyncSession) -> int:
    """Daily: anyone whose last working day has passed loses their extra roles and own rights (their job title's role,
    account and records stay). The last active administrator is never left without one. Never raises."""
    try:
        from app.access.models import UserAccessOverride
        from app.access.service import NOT_STAFF, AccessService
        from app.auth.models import Role, User, UserRole
        from app.employees.access_roles import AccessRoleService
        from app.employees.models import Employee, EmployeeStatus

        today = institute_today()
        emps = (await session.execute(select(Employee).where(Employee.status == EmployeeStatus.TERMINATED, Employee.user_id.is_not(None),
                                                             Employee.left_on.is_not(None), Employee.left_on < today))).scalars().all()
        if not emps:
            return 0
        ids = [e.user_id for e in emps]
        with_overrides = set((await session.execute(select(UserAccessOverride.user_id).where(UserAccessOverride.user_id.in_(ids)))).scalars().all())
        svc, roles_svc = AccessService(session), AccessRoleService(session)
        active_admins = set((await session.execute(select(User.id).join(UserRole, UserRole.user_id == User.id).join(Role, Role.id == UserRole.role_id)
                                                   .where(Role.code == Roles.ADMIN, User.is_active.is_(True)))).scalars().all())
        cleaned = 0
        for e in emps:
            try:
                async with session.begin_nested():
                    did = await _clean_leaver(session, svc, roles_svc, e, active_admins, with_overrides, NOT_STAFF)
                if did:
                    cleaned += 1
                    who = f"{e.first_name} {e.last_name}".strip()
                    await _tell(session, await _admins(session), "Leaver's access removed",
                                f"{who} left on {e.left_on.strftime('%d %b %Y')}: removed {' and '.join(did)}.", "/dashboard/admin/access#history")
            except Exception:  # noqa: BLE001 - one person's problem never stops the rest
                continue
        await session.flush()
        return cleaned
    except Exception:  # noqa: BLE001
        return 0


async def _clean_leaver(session, svc, roles_svc, e, active_admins, with_overrides, not_staff) -> list[str]:
    from app.auth.models import User

    now = await roles_svc.get(e.id)
    extra = [c for c in (now.get("extra_roles") or []) if c not in not_staff]
    keep = [Roles.ADMIN] if Roles.ADMIN in extra and not (active_admins - {e.user_id}) else []
    did = []
    if sorted(extra) != sorted(keep):
        await svc._apply_person_roles(e, keep, actor_id=None)
        did.append("extra roles " + ", ".join(sorted(set(extra) - set(keep))))
    if e.user_id in with_overrides:
        user = await session.get(User, e.user_id)
        await svc._apply_person(user, [], actor_id=None)
        did.append("own rights")
    return did
