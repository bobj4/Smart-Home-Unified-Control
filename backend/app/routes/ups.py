"""Settings > Integrations > UPS (NUT) (app/ups_home.py): upsd's address,
the UPS's name and an optional login (admins)."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import ups_home
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.features import integration_enabled
from app.models import Role, User
from app.ups_home import UpsUnavailable

router = APIRouter(prefix="/api/v1/homes/{home_id}/integrations/ups", tags=["ups"])


class UpsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: str = Field(min_length=1, max_length=253, pattern=r"^[A-Za-z0-9.\-:]+$")
    port: int = Field(default=3493, ge=1, le=65535)
    ups: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9._\-]*$")
    username: str | None = Field(default=None, max_length=64)
    password: str | None = Field(default=None, max_length=200)


def _audit(db: Session, request: Request, user: User, home_id: str, kind: str) -> None:
    record_event(
        db, kind, user_id=user.id, home_id=home_id, ip_address=client_ip(request)
    )


@router.get("/nut")
def overview(
    home_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    try:
        return ups_home.overview(db, home_id)
    except UpsUnavailable as error:
        raise HTTPException(error.status_code, error.reason) from None


@router.put("/nut", dependencies=[Depends(require_csrf)])
def save(
    home_id: str,
    body: UpsIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    if not integration_enabled(db, home_id, ups_home.INTEGRATION):
        raise HTTPException(409, "turn UPS (NUT) on first")
    try:
        out = ups_home.save(db, home_id, body.model_dump())
    except UpsUnavailable as error:
        raise HTTPException(error.status_code, error.reason) from None
    _audit(db, request, user, home_id, "ups_saved")
    return out


@router.delete("/nut", dependencies=[Depends(require_csrf)])
def remove(
    home_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_role(db, user.id, home_id, Role.ADMIN)
    ups_home.remove(db, home_id)
    _audit(db, request, user, home_id, "ups_removed")
    return {"detail": "Removed"}
