"""Settings > Integrations > WiZ and Govee (app/lan_lights.py): the lights
found, Find lights on my network, and Add by address (operators)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import lan_lights
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.features import integration_enabled
from app.lan_lights import LanLightsUnavailable
from app.models import Role, User


class HostIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(min_length=7, max_length=15)


def _router(brand: str) -> APIRouter:
    router = APIRouter(
        prefix=f"/api/v1/homes/{{home_id}}/integrations/{brand}", tags=[brand]
    )

    def allowed(db: Session, user: User, home_id: str) -> None:
        require_role(db, user.id, home_id, Role.OPERATOR)
        if not integration_enabled(db, home_id, brand):
            raise HTTPException(409, f"turn {lan_lights.BRANDS[brand]} on first")

    def audit(
        db: Session, request: Request, user: User, home_id: str, **details: Any
    ) -> None:
        record_event(
            db,
            f"{brand}_devices_added",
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
        devices = lan_lights.listed(db, home_id, brand)
        return {"devices": [lan_lights.device_out(d) for d in devices]}

    @router.post("/discover", dependencies=[Depends(require_csrf)])
    def discover(
        home_id: str,
        request: Request,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, int]:
        allowed(db, user, home_id)
        try:
            found = lan_lights.discover(db, home_id, brand)
        except LanLightsUnavailable as error:
            raise HTTPException(error.status_code, error.reason) from None
        audit(db, request, user, home_id, **found)
        return found

    @router.post("/devices", status_code=201, dependencies=[Depends(require_csrf)])
    def add(
        home_id: str,
        body: HostIn,
        request: Request,
        user: User = Depends(current_user),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        allowed(db, user, home_id)
        try:
            device = lan_lights.add(db, home_id, brand, body.host)
        except LanLightsUnavailable as error:
            raise HTTPException(error.status_code, error.reason) from None
        audit(db, request, user, home_id, host=body.host)
        return lan_lights.device_out(device)

    return router


routers = [_router(brand) for brand in lan_lights.BRANDS]
