"""Settings > Integrations > Shelly (app/shelly_home.py): the devices, Find
Shelly devices on my network, and Add by address (operators)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import shelly_home
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.features import integration_enabled
from app.models import Role, User
from app.shelly_home import ShellyUnavailable

router = APIRouter(
    prefix="/api/v1/homes/{home_id}/integrations/shelly", tags=["shelly"]
)


class HostIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(min_length=7, max_length=15)


def _allowed(db: Session, user: User, home_id: str) -> None:
    require_role(db, user.id, home_id, Role.OPERATOR)
    if not integration_enabled(db, home_id, shelly_home.INTEGRATION):
        raise HTTPException(409, "turn Shelly on first")


def _audit(
    db: Session, request: Request, user: User, home_id: str, **details: Any
) -> None:
    record_event(
        db,
        "shelly_devices_added",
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
        "devices": [shelly_home.device_out(d) for d in shelly_home.listed(db, home_id)]
    }


@router.post("/discover", dependencies=[Depends(require_csrf)])
def discover(
    home_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    _allowed(db, user, home_id)
    try:
        found = shelly_home.discover(db, home_id)
    except ShellyUnavailable as error:
        raise HTTPException(error.status_code, error.reason) from None
    _audit(db, request, user, home_id, **found)
    return found


@router.post("/devices", status_code=201, dependencies=[Depends(require_csrf)])
def add(
    home_id: str,
    body: HostIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    _allowed(db, user, home_id)
    try:
        devices = shelly_home.add(db, home_id, body.host)
    except ShellyUnavailable as error:
        raise HTTPException(error.status_code, error.reason) from None
    _audit(db, request, user, home_id, host=body.host)
    return [shelly_home.device_out(d) for d in devices]
