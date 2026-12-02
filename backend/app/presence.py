"""Presence: who is home, and Away Mode on when everyone has left.

Each person (Admin > Schedules and Scenes > Presence) is followed by any
of:
- their phone on the home Wi-Fi: its address (IP, MAC or both; a DHCP
  reservation keeps the IP). app/presence_watch.py looks for it every
  minute; unseen for away_minutes, they count as gone;
- the app's check-in: with "Check in with my phone's location" on (the
  person's own choice), the app open on their phone or tablet sends where
  it is every few minutes; within radius_m of the home's location
  (Admin > Schedules and Scenes) is home. Only home or away is kept, never
  the location. The app only checks in while it is open;
- the manual switch: Home or Away holds until switched back to Auto.

With Auto, the latest news wins: the phone last seen (and, away_minutes
later, gone) or the last check-in. With nothing heard, a person is away.
A phone only counts as gone for time the server was looking for it: after
a restart or an update, it has away_minutes again to be seen (watching_since).

When the last person leaves: Away Mode turns on (auto_away; schedules
pause, those with the condition "Away Mode on" run) and the leave scene
runs. When the first comes back: Away Mode turns off, only if presence
turned it on, and the arrive scene runs. Changes are in the Activity Log.
"""

import ipaddress
import math
import re
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.models import (
    HomeMembership,
    Person,
    PresenceSettings,
    Scene,
    utcnow,
)

MODES = ("auto", "home", "away")
AWAY_MINUTES = (2, 120)
RADIUS_M = (50, 5000)
MAX_PEOPLE = 30
MAC = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")


# Set by app/presence_watch.py when it starts looking for phones.
watching_since: datetime | None = None
# One working-out at a time (the Wi-Fi pass, check-ins and switches run in
# their own threads): an arrival or a leaving runs its scene once.
_updating = threading.Lock()


class PresenceError(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


# ------------------------------------------------------------ settings


def settings_for(db: Session, home_id: str) -> PresenceSettings:
    row = db.get(PresenceSettings, home_id)
    if row is None:
        row = PresenceSettings(
            home_id=home_id, auto_away=False, away_minutes=10, radius_m=150
        )
        db.add(row)
        db.flush()
    return row


def settings_out(row: PresenceSettings) -> dict[str, Any]:
    return {
        "auto_away": bool(row.auto_away),
        "away_minutes": row.away_minutes,
        "radius_m": row.radius_m,
        "arrive_scene_id": row.arrive_scene_id,
        "leave_scene_id": row.leave_scene_id,
    }


def _scene_id(db: Session, home_id: str, scene_id: str | None) -> str | None:
    if not scene_id:
        return None
    scene = db.get(Scene, scene_id)
    if scene is None or scene.home_id != home_id:
        raise PresenceError(422, "no such scene in this home")
    return scene.id


def save_settings(
    db: Session, home_id: str, changes: dict[str, Any]
) -> PresenceSettings:
    row = settings_for(db, home_id)
    if "auto_away" in changes:
        row.auto_away = bool(changes["auto_away"])
    for key, (low, high) in (("away_minutes", AWAY_MINUTES), ("radius_m", RADIUS_M)):
        if key in changes:
            value = changes[key]
            if not isinstance(value, int) or not low <= value <= high:
                raise PresenceError(422, f"{key} must be from {low} to {high}")
            setattr(row, key, value)
    for key in ("arrive_scene_id", "leave_scene_id"):
        if key in changes:
            setattr(row, key, _scene_id(db, home_id, changes[key]))
    db.commit()
    return row


def away_set_by_hand(db: Session, home_id: str) -> None:
    """An admin switched Away Mode: an arrival no longer turns it off."""
    row = db.get(PresenceSettings, home_id)
    if row is not None:
        row.set_away = False


# ------------------------------------------------------------ people


def listed(db: Session, home_id: str) -> list[Person]:
    return list(
        db.scalars(
            select(Person).where(Person.home_id == home_id).order_by(Person.name)
        )
    )


def person_out(person: Person, full: bool) -> dict[str, Any]:
    """full: with the phone's address and the member (admins)."""
    changed = _aware(person.changed_at)
    out: dict[str, Any] = {
        "id": person.id,
        "name": person.name,
        "user_id": person.user_id,
        "mode": person.mode,
        "app_checkin": bool(person.app_checkin),
        "home": bool(person.home),
        "changed_at": changed.isoformat() if changed else None,
        "wifi": bool(person.phone_ip or person.phone_mac),
    }
    if full:
        seen = _aware(person.wifi_seen_at)
        out |= {
            "phone_ip": person.phone_ip,
            "phone_mac": person.phone_mac,
            "wifi_seen_at": seen.isoformat() if seen else None,
        }
    return out


def _phone(body: dict[str, Any]) -> tuple[str | None, str | None]:
    ip = (body.get("phone_ip") or "").strip() or None
    mac = (body.get("phone_mac") or "").strip().upper().replace("-", ":") or None
    if ip is not None:
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            raise PresenceError(422, "the phone's IP address is not valid") from None
        if not address.is_private or address.is_loopback:
            raise PresenceError(
                422, "the phone's IP address must be on the home network"
            )
        ip = str(address)
    if mac is not None and not MAC.match(mac):
        raise PresenceError(422, "the MAC address looks like AA:BB:CC:DD:EE:FF")
    return ip, mac


def save_person(
    db: Session, home_id: str, person: Person | None, body: dict[str, Any]
) -> Person:
    """Add (person None) or change one; raises PresenceError."""
    name = str(body.get("name") or "").strip()
    if not name:
        raise PresenceError(422, "give the person a name")
    user_id = body.get("user_id") or None
    if user_id is not None:
        member = db.scalars(
            select(HomeMembership).where(
                HomeMembership.home_id == home_id, HomeMembership.user_id == user_id
            )
        ).first()
        if member is None:
            raise PresenceError(422, "that account is not in this home")
        taken = db.scalars(
            select(Person).where(Person.home_id == home_id, Person.user_id == user_id)
        ).first()
        if taken is not None and taken is not person:
            raise PresenceError(409, f"that account is already {taken.name}")
    ip, mac = _phone(body)
    if person is None:
        if len(listed(db, home_id)) >= MAX_PEOPLE:
            raise PresenceError(422, f"at most {MAX_PEOPLE} people")
        person = Person(home_id=home_id, mode="auto", home=False, app_checkin=False)
        db.add(person)
    if (person.phone_ip, person.phone_mac) != (ip, mac):
        person.wifi_seen_at = None  # another phone: not seen yet
    person.name, person.user_id = name[:100], user_id
    person.phone_ip, person.phone_mac = ip, mac
    db.flush()
    update(db, home_id)
    return person


def remove_person(db: Session, person: Person) -> None:
    home_id = person.home_id
    db.delete(person)
    db.flush()
    update(db, home_id)


def mine(db: Session, home_id: str, user_id: str) -> Person | None:
    return db.scalars(
        select(Person).where(Person.home_id == home_id, Person.user_id == user_id)
    ).first()


def set_mode(db: Session, person: Person, mode: str, user_id: str | None) -> None:
    if mode not in MODES:
        raise PresenceError(422, "auto, home or away")
    person.mode = mode
    db.flush()
    update(db, person.home_id, user_id=user_id)


# ------------------------------------------------------------ check-in


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Metres between two places (haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(a))


def check_in(
    db: Session, person: Person, latitude: float, longitude: float, accuracy: float
) -> bool | None:
    """Home or away from where the phone is; None when too unsure to say
    (nothing changes). The location itself is not kept."""
    from app import automation

    place = automation.settings_for(db, person.home_id)
    if place.latitude is None or place.longitude is None:
        raise PresenceError(
            409, "the home's location is not set (Admin > Schedules and Scenes)"
        )
    radius = settings_for(db, person.home_id).radius_m
    away = distance_m(place.latitude, place.longitude, latitude, longitude)
    if away <= radius:
        home = True
    elif away - accuracy > radius:
        home = False
    else:
        return None
    person.checkin_home = home
    person.checkin_at = utcnow()
    db.flush()
    update(db, person.home_id, user_id=person.user_id)
    return home


# ------------------------------------------------------------ working it out


def decide(person: Person, away_minutes: int, now: datetime) -> bool:
    """Home or not: the switch, or else the latest news (module notes)."""
    if person.mode == "home":
        return True
    if person.mode == "away":
        return False
    news: list[tuple[datetime, bool]] = []
    seen = _aware(person.wifi_seen_at)
    if seen is not None:
        news.append((seen, True))
        since = max(seen, watching_since) if watching_since else seen
        gone = since + timedelta(minutes=away_minutes)
        if now >= gone:
            news.append((gone, False))
    checked = _aware(person.checkin_at)
    if checked is not None and person.checkin_home is not None:
        news.append((checked, bool(person.checkin_home)))
    if not news:
        return False
    return max(news, key=lambda item: item[0])[1]


def someone_home(db: Session, home_id: str) -> bool:
    return any(p.home for p in listed(db, home_id))


def update(
    db: Session, home_id: str, now: datetime | None = None, user_id: str | None = None
) -> None:
    """Work out who is home; note the changes; then Away Mode and the arrive
    and leave scenes when the home went from someone to no one, or back.
    Commits."""
    with _updating:
        _update(db, home_id, now or utcnow(), user_id)


def _update(db: Session, home_id: str, now: datetime, user_id: str | None) -> None:
    from app import automation

    row = settings_for(db, home_id)
    db.refresh(row)  # what the last working-out left
    people = listed(db, home_id)
    for person in people:
        home = decide(person, row.away_minutes, now)
        if home != bool(person.home):
            person.home = home
            person.changed_at = now
            record_event(
                db,
                "presence_changed",
                user_id=user_id,
                home_id=home_id,
                details={"person": person.name, "home": home},
            )
    anyone = any(p.home for p in people) if people else None
    before, row.someone_home = row.someone_home, anyone
    db.commit()
    if before is None or anyone is None or before == anyone:
        return
    schedules = automation.settings_for(db, home_id)
    if anyone:
        scene_id = row.arrive_scene_id
        if row.set_away:
            schedules.paused = False
            row.set_away = False
            record_event(db, "away_mode_auto", home_id=home_id, details={"on": False})
    else:
        scene_id = row.leave_scene_id
        if row.auto_away and not schedules.paused:
            schedules.paused = True
            row.set_away = True
            record_event(db, "away_mode_auto", home_id=home_id, details={"on": True})
    db.commit()
    scene = db.get(Scene, scene_id) if scene_id else None
    if scene is not None and scene.home_id == home_id:
        why = "someone came home" if anyone else "everyone left"
        automation.run_scene(db, scene, None, f"presence: {why}")
        db.commit()


def homes_with_people(db: Session) -> list[str]:
    return list(db.scalars(select(Person.home_id).distinct()))
