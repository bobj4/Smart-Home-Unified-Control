"""Presence (app/presence.py): everyone in the home but guests sees who is
home; admins add people and set the settings; each person (or an admin)
flips their own Home / Away / Auto switch; the app checks in for the
member a person belongs to."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session

from app import automation, presence
from app.audit import record_event
from app.authorization import require_role
from app.db_config import get_db
from app.dependencies import client_ip, current_user, require_csrf
from app.models import Person, Role, User
from app.presence import PresenceError

router = APIRouter(prefix="/api/v1/homes/{home_id}/presence", tags=["presence"])


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    auto_away: StrictBool | None = None
    away_minutes: int | None = Field(default=None, ge=2, le=120)
    radius_m: int | None = Field(default=None, ge=50, le=5000)
    arrive_scene_id: str | None = Field(default=None, max_length=36)
    leave_scene_id: str | None = Field(default=None, max_length=36)


class PersonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    user_id: str | None = Field(default=None, max_length=36)
    phone_ip: str | None = Field(default=None, max_length=45)
    phone_mac: str | None = Field(default=None, max_length=17)


class ModeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["auto", "home", "away"]


class CheckInSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: StrictBool


class CheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy: float = Field(ge=0, le=10_000)


def _fail(error: PresenceError) -> HTTPException:
    return HTTPException(error.status_code, error.reason)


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


def _is_admin(db: Session, user: User, home_id: str) -> bool:
    try:
        require_role(db, user.id, home_id, Role.ADMIN)
    except HTTPException:
        return False
    return True


def _person(db: Session, home_id: str, person_id: str) -> Person:
    person = db.get(Person, person_id)
    if person is None or person.home_id != home_id:
        raise HTTPException(404, "Not found")
    return person


def overview_out(db: Session, home_id: str, user: User) -> dict[str, Any]:
    admin = _is_admin(db, user, home_id)
    row = presence.settings_for(db, home_id)
    me = presence.mine(db, home_id, user.id)
    db.commit()
    return {
        "settings": presence.settings_out(row),
        "people": [presence.person_out(p, admin) for p in presence.listed(db, home_id)],
        "me": me.id if me else None,
        "someone_home": presence.someone_home(db, home_id),
        "away_mode": bool(automation.settings_for(db, home_id).paused),
        "location_set": automation.settings_for(db, home_id).latitude is not None,
        "can_admin": admin,
    }


@router.get("")
def overview(
    home_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict[str, Any]:
    require_role(db, user.id, home_id)
    return overview_out(db, home_id, user)


@router.put("/settings", dependencies=[Depends(require_csrf)])
def change_settings(
    home_id: str,
    body: SettingsIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    changes = body.model_dump(exclude_unset=True)
    try:
        row = presence.save_settings(db, home_id, changes)
    except PresenceError as error:
        db.rollback()
        raise _fail(error) from None
    _audit(db, request, user, home_id, "presence_settings_changed", **changes)
    return presence.settings_out(row)


@router.post("/people", status_code=201, dependencies=[Depends(require_csrf)])
def add_person(
    home_id: str,
    body: PersonIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    try:
        person = presence.save_person(db, home_id, None, body.model_dump())
    except PresenceError as error:
        db.rollback()
        raise _fail(error) from None
    _audit(db, request, user, home_id, "person_added", person_id=person.id)
    return presence.person_out(person, True)


@router.put("/people/{person_id}", dependencies=[Depends(require_csrf)])
def change_person(
    home_id: str,
    person_id: str,
    body: PersonIn,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    require_role(db, user.id, home_id, Role.ADMIN)
    person = _person(db, home_id, person_id)
    try:
        presence.save_person(db, home_id, person, body.model_dump())
    except PresenceError as error:
        db.rollback()
        raise _fail(error) from None
    _audit(db, request, user, home_id, "person_changed", person_id=person.id)
    return presence.person_out(person, True)


@router.delete("/people/{person_id}", dependencies=[Depends(require_csrf)])
def remove_person(
    home_id: str,
    person_id: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    require_role(db, user.id, home_id, Role.ADMIN)
    presence.remove_person(db, _person(db, home_id, person_id))
    _audit(db, request, user, home_id, "person_removed", person_id=person_id)
    return {"detail": "Deleted"}


@router.put("/people/{person_id}/mode", dependencies=[Depends(require_csrf)])
def set_mode(
    home_id: str,
    person_id: str,
    body: ModeIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """The manual switch: the person themself, or an admin."""
    require_role(db, user.id, home_id)
    person = _person(db, home_id, person_id)
    if person.user_id != user.id and not _is_admin(db, user, home_id):
        raise HTTPException(403, "Forbidden")
    presence.set_mode(db, person, body.mode, user.id)
    return overview_out(db, home_id, user)


@router.put("/people/{person_id}/check-in", dependencies=[Depends(require_csrf)])
def set_check_in(
    home_id: str,
    person_id: str,
    body: CheckInSwitch,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Check in from my phone: the person themself only (their location)."""
    require_role(db, user.id, home_id)
    person = _person(db, home_id, person_id)
    if person.user_id != user.id:
        raise HTTPException(403, "Forbidden")
    person.app_checkin = body.on
    db.commit()
    return presence.person_out(person, _is_admin(db, user, home_id))


@router.post("/check-in", dependencies=[Depends(require_csrf)])
def check_in(
    home_id: str,
    body: CheckIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Where the caller's phone is: home or away (the place is not kept)."""
    require_role(db, user.id, home_id)
    person = presence.mine(db, home_id, user.id)
    if person is None:
        raise HTTPException(404, "you are not one of this home's people")
    if not person.app_checkin:
        raise HTTPException(409, "check-in is off (Schedules and Scenes > People)")
    try:
        home = presence.check_in(
            db, person, body.latitude, body.longitude, body.accuracy
        )
    except PresenceError as error:
        raise _fail(error) from None
    return {"home": home, "counted": bool(person.home)}
