"""Settings > Integrations > Sonos (app/sonos_home.py): the speakers, Find
speakers on my network, Add by address (operators), and the announcement
settings: the Piper server and the volume (admins); Test announcement."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import sonos_home
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.features import integration_enabled
from app.models import Device, Role, User
from app.sonos_home import SonosUnavailable

router = APIRouter(prefix="/api/v1/homes/{home_id}/integrations/sonos", tags=["sonos"])


class HostIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(min_length=7, max_length=15)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    piper_host: str | None = Field(default=None, max_length=253)
    piper_port: int = Field(default=10200, ge=1, le=65535)
    volume: int = Field(default=40, ge=5, le=100)


class TestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str = Field(min_length=1, max_length=36)
    text: str = Field(default="This is a test announcement.", max_length=300)


def _fail(error: SonosUnavailable) -> HTTPException:
    return HTTPException(error.status_code, error.reason)


def _on(db: Session, home_id: str) -> None:
    if not integration_enabled(db, home_id, sonos_home.INTEGRATION):
        raise HTTPException(409, "turn Sonos on first")


def _audit(
    db: Session, request: Request, user: User, home_id: str, kind: str, **details: Any
) -> None:
    record_event(
        db,
        kind,
        user_id=user.id,
        home_id=home_id,
        ip_address=client_ip(request),
        details=details,
    )


@router.get("")
def overview(
    home_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.OPERATOR)
    return {
        "devices": [sonos_home.device_out(d) for d in sonos_home.listed(db, home_id)],
        "settings": sonos_home.settings(db, home_id),
    }


@router.post("/discover", dependencies=[Depends(require_csrf)])
def discover(
    home_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    require_role(db, user.id, home_id, Role.OPERATOR)
    _on(db, home_id)
    try:
        found = sonos_home.discover(db, home_id)
    except SonosUnavailable as error:
        raise _fail(error) from None
    _audit(db, request, user, home_id, "sonos_devices_added", **found)
    return found


@router.post("/devices", status_code=201, dependencies=[Depends(require_csrf)])
def add(
    home_id: str,
    body: HostIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.OPERATOR)
    _on(db, home_id)
    try:
        device = sonos_home.add(db, home_id, body.host)
    except SonosUnavailable as error:
        raise _fail(error) from None
    _audit(db, request, user, home_id, "sonos_devices_added", host=body.host)
    return sonos_home.device_out(device)


@router.put("/settings", dependencies=[Depends(require_csrf)])
def save_settings(
    home_id: str,
    body: SettingsIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    _on(db, home_id)
    try:
        saved = sonos_home.save_settings(db, home_id, body.model_dump())
    except SonosUnavailable as error:
        raise _fail(error) from None
    _audit(db, request, user, home_id, "sonos_settings_changed", **saved)
    return saved


@router.post("/test", dependencies=[Depends(require_csrf)])
def test_announcement(
    home_id: str,
    body: TestIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Play a test announcement on one speaker."""
    require_role(db, user.id, home_id, Role.OPERATOR)
    _on(db, home_id)
    device = db.get(Device, body.device_id)
    if device is None or device.home_id != home_id or device.integration != "sonos":
        raise HTTPException(404, "Not found")
    try:
        sonos_home.send_command(db, device, "announce", {"text": body.text}, {})
    except SonosUnavailable as error:
        raise _fail(error) from None
    return {"detail": "Playing"}
