"""Inputs (app/inputs.py): their settings and list (admins, Admin >
Schedules and Scenes > Inputs), and the address network modules call."""

import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy.orm import Session

from app import input_watch, inputs
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.models import InputTrigger, Role, User

router = APIRouter(prefix="/api/v1/homes/{home_id}/inputs", tags=["inputs"])
hooks = APIRouter(prefix="/api/v1/hooks/input", tags=["inputs"])

HOOK_LIMIT = 30  # calls a minute, per input
_calls: dict[str, list[float]] = {}

Text = Annotated[str, Field(max_length=255)]


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    webhook_enabled: StrictBool | None = None
    mqtt_enabled: StrictBool | None = None
    wired_enabled: StrictBool | None = None
    mqtt_host: (
        Annotated[str, Field(max_length=255, pattern=r"^$|^[A-Za-z0-9.\-:\[\]]+$")]
        | None
    ) = None
    mqtt_port: Annotated[StrictInt, Field(ge=1, le=65535)] | None = None
    mqtt_username: Text | None = None
    mqtt_password: Text | None = None  # "" removes it
    mqtt_tls: StrictBool | None = None
    wired_chip: Annotated[str, Field(pattern=r"^/dev/gpiochip[0-9]{1,2}$")] | None = (
        None
    )


class InputIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=100)]
    source: Literal["webhook", "mqtt", "wired"]
    enabled: StrictBool = True
    room: Annotated[str, Field(max_length=100)] | None = None
    topic: Annotated[str, Field(max_length=255, pattern=r"^[^#+\x00]+$")] | None = None
    on_payload: Annotated[str, Field(min_length=1, max_length=64)] = "ON"
    off_payload: Annotated[str, Field(min_length=1, max_length=64)] = "OFF"
    line: Annotated[StrictInt, Field(ge=0, le=511)] | None = None
    active_low: StrictBool = True
    on_scene_id: str | None = None
    off_scene_id: str | None = None
    alert: StrictBool = True


class TestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    triggered: StrictBool


def _problem(error: inputs.InputError) -> HTTPException:
    return HTTPException(error.status_code, error.reason)


def _get(db: Session, home_id: str, input_id: str) -> InputTrigger:
    trigger = db.get(InputTrigger, input_id)
    if trigger is None or trigger.home_id != home_id:
        raise HTTPException(404, "Not found")
    return trigger


@router.get("")
def list_inputs(
    home_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    return {
        "settings": inputs.settings_out(db, home_id),
        "status": input_watch.status(home_id),
        "inputs": [inputs.out(t) for t in inputs.listed(db, home_id)],
        "hook_path": inputs.WEBHOOK_PATH,
    }


@router.put("/settings", dependencies=[Depends(require_csrf)])
def put_settings(
    home_id: str,
    body: SettingsIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    try:
        saved = inputs.save_settings(db, home_id, body.model_dump(exclude_unset=True))
    except inputs.InputError as error:
        raise _problem(error) from None
    shown = body.model_dump(exclude_unset=True, exclude={"mqtt_password"})
    record_event(
        db,
        "input_settings_saved",
        user_id=user.id,
        home_id=home_id,
        ip_address=client_ip(request),
        details=shown,
    )
    return saved


@router.post("", status_code=201, dependencies=[Depends(require_csrf)])
def create_input(
    home_id: str,
    body: InputIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    try:
        trigger, token = inputs.save(db, home_id, body.model_dump())
    except inputs.InputError as error:
        raise _problem(error) from None
    record_event(
        db,
        "input_saved",
        user_id=user.id,
        home_id=home_id,
        ip_address=client_ip(request),
        details={"input": trigger.name, "source": trigger.source},
    )
    return {**inputs.out(trigger), "token": token}


@router.put("/{input_id}", dependencies=[Depends(require_csrf)])
def change_input(
    home_id: str,
    input_id: str,
    body: InputIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    trigger = _get(db, home_id, input_id)
    try:
        trigger, token = inputs.save(db, home_id, body.model_dump(), trigger)
    except inputs.InputError as error:
        raise _problem(error) from None
    record_event(
        db,
        "input_saved",
        user_id=user.id,
        home_id=home_id,
        ip_address=client_ip(request),
        details={"input": trigger.name, "source": trigger.source},
    )
    return {**inputs.out(trigger), "token": token}


@router.post("/{input_id}/new-url", dependencies=[Depends(require_csrf)])
def new_url(
    home_id: str,
    input_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """A new secret address for a URL input (the old one stops working)."""
    require_role(db, user.id, home_id, Role.ADMIN)
    trigger = _get(db, home_id, input_id)
    if trigger.source != "webhook":
        raise HTTPException(409, "only URL inputs have an address")
    token = inputs.new_token(trigger)
    db.commit()
    record_event(
        db,
        "input_url_changed",
        user_id=user.id,
        home_id=home_id,
        ip_address=client_ip(request),
        details={"input": trigger.name},
    )
    return {**inputs.out(trigger), "token": token}


@router.post("/{input_id}/test", dependencies=[Depends(require_csrf)])
def test_input(
    home_id: str,
    input_id: str,
    body: TestIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Act as if the input triggered (or cleared): runs its scene, alerts."""
    require_role(db, user.id, home_id, Role.ADMIN)
    trigger = _get(db, home_id, input_id)
    changed = inputs.change(db, trigger, body.triggered, "test")
    return {**inputs.out(trigger), "changed": changed}


@router.delete("/{input_id}", status_code=204, dependencies=[Depends(require_csrf)])
def delete_input(
    home_id: str,
    input_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> None:
    require_role(db, user.id, home_id, Role.ADMIN)
    trigger = _get(db, home_id, input_id)
    name = trigger.name
    inputs.remove(db, trigger)
    record_event(
        db,
        "input_removed",
        user_id=user.id,
        home_id=home_id,
        ip_address=client_ip(request),
        details={"input": name},
    )


def _hook(token: str, state: str, db: Session) -> dict[str, Any]:
    """A network module's call. Only the secret address: no login, no CSRF."""
    if len(token) < 30 or len(token) > 100:
        raise HTTPException(404, "Not found")
    trigger = inputs.by_token(db, token)
    if trigger is None or not inputs.settings_for(db, trigger.home_id).webhook_enabled:
        raise HTTPException(404, "Not found")
    now = time.monotonic()
    recent = [t for t in _calls.get(trigger.id, []) if now - t < 60]
    if len(recent) >= HOOK_LIMIT:
        raise HTTPException(429, "Too many calls")
    _calls[trigger.id] = recent + [now]
    changed = inputs.change(db, trigger, state == "on", "url")
    return {"input": "Triggered" if trigger.triggered else "Clear", "changed": changed}


@hooks.get("/{token}/{state}")
def hook_get(
    token: str, state: Literal["on", "off"], db: Session = Depends(get_db)
) -> dict[str, Any]:
    return _hook(token, state, db)


@hooks.post("/{token}/{state}")
def hook_post(
    token: str, state: Literal["on", "off"], db: Session = Depends(get_db)
) -> dict[str, Any]:
    return _hook(token, state, db)
