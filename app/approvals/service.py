"""Approval requests: someone without the right asks, and ONE person who may decide approves (which carries the action
out) or rejects. That decision is final; an administrator's own action goes ahead at once (1.81: no second administrator).

Each kind of action registers how to carry it out (EXECUTORS). The services that own those actions call `gate()` before
doing anything: it returns None when the action may go ahead now (nobody else can approve), or the stored request.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.approvals.models import ApprovalRequest
from app.audit.service import AuditService
from app.auth.permissions import Permissions
from app.core.exceptions import BusinessRuleViolationError, ResourceNotFoundError

LABELS = {
    "FEE_STATUS": "Waive or cancel a fee",
    "FINE_WAIVE": "Waive a fine",
    "BOOKS_REOPEN": "Reopen closed books",
    "PREVIOUS_DUES_CANCEL": "Write off previous dues",
    "SCHOLARSHIP": "Scholarship or discount",
    "SCHOLARSHIP_EDIT": "Change a scholarship or discount",
    "CLASS_REQUEST": "Make-up or extra class",
    "PAYMENT_MOVE": "Move a payment to the right fee",
    "ACCESS_CHANGE": "Access change",
    "ACCESS_REQUEST": "Access asked for",
    "TIMETABLE_PUBLISH": "Publish a timetable",
}
# Confirmed on Settings -> Access control by another administrator, not on the Approvals page.
HIDDEN_KINDS = ("ACCESS_CHANGE", "ACCESS_REQUEST")   # ACCESS_REQUEST: staff asking for a page (app/access/ease.py)
EXECUTORS: dict[str, Callable[[AsyncSession, ApprovalRequest, uuid.UUID], Awaitable[dict]]] = {}


def executor(kind: str):
    def wrap(fn):
        EXECUTORS[kind] = fn
        return fn
    return wrap


def _jsonable(v: Any) -> Any:
    if isinstance(v, (uuid.UUID, date, datetime)):
        return v.isoformat() if not isinstance(v, uuid.UUID) else str(v)
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if hasattr(v, "value") and not isinstance(v, (str, int, float)):
        return v.value
    return v


async def other_approvers(session: AsyncSession, actor_id) -> int:
    from app.access.resolve import users_with_permission

    return len(await users_with_permission(session, Permissions.APPROVALS_DECIDE, exclude=actor_id))


async def gate(session: AsyncSession, *, kind: str, actor_id, target_id=None, payload: dict, summary: str, amount=None,
               reason: str | None = None) -> ApprovalRequest | None:
    """None = go ahead now (no approval needed by a rule, or nobody else can approve; logged either way). Otherwise the
    stored request. Who approves follows the approval rules (app/approvals/rules.py); without a rule, as always."""
    from app.approvals import rules

    res = await rules.effective(session, kind, requester_id=actor_id, amount=amount,
                                ctx={"department": await rules.department_of(session, actor_id)}) if kind in rules.BY_KEY else rules.Resolution()
    if res.no_approval:
        await rules.log_no_approval(session, kind, actor_id=actor_id, entity_type="approval", entity_id=target_id, summary=summary)
        return None
    if await _decides_alone(session, actor_id):
        # one approval is final (1.81): an administrator's own action needs nobody else; it is in the activity log
        await AuditService(session).log(actor_user_id=actor_id, action="approval.admin_final", entity_type="approval", entity_id=target_id,
                                        metadata={"kind": kind, "summary": summary[:300]})
        return None
    if res.default and await other_approvers(session, actor_id) == 0:
        await AuditService(session).log(actor_user_id=actor_id, action="approval.sole_approver", entity_type="approval", entity_id=target_id,
                                        metadata={"kind": kind, "summary": summary[:300]})
        return None
    if target_id is not None:
        open_ = (await session.execute(select(ApprovalRequest).where(ApprovalRequest.kind == kind, ApprovalRequest.target_id == target_id,
                                                                     ApprovalRequest.status == "REQUESTED"))).scalars().first()
        if open_ is not None:
            raise BusinessRuleViolationError("This is already waiting for approval (Approvals page).")
    r = ApprovalRequest(kind=kind, target_id=target_id, summary=summary[:300], amount=amount, payload=_jsonable(payload),
                        reason=(reason or "").strip() or None, status="REQUESTED", requested_by=actor_id)
    session.add(r)
    await session.flush()
    await AuditService(session).log(actor_user_id=actor_id, action="approval.requested", entity_type="approval_request", entity_id=r.id,
                                    metadata={"kind": kind, "summary": r.summary, "amount": str(amount) if amount is not None else None})
    if res.default:
        await _notify_approvers(session, r, actor_id)
    else:
        await rules.tell_approvers(session, res, requester_id=actor_id, ctx={"department": await rules.department_of(session, actor_id)},
                                   title=f"Approval needed: {LABELS.get(kind, kind)}", message=r.summary)
    return r


async def _decides_alone(session: AsyncSession, actor_id) -> bool:
    """Someone who may decide approval requests (an Administrator, or anyone given "Decide approval requests") does
    not ask anyone: what they do is final."""
    from app.access.resolve import effective

    if actor_id is None:
        return False
    _roles, rights, _extra = await effective(session, actor_id)
    return Permissions.APPROVALS_DECIDE in rights


async def _users_with_permission(session: AsyncSession, code: str, *, exclude=None) -> list:
    """Active users holding this permission (roles, custom roles and their own rights; optionally leaving one out)."""
    from app.access.resolve import users_with_permission

    return await users_with_permission(session, code, exclude=exclude)


async def _notify_approvers(session: AsyncSession, r: ApprovalRequest, actor_id) -> None:
    from app.access.resolve import users_with_permission
    from app.notifications.models import NotificationCategory
    from app.notifications.service import create_notification

    ids = await users_with_permission(session, Permissions.APPROVALS_DECIDE, exclude=actor_id)
    category = getattr(NotificationCategory, "TASK", None) or list(NotificationCategory)[0]
    for uid in ids:
        await create_notification(session, user_id=uid, category=category, title=f"Approval needed: {LABELS.get(r.kind, r.kind)}",
                                  message=r.summary, link="/dashboard/admin/approvals")


def pending_response(r: ApprovalRequest) -> dict:
    return {"pending_approval": True, "approval_request_id": str(r.id), "kind": r.kind,
            "message": f"Sent for approval: {r.summary}. An administrator approves it on the Approvals page; nothing has changed yet."}


class ApprovalService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.audit = AuditService(session)

    async def _get(self, request_id, *, lock: bool = False) -> ApprovalRequest:
        stmt = select(ApprovalRequest).where(ApprovalRequest.id == request_id)
        if lock:
            stmt = stmt.with_for_update()
        r = (await self.session.execute(stmt)).scalar_one_or_none()
        if r is None:
            raise ResourceNotFoundError("Approval request not found.")
        return r

    async def decide(self, request_id, *, approve: bool, note: str | None, actor_id, user=None) -> ApprovalRequest:
        from app.core.controls import four_eyes

        r = await self._get(request_id, lock=True)
        if r.status != "REQUESTED":
            raise BusinessRuleViolationError(f"This request is already {r.status.lower()}.")
        named = None
        if r.kind not in HIDDEN_KINDS:
            from app.approvals import rules

            if r.kind in rules.BY_KEY:
                named = await rules.effective(self.session, r.kind, requester_id=r.requested_by, amount=r.amount,
                                              ctx={"department": await rules.department_of(self.session, r.requested_by)})
                named = None if named.default or named.no_approval else named
        if named is not None:
            # a rule names who decides: them (or an Administrator), never the one who asked
            from app.approvals import rules
            from app.core.exceptions import AuthorizationError

            if user is None:
                raise AuthorizationError("Decide this from My decisions or the Approvals page.")
            await rules.check_decider(self.session, r.kind, user, requester_id=r.requested_by, amount=r.amount,
                                      ctx={"department": await rules.department_of(self.session, r.requested_by)},
                                      default_ok=Permissions.APPROVALS_DECIDE in (user.permissions or []))
            sole = False
        elif r.kind in HIDDEN_KINDS:
            # an access change saved before 1.81 (when a second administrator confirmed it): any administrator settles it
            from app.access.resolve import effective

            _roles, rights, _extra = await effective(self.session, actor_id)
            if Permissions.ROLE_MANAGE not in rights:
                raise BusinessRuleViolationError("Only an administrator can confirm an access change.")
            sole = str(actor_id) == str(r.requested_by)
        else:
            if user is not None and Permissions.APPROVALS_DECIDE not in (user.permissions or []):
                from app.core.exceptions import AuthorizationError

                raise AuthorizationError("Missing required permission: approvals.decide")
            sole = await four_eyes(self.session, actor_id, [r.requested_by], Permissions.APPROVALS_DECIDE, "")
        note = (note or "").strip() or None
        if not approve:
            if not note or len(note) < 3:
                raise BusinessRuleViolationError("Say why it is rejected.")
            r.status = "REJECTED"
        else:
            run = EXECUTORS.get(r.kind)
            if run is None:
                raise BusinessRuleViolationError("This kind of request cannot be carried out by this version.")
            r.result = _jsonable(await run(self.session, r, actor_id))
            r.status = "APPROVED"
        r.decided_by, r.decided_at, r.decision_note = actor_id, datetime.now(timezone.utc), note
        await self.session.flush()
        await self.audit.log(actor_user_id=actor_id, action=f"approval.{r.status.lower()}", entity_type="approval_request", entity_id=r.id,
                             metadata={"kind": r.kind, "summary": r.summary, "note": note, "sole_approver": sole})
        await self._tell_requester(r)
        return r

    async def cancel(self, request_id, *, actor_id) -> ApprovalRequest:
        r = await self._get(request_id, lock=True)
        if r.status != "REQUESTED":
            raise BusinessRuleViolationError(f"This request is already {r.status.lower()}.")
        if str(r.requested_by) != str(actor_id):
            raise BusinessRuleViolationError("Only the person who asked can withdraw the request.")
        r.status, r.decided_by, r.decided_at = "CANCELLED", actor_id, datetime.now(timezone.utc)
        await self.audit.log(actor_user_id=actor_id, action="approval.cancelled", entity_type="approval_request", entity_id=r.id, metadata={"kind": r.kind})
        return r

    async def _tell_requester(self, r: ApprovalRequest) -> None:
        if r.requested_by is None:
            return
        from app.notifications.models import NotificationCategory
        from app.notifications.service import create_notification

        category = getattr(NotificationCategory, "TASK", None) or list(NotificationCategory)[0]
        await create_notification(self.session, user_id=r.requested_by, category=category,
                                  title=f"{LABELS.get(r.kind, r.kind)}: {'approved' if r.status == 'APPROVED' else 'rejected'}",
                                  message=r.summary + (f" — {r.decision_note}" if r.decision_note else ""))

    async def listing(self, *, status: str | None, mine_for=None) -> list[dict]:
        from app.accounts.service import AccountsService

        stmt = select(ApprovalRequest).where(ApprovalRequest.kind.not_in(HIDDEN_KINDS)).order_by(ApprovalRequest.created_at.desc()).limit(300)
        if status:
            stmt = stmt.where(ApprovalRequest.status == status)
        if mine_for is not None:
            stmt = stmt.where(ApprovalRequest.requested_by == mine_for)
        rows = (await self.session.execute(stmt)).scalars().all()
        names = await AccountsService(self.session)._names({r.requested_by for r in rows} | {r.decided_by for r in rows})
        return [{"id": r.id, "kind": r.kind, "label": LABELS.get(r.kind, r.kind), "summary": r.summary, "amount": float(r.amount) if r.amount is not None else None,
                 "reason": r.reason, "status": r.status, "requested_by": names.get(r.requested_by), "requested_by_id": r.requested_by, "requested_at": r.created_at,
                 "decided_by": names.get(r.decided_by), "decided_at": r.decided_at, "decision_note": r.decision_note} for r in rows]

    async def pending_count(self) -> int:
        return (await self.session.execute(select(func.count()).select_from(ApprovalRequest).where(
            ApprovalRequest.status == "REQUESTED", ApprovalRequest.kind.not_in(HIDDEN_KINDS)))).scalar_one()


# ====================================================================== how each kind is carried out
@executor("FEE_STATUS")
async def _fee_status(session: AsyncSession, r: ApprovalRequest, actor_id) -> dict:
    from app.fees.assignment_service import FeeAssignmentService
    from app.fees.models import AssignmentStatus

    p = r.payload
    a = await FeeAssignmentService(session).change_status(uuid.UUID(p["assignment_id"]), status=AssignmentStatus(p["status"]),
                                                          actor_id=r.requested_by or actor_id, reason=p.get("reason"), approved=True)
    return {"assignment_id": a.id, "status": a.status.value}


@executor("FINE_WAIVE")
async def _fine_waive(session: AsyncSession, r: ApprovalRequest, actor_id) -> dict:
    from app.fines.service import FineService

    f = await FineService(session).waive(uuid.UUID(r.payload["fine_id"]), actor_id=r.requested_by or actor_id, note=r.payload.get("note"))
    return {"fine_id": f.id, "status": f.status.value}


@executor("BOOKS_REOPEN")
async def _books_reopen(session: AsyncSession, r: ApprovalRequest, actor_id) -> dict:
    from app.accounts.period import set_closed_through

    day = date.fromisoformat(r.payload["closed_through"]) if r.payload.get("closed_through") else None
    done = await set_closed_through(session, day, actor_id=r.requested_by or actor_id, reason=r.payload.get("reason"), approved=True)
    return {"closed_through": done}


@executor("PREVIOUS_DUES_CANCEL")
async def _dues_cancel(session: AsyncSession, r: ApprovalRequest, actor_id) -> dict:
    from app.fees.opening_balance_service import OpeningBalanceService

    out = await OpeningBalanceService(session).cancel_entry(uuid.UUID(r.payload["ledger_entry_id"]), reason=r.payload.get("reason"),
                                                            actor_id=r.requested_by or actor_id)
    return out if isinstance(out, dict) else {"done": True}


@executor("SCHOLARSHIP")
async def _scholarship(session: AsyncSession, r: ApprovalRequest, actor_id) -> dict:
    from app.fees.scholarship_service import ScholarshipService

    from app.fees.models import ScholarshipKind

    p = dict(r.payload)
    for k in ("valid_from", "valid_until"):
        p[k] = date.fromisoformat(p[k]) if p.get(k) else None
    for k in ("student_id", "fee_structure_id", "fee_type_id"):
        p[k] = uuid.UUID(p[k]) if p.get(k) else None
    p["kind"] = ScholarshipKind(p["kind"])
    s, summary = await ScholarshipService(session).grant(**p, actor_id=r.requested_by or actor_id, approved=True)
    return {"scholarship_id": s.id, **summary}


@executor("SCHOLARSHIP_EDIT")
async def _scholarship_edit(session: AsyncSession, r: ApprovalRequest, actor_id) -> dict:
    from app.fees.models import ScholarshipKind
    from app.fees.scholarship_service import ScholarshipService

    c = dict(r.payload["changes"])
    for k in ("valid_from", "valid_until"):
        if k in c:
            c[k] = date.fromisoformat(c[k]) if c[k] else None
    for k in ("fee_structure_id", "fee_type_id"):
        if k in c:
            c[k] = uuid.UUID(c[k]) if c[k] else None
    if "kind" in c:
        c["kind"] = ScholarshipKind(c["kind"])
    s, summary = await ScholarshipService(session).update(uuid.UUID(r.payload["scholarship_id"]), c, actor_id=r.requested_by or actor_id,
                                                          note=r.payload.get("note") or "Approved change", approved=True)
    return {"scholarship_id": s.id, **summary}


@executor("ACCESS_CHANGE")
async def _access_change(session: AsyncSession, r: ApprovalRequest, actor_id) -> dict:
    from app.access.service import AccessService

    return await AccessService(session).apply_confirmed(r.payload, actor_id=actor_id, approval_id=r.id, requested_by=r.requested_by)


@executor("TIMETABLE_PUBLISH")
async def _timetable_publish(session: AsyncSession, r: ApprovalRequest, actor_id) -> dict:
    from app.timetabling.service import SmartTimetableService

    p = r.payload
    out = await SmartTimetableService(session).publish(uuid.UUID(p["draft_id"]), from_date=date.fromisoformat(p["from_date"]),
                                                       notify=set(p.get("notify") or []), actor_id=r.requested_by or actor_id)
    return {"class_sessions_created": out.get("class_sessions_created") if isinstance(out, dict) else None}

