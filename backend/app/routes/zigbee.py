"""Settings > Integrations > Zigbee2MQTT (app/zigbee2mqtt.py): the broker
(admins), its connection, and letting new Zigbee devices join."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session

from app import zigbee2mqtt
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.features import integration_enabled
from app.models import Role, User
from app.zigbee2mqtt import Zigbee2MqttUnavailable

router = APIRouter(
    prefix="/api/v1/homes/{home_id}/integrations/zigbee2mqtt", tags=["zigbee2mqtt"]
)


class BrokerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=1883, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, max_length=200)
    tls: StrictBool = False
    base: str = Field(default="zigbee2mqtt", min_length=1, max_length=64)


def _fail(error: Zigbee2MqttUnavailable) -> HTTPException:
    return HTTPException(error.status_code, error.reason)


def _audit(db: Session, request: Request, user: User, home_id: str, kind: str) -> None:
    record_event(
        db, kind, user_id=user.id, home_id=home_id, ip_address=client_ip(request)
    )


@router.get("")
def overview(
    home_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.OPERATOR)
    try:
        return zigbee2mqtt.overview(db, home_id)
    except Zigbee2MqttUnavailable as error:
        raise _fail(error) from None


@router.put("/broker", dependencies=[Depends(require_csrf)])
def save_broker(
    home_id: str,
    body: BrokerIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    if not integration_enabled(db, home_id, zigbee2mqtt.INTEGRATION):
        raise HTTPException(409, "turn Zigbee2MQTT on first")
    try:
        zigbee2mqtt.save_broker(db, home_id, body.model_dump())
    except Zigbee2MqttUnavailable as error:
        raise _fail(error) from None
    _audit(db, request, user, home_id, "zigbee2mqtt_broker_saved")
    return zigbee2mqtt.overview(db, home_id)


@router.delete("/broker", dependencies=[Depends(require_csrf)])
def remove_broker(
    home_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    zigbee2mqtt.remove_broker(db, home_id)
    _audit(db, request, user, home_id, "zigbee2mqtt_broker_removed")
    return zigbee2mqtt.overview(db, home_id)


@router.post("/permit-join", dependencies=[Depends(require_csrf)])
def permit_join(
    home_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    """New Zigbee devices may join for about 4 minutes."""
    require_role(db, user.id, home_id, Role.ADMIN)
    try:
        zigbee2mqtt.permit_join(home_id)
    except Zigbee2MqttUnavailable as error:
        raise _fail(error) from None
    _audit(db, request, user, home_id, "zigbee2mqtt_permit_join")
    return {"seconds": 254}
