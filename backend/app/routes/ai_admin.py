"""Settings > AI Agents (shown while the Home AI integration is on): the
requests waiting for approval and those decided (operators and admins:
app/ai_requests.py), then, for admins, what agents may do in this home
(each kind of action, each command, the cameras), their API keys, and what
agents did lately (app/ai_access.py, app/ai_actions.py)."""

import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ai_access, ai_requests
from app.ai_access import CATEGORIES, CATEGORY_RULES, HIDDEN_TYPES, RULES, AiError
from app.ai_commands import COMMANDS
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.features import integration_enabled
from app.models import AiKey, AuditEvent, Device, Role, User, utcnow

router = APIRouter(prefix="/api/v1/homes/{home_id}/ai", tags=["ai"])
Rule = Literal["allow", "approve", "never"]
ACTIVITY = (
    "ai_action",
    "ai_denied",
    "ai_approval_asked",
    "ai_approval_decided",
    "ai_approval_expired",
    "ai_key_created",
    "ai_key_changed",
    "ai_key_deleted",
    "ai_settings_changed",
)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: dict[str, Rule] | None = None
    command_rules: dict[str, Rule] | None = Field(default=None, max_length=100)
    cameras: list[str] | None = Field(default=None, max_length=100)
    all_cameras: StrictBool | None = None
    approval_minutes: int | None = Field(default=None, ge=1, le=60)
    rate_per_minute: int | None = Field(default=None, ge=1, le=600)
    mcp: StrictBool | None = None
    rest: StrictBool | None = None


class KeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)
    can_control: StrictBool = False
    devices: list[str] | None = Field(default=None, max_length=500)
    networks: list[str] = Field(default_factory=lambda: ["home"], max_length=20)
    signed: StrictBool = False
    public_key: str | None = Field(default=None, max_length=400)
    expires_days: int | None = Field(default=None, ge=1, le=3650)


class KeyChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=60)
    can_control: StrictBool | None = None
    devices: list[str] | None = Field(default=None, max_length=500)
    all_devices: StrictBool | None = None
    networks: list[str] | None = Field(default=None, max_length=20)
    expires_days: int | None = Field(default=None, ge=0, le=3650)  # 0: never


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: StrictBool


def _aware(when: datetime | None) -> str | None:
    if when is None:
        return None
    return (when if when.tzinfo else when.replace(tzinfo=UTC)).isoformat()


def _admin(db: Session, user: User, home_id: str, change: bool = True) -> None:
    require_role(db, user.id, home_id, Role.ADMIN)
    if change and not integration_enabled(db, home_id, ai_access.INTEGRATION):
        raise HTTPException(409, "turn the Home AI integration on first")


def _audit(
    db: Session, request: Request, user: User, home_id: str, kind: str, **details: Any
) -> None:
    record_event(
        db,
        kind,
        user_id=user.id,
        home_id=home_id,
        ip_address=client_ip(request),
        details=details or None,
    )


def key_out(key: AiKey) -> dict[str, Any]:
    expires = _aware(key.expires_at)
    return {
        "id": key.id,
        "name": key.name,
        "shown": f"shk_{key.prefix}_…",
        "can_control": bool(key.can_control),
        "devices": json.loads(key.devices) if key.devices is not None else None,
        "networks": json.loads(key.networks or '["home"]'),
        "signed": bool(key.public_key),
        "expires_at": expires,
        "expired": bool(expires and datetime.fromisoformat(expires) <= utcnow()),
        "created_at": _aware(key.created_at),
        "last_used_at": _aware(key.last_used_at),
        "last_used_ip": key.last_used_ip,
    }


def _devices(db: Session, home_id: str, ids: list[str] | None) -> str | None:
    if ids is None:
        return None
    found = {
        d.id
        for d in db.scalars(select(Device).where(Device.home_id == home_id))
        if d.type not in HIDDEN_TYPES
    }
    wanted = list(dict.fromkeys(ids))
    if any(i not in found for i in wanted):
        raise HTTPException(422, "devices: only this home's (not cameras)")
    return json.dumps(wanted)


def _key(db: Session, home_id: str, key_id: str) -> AiKey:
    key = db.get(AiKey, key_id)
    if key is None or key.home_id != home_id:
        raise HTTPException(404, "Not found")
    return key


_cameras_seen: dict[str, tuple[float, list[str]]] = {}
CAMERAS_SECONDS = 120  # asked of Frigate at most this often (the page refreshes)


def _frigate_cameras(db: Session, home_id: str) -> list[str]:
    """The cameras to choose from in Permissions (none without Frigate)."""
    from app.frigate_home import FrigateUnavailable, call, client_for_home

    when, found = _cameras_seen.get(home_id, (0.0, []))
    if time.monotonic() - when < CAMERAS_SECONDS:
        return found
    try:
        found = call(client_for_home(db, home_id).cameras)
    except FrigateUnavailable:
        found = []
    _cameras_seen[home_id] = (time.monotonic(), found)
    return found


def overview(db: Session, home_id: str) -> dict[str, Any]:
    keys = db.scalars(
        select(AiKey).where(AiKey.home_id == home_id).order_by(AiKey.created_at)
    )
    activity = db.scalars(
        select(AuditEvent)
        .where(AuditEvent.home_id == home_id, AuditEvent.event_type.in_(ACTIVITY))
        .order_by(AuditEvent.created_at.desc())
        .limit(30)
    )
    shown = db.scalars(
        select(Device).where(Device.home_id == home_id).order_by(Device.name)
    )
    out = {
        "enabled": integration_enabled(db, home_id, ai_access.INTEGRATION),
        "settings": ai_access.settings_out(ai_access.settings_for(db, home_id)),
        "categories": [
            {
                "id": c,
                "label": label,
                "types": list(types),
                "rules": list(CATEGORY_RULES.get(c, RULES)),
            }
            for c, (label, types, _) in CATEGORIES.items()
        ],
        "keys": [key_out(k) for k in keys],
        "commands": COMMANDS,
        "frigate_cameras": _frigate_cameras(db, home_id),
        "activity": [
            {
                "at": _aware(e.created_at),
                "event": e.event_type,
                "details": json.loads(e.details) if e.details else {},
                "ip": e.ip_address,
            }
            for e in activity
        ],
        "devices": [
            {"id": d.id, "name": d.name, "type": d.type, "room": d.room}
            for d in shown
            if d.type not in HIDDEN_TYPES
        ],
        "paths": {"mcp": "/api/v1/ai/mcp", "rest": "/api/v1/ai"},
    }
    db.commit()  # settings made on first look, approvals expired
    return out


@router.get("")
def get_overview(
    home_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.OPERATOR)
    requests = ai_requests.listing(db, home_id, user.id)
    if ai_requests.role_in(db, user.id, home_id) != Role.ADMIN.value:
        db.commit()
        enabled = integration_enabled(db, home_id, ai_access.INTEGRATION)
        return {"admin": False, "enabled": enabled, "requests": requests}
    return {**overview(db, home_id), "admin": True, "requests": requests}


@router.put("/settings", dependencies=[Depends(require_csrf)])
def change_settings(
    home_id: str,
    body: SettingsIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _admin(db, user, home_id)
    changes = body.model_dump(exclude_none=True)
    if changes.pop("all_cameras", False):
        changes["cameras"] = None
    try:
        ai_access.save_settings(db, home_id, changes)
    except AiError as error:
        raise HTTPException(error.status_code, error.reason) from None
    _audit(db, request, user, home_id, "ai_settings_changed", **changes)
    return overview(db, home_id)


@router.post("/keys", status_code=201, dependencies=[Depends(require_csrf)])
def create_key(
    home_id: str,
    body: KeyIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The key (and a made private key) are in this answer only."""
    _admin(db, user, home_id)
    try:
        networks = ai_access.parse_networks(body.networks)
        private_key = None
        public_key = None
        if body.signed and body.public_key:
            public_key = ai_access.public_key_from(body.public_key)
        elif body.signed:
            private_key, public_key = ai_access.new_keypair()
    except AiError as error:
        raise HTTPException(error.status_code, error.reason) from None
    prefix, secret, token = ai_access.new_token()
    key = AiKey(
        home_id=home_id,
        name=" ".join(body.name.split()),
        prefix=prefix,
        secret_hash=ai_access.secret_hash(secret),
        can_control=body.can_control,
        devices=_devices(db, home_id, body.devices),
        networks=json.dumps(networks),
        public_key=public_key,
        expires_at=utcnow() + timedelta(days=body.expires_days)
        if body.expires_days
        else None,
        created_by=user.id,
        created_at=utcnow(),
    )
    db.add(key)
    db.commit()
    _audit(db, request, user, home_id, "ai_key_created", agent=key.name)
    return {"key": key_out(key), "token": token, "private_key": private_key}


@router.put("/keys/{key_id}", dependencies=[Depends(require_csrf)])
def change_key(
    home_id: str,
    key_id: str,
    body: KeyChange,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _admin(db, user, home_id)
    key = _key(db, home_id, key_id)
    if body.name is not None:
        key.name = " ".join(body.name.split())
    if body.can_control is not None:
        key.can_control = body.can_control
    if body.all_devices:
        key.devices = None
    elif body.devices is not None:
        key.devices = _devices(db, home_id, body.devices)
    if body.networks is not None:
        try:
            key.networks = json.dumps(ai_access.parse_networks(body.networks))
        except AiError as error:
            raise HTTPException(error.status_code, error.reason) from None
    if body.expires_days is not None:
        key.expires_at = (
            utcnow() + timedelta(days=body.expires_days) if body.expires_days else None
        )
    db.commit()
    _audit(db, request, user, home_id, "ai_key_changed", agent=key.name)
    return key_out(key)


@router.delete("/keys/{key_id}", dependencies=[Depends(require_csrf)])
def delete_key(
    home_id: str,
    key_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Stops working at once (an admin may do this with the integration off)."""
    _admin(db, user, home_id, change=False)
    key = _key(db, home_id, key_id)
    name = key.name
    db.delete(key)
    db.commit()
    _audit(db, request, user, home_id, "ai_key_deleted", agent=name)
    return {"detail": "Deleted"}


@router.post("/approvals/{approval_id}", dependencies=[Depends(require_csrf)])
def decide(
    home_id: str,
    approval_id: str,
    body: DecisionIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Operators and admins (admins only for Away Mode and guest invites):
    from here or the bell. An invite's code is in this answer only."""
    require_role(db, user.id, home_id, Role.OPERATOR)
    if not integration_enabled(db, home_id, ai_access.INTEGRATION):
        raise HTTPException(409, "turn the Home AI integration on first")
    try:
        row, extra = ai_requests.decide(
            db, home_id, approval_id, body.approve, user, request
        )
    except AiError as error:
        raise HTTPException(error.status_code, error.reason) from None
    return {**ai_requests.approval_out(row), "id": row.id, **extra}
