"""Settings > Integrations > Ecowitt, Ambient Weather, WeatherFlow Tempest
(app/weather_home.py): the stations heard on the home network, add one
(its name and units), change its units, remove it (admins)."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import announce, weather_home, weather_watch
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.features import integration_enabled
from app.models import Role, User
from app.weather_home import WeatherError

router = APIRouter(
    prefix="/api/v1/homes/{home_id}/integrations/weather/{brand}", tags=["weather"]
)
Brand = Literal["ecowitt", "ambient_weather", "tempest"]
Units = Literal["imperial", "metric"]


class StationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=60)
    units: Units = "imperial"


class UnitsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    units: Units


def _admin(db: Session, user: User, home_id: str, brand: str) -> None:
    require_role(db, user.id, home_id, Role.ADMIN)
    if not integration_enabled(db, home_id, brand):
        raise HTTPException(409, "turn this integration on first")


def _audit(
    db: Session, request: Request, user: User, home_id: str, kind: str, brand: str
) -> None:
    record_event(
        db,
        kind,
        user_id=user.id,
        home_id=home_id,
        ip_address=client_ip(request),
        details={"integration": brand},
    )


@router.get("")
def overview(
    home_id: str,
    brand: Brand,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    out = weather_home.overview(db, home_id, brand)
    # This server's address as the stations see it (for their setup), when
    # the admin is on the home network too.
    browser = client_ip(request) or ""
    out["address"] = None
    if weather_watch.at_home(browser):
        try:
            out["address"] = announce.own_address(browser)
        except OSError:
            pass
    return out


@router.post("/stations", dependencies=[Depends(require_csrf)])
def add(
    home_id: str,
    brand: Brand,
    body: StationIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _admin(db, user, home_id, brand)
    try:
        weather_home.add(
            db, home_id, brand, body.key, " ".join(body.name.split()), body.units
        )
    except WeatherError as error:
        raise HTTPException(error.status_code, error.reason) from None
    _audit(db, request, user, home_id, "weather_station_added", brand)
    return weather_home.overview(db, home_id, brand)


@router.put("/stations/{device_id}", dependencies=[Depends(require_csrf)])
def units(
    home_id: str,
    brand: Brand,
    device_id: str,
    body: UnitsIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _admin(db, user, home_id, brand)
    try:
        weather_home.set_units(db, home_id, brand, device_id, body.units)
    except WeatherError as error:
        raise HTTPException(error.status_code, error.reason) from None
    return weather_home.overview(db, home_id, brand)


@router.delete("/stations/{device_id}", dependencies=[Depends(require_csrf)])
def remove(
    home_id: str,
    brand: Brand,
    device_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    try:
        weather_home.remove(db, home_id, brand, device_id)
    except WeatherError as error:
        raise HTTPException(error.status_code, error.reason) from None
    _audit(db, request, user, home_id, "weather_station_removed", brand)
    return weather_home.overview(db, home_id, brand)
