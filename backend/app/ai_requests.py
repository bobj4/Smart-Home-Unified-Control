"""AI agents' requests that wait for a person (app/ai_actions.py asks):
a device command, a scene or Away Mode that the home's rules say to ask
about first, and guest invites.

- A key may have at most MAX_PENDING waiting; each expires after the home's
  approval minutes.
- Who decides: operators and admins for devices and scenes, admins for
  Away Mode and guest invites (what they could do themselves). From the
  bell (notices(): a standing item while it waits) or Settings > AI Agents
  > Requests.
- Deciding is taken by one person only (the status changes from pending in
  one step: a second Approve gets 409). Approving checks everything again
  first: the key still there and not expired, Home AI on, the rules and
  the key still allowing it, the device or scene still there. If not, the
  request fails and nothing is done. Limits apply as for anyone.
- A guest invite becomes a one-time code (members.make_enrollment), made
  by the approving admin: the code is in their answer and the invite email
  only, never kept with the request nor shown to the agent.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, Request
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import ai_access
from app.ai_access import AiError, Caller
from app.audit import record_event
from app.features import integration_enabled
from app.models import (
    GUEST_ROLE,
    AiApproval,
    AiKey,
    Device,
    DeviceGroup,
    HomeMembership,
    Role,
    Scene,
    User,
    utcnow,
)

MAX_PENDING = 10
HISTORY = 20
RANK = {Role.MEMBER.value: 1, Role.OPERATOR.value: 2, Role.ADMIN.value: 3}
DECIDES = {  # the lowest role that may decide each kind
    "device": Role.OPERATOR.value,
    "group": Role.OPERATOR.value,
    "scene": Role.OPERATOR.value,
    "away": Role.ADMIN.value,
    "invite": Role.ADMIN.value,
}


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def role_in(db: Session, user_id: str, home_id: str) -> str | None:
    return db.scalars(
        select(HomeMembership.role).where(
            HomeMembership.user_id == user_id, HomeMembership.home_id == home_id
        )
    ).first()


def may_decide(role: str | None, kind: str) -> bool:
    return RANK.get(role or "", 0) >= RANK[DECIDES.get(kind, Role.ADMIN.value)]


# ------------------------------------------------------------ asking


def _expire(db: Session, row: AiApproval) -> None:
    """A request nobody decided in time: expired, noted once."""
    if row.status == "pending" and _aware(row.expires_at) <= utcnow():
        row.status = "expired"
        db.commit()
        record_event(
            db,
            "ai_approval_expired",
            home_id=row.home_id,
            details={"agent": row.key_name, "summary": row.summary},
        )


def _expire_home(db: Session, home_id: str) -> None:
    for row in db.scalars(
        select(AiApproval).where(
            AiApproval.home_id == home_id, AiApproval.status == "pending"
        )
    ).all():
        _expire(db, row)


def ask(
    db: Session,
    caller: Caller,
    kind: str,
    target_id: str | None,
    command: str,
    payload: dict[str, Any],
    summary: str,
) -> dict[str, Any]:
    from app import alerts

    _expire_home(db, caller.home_id)
    waiting = db.scalar(
        select(func.count(AiApproval.id)).where(
            AiApproval.key_id == caller.key.id, AiApproval.status == "pending"
        )
    )
    if (waiting or 0) >= MAX_PENDING:
        raise AiError(
            429,
            f"{MAX_PENDING} requests already wait for approval: ask again once"
            " some are decided",
        )
    minutes = caller.settings.approval_minutes
    row = AiApproval(
        home_id=caller.home_id,
        key_id=caller.key.id,
        key_name=caller.key.name,
        kind=kind,
        target_id=target_id,
        command=command,
        payload=json.dumps(payload),
        summary=summary[:200],
        status="pending",
        created_at=utcnow(),
        expires_at=utcnow() + timedelta(minutes=minutes),
    )
    db.add(row)
    db.commit()
    record_event(
        db,
        "ai_approval_asked",
        home_id=caller.home_id,
        ip_address=caller.address,
        details={"agent": caller.key.name, "summary": row.summary},
    )
    # The bell shows it as a standing item (notices) while it waits.
    alerts.deliver(
        db,
        caller.home_id,
        "ai",
        f"AI agent asks: {row.summary}",
        f"{caller.key.name} asks to {row.summary}. Approve or deny it from the"
        " bell or Settings › AI Agents › Requests within"
        f" {minutes} minute{'s' if minutes != 1 else ''}.",
        f"ai-{row.id}",
        keep=False,
    )
    return {
        **approval_out(row),
        "message": "A person must approve this first: ask again with check_approval.",
    }


def invite(db: Session, caller: Caller, email: str, name: str | None) -> dict[str, Any]:
    """Ask to invite a guest (only ever a guest)."""
    from app.login_policy import normalize_login
    from app.routes.members import EnrollmentCreate

    rule = caller.rules["guests"] if caller.key.can_control else "read only"
    if rule == "read only":
        raise AiError(403, "this key may only read")
    if rule == "never":
        raise AiError(403, "AI agents may not invite guests in this home")
    try:
        body = EnrollmentCreate(email=email, name=name, role="guest")
        address = normalize_login(db, body.email)
    except (ValueError, HTTPException):
        raise AiError(422, "not an email address (or name too long)") from None
    if _member(db, caller.home_id, address):
        raise AiError(409, "already a member of this home")
    who = f"{body.name} ({address})" if body.name else address
    payload = {"email": address, "name": body.name}
    return ask(
        db, caller, "invite", None, "invite_guest", payload, f"invite {who} as a guest"
    )


def _member(db: Session, home_id: str, email: str) -> bool:
    user = db.scalars(
        select(User).where(func.lower(User.email) == email.lower())
    ).first()
    return user is not None and role_in(db, user.id, home_id) is not None


# ------------------------------------------------------------ showing


def approval_out(
    row: AiApproval, names: dict[str, str] | None = None
) -> dict[str, Any]:
    return {
        "approval_id": row.id,
        "kind": row.kind,
        "status": "waiting_for_approval" if row.status == "pending" else row.status,
        "summary": row.summary,
        "key": row.key_name,
        "asked_at": _aware(row.created_at).isoformat(),
        "expires_at": _aware(row.expires_at).isoformat(),
        "decided_at": _aware(row.decided_at).isoformat() if row.decided_at else None,
        "decided_by": (names or {}).get(row.decided_by or "") if names else None,
        "result": json.loads(row.result) if row.result else None,
    }


def for_agent(db: Session, caller: Caller, approval_id: str) -> dict[str, Any]:
    row = db.get(AiApproval, approval_id)
    if row is None or row.home_id != caller.home_id or row.key_id != caller.key.id:
        raise AiError(404, "no such request")
    _expire(db, row)
    return approval_out(row)


def listing(db: Session, home_id: str, user_id: str) -> dict[str, Any]:
    """Settings > AI Agents > Requests: those waiting (and whether this
    person may decide each), then the latest decided."""
    _expire_home(db, home_id)
    role = role_in(db, user_id, home_id)
    rows = db.scalars(
        select(AiApproval)
        .where(AiApproval.home_id == home_id)
        .order_by(AiApproval.created_at.desc())
        .limit(HISTORY + 50)
    ).all()
    deciders = {r.decided_by for r in rows if r.decided_by}
    names = {
        u.id: u.name or u.email
        for u in db.scalars(select(User).where(User.id.in_(deciders)))
    }
    waiting = [r for r in rows if r.status == "pending"]
    done = [r for r in rows if r.status != "pending"][:HISTORY]
    return {
        "pending": [
            {**approval_out(r), "can_decide": may_decide(role, r.kind)} for r in waiting
        ],
        "history": [approval_out(r, names) for r in done],
    }


def notices(db: Session, user_id: str, home_id: str) -> list[dict[str, Any]]:
    """The bell's standing items: one per request waiting that this person
    may decide."""
    if not integration_enabled(db, home_id, ai_access.INTEGRATION):
        return []
    role = role_in(db, user_id, home_id)
    if role is None or role == GUEST_ROLE:
        return []
    _expire_home(db, home_id)
    rows = db.scalars(
        select(AiApproval)
        .where(AiApproval.home_id == home_id, AiApproval.status == "pending")
        .order_by(AiApproval.created_at)
    ).all()
    return [
        {
            "id": f"ai-{r.id}",
            "kind": "ai",
            "title": f"{r.key_name} asks to {r.summary}",
            "body": "An AI agent's request: nothing happens unless someone approves it.",
            "at": _aware(r.created_at).isoformat(),
            "expires_at": _aware(r.expires_at).isoformat(),
            "new": True,
            "sticky": True,
            "approval_id": r.id,
            "approval_kind": r.kind,
        }
        for r in rows
        if may_decide(role, r.kind)
    ]


# ------------------------------------------------------------ deciding


def _still_allowed(db: Session, row: AiApproval) -> str | None:
    """Why it may no longer run (None: it may)."""
    from app import ai_actions

    key = db.get(AiKey, row.key_id) if row.key_id else None
    if key is None:
        return "the agent's key was deleted"
    if key.expires_at is not None and _aware(key.expires_at) <= utcnow():
        return "the agent's key has expired"
    if not integration_enabled(db, row.home_id, ai_access.INTEGRATION):
        return "Home AI is turned off"
    caller = Caller(key, row.home_id, ai_access.settings_for(db, row.home_id), None)
    denied = ("never", "read only")
    if row.kind == "device":
        device = db.get(Device, row.target_id)
        if device is None or not ai_actions._visible(caller, device):  # noqa: SLF001
            return "the key may no longer use this device"
        if caller.rule_for(device.type, row.command) in denied:
            return "the rules no longer let agents do this"
    elif row.kind == "group":
        from app import ai_groups

        group = db.get(DeviceGroup, row.target_id)
        if group is None or group.home_id != row.home_id:
            return "the group was removed"
        if ai_groups.group_rule(db, caller, group, row.command) in denied:
            return "the rules no longer let agents do this to the group"
    elif row.kind == "scene":
        scene = db.get(Scene, row.target_id)
        if scene is None or scene.home_id != row.home_id:
            return "the scene was removed"
        if ai_actions.scene_rule(db, caller, scene) in denied:
            return "the rules no longer let agents run this scene"
    elif row.kind == "away":
        if not key.can_control or caller.rules["away_mode"] in denied:
            return "the rules no longer let agents switch Away Mode"
    elif not key.can_control or caller.rules["guests"] in denied:
        return "the rules no longer let agents invite guests"
    return None


def decide(
    db: Session,
    home_id: str,
    approval_id: str,
    approve: bool,
    user: User,
    request: Request,
) -> tuple[AiApproval, dict[str, Any]]:
    """(the request, what only the decider sees: an invite's code)."""
    from app import ai_actions
    from app.routes.members import make_enrollment

    row = db.get(AiApproval, approval_id)
    if row is None or row.home_id != home_id:
        raise AiError(404, "no such request")
    if not may_decide(role_in(db, user.id, home_id), row.kind):
        raise AiError(403, "only an admin can decide this request")
    _expire(db, row)
    taken = db.execute(
        update(AiApproval)
        .where(AiApproval.id == row.id, AiApproval.status == "pending")
        .values(
            status="approved" if approve else "denied",
            decided_at=utcnow(),
            decided_by=user.id,
        )
    )
    db.commit()
    db.refresh(row)
    if getattr(taken, "rowcount", 0) != 1:
        raise AiError(409, f"this request is {row.status} already")
    extra: dict[str, Any] = {}
    if approve:
        reason = _still_allowed(db, row)
        if reason is not None:
            row.status, row.result = "failed", json.dumps({"reason": reason})
        else:
            payload = json.loads(row.payload or "{}")
            try:
                if row.kind == "invite":
                    made = make_enrollment(
                        db,
                        home_id,
                        payload["email"],
                        payload.get("name"),
                        GUEST_ROLE,
                        user.id,
                        request,
                    )
                    extra = {
                        "enrollment_code": made["enrollment_code"],
                        "emailed": made["emailed"],
                    }
                    result: dict[str, Any] = {
                        "status": "done",
                        "invited": payload["email"],
                    }
                else:
                    result = ai_actions.run_action(
                        db,
                        home_id,
                        row.key_name,
                        None,
                        user.id,
                        row.kind,
                        row.target_id,
                        row.command,
                        payload,
                    )
                row.status, row.result = "done", json.dumps(result, default=str)
            except AiError as error:
                row.status, row.result = "failed", json.dumps({"reason": error.reason})
            except HTTPException as error:
                row.status, row.result = (
                    "failed",
                    json.dumps({"reason": str(error.detail)}),
                )
        db.commit()
    record_event(
        db,
        "ai_approval_decided",
        user_id=user.id,
        home_id=home_id,
        details={"agent": row.key_name, "summary": row.summary, "status": row.status},
    )
    return row, extra
