"""Weather stations (Settings > Integrations > Ecowitt, Ambient Weather,
WeatherFlow Tempest): what they send (app/weather_watch.py hears it, app/
weather_stations.py reads it) shown as sensor cards.

- A station is added to a home by an admin, from the stations this server
  has heard lately (heard(): nothing is kept for a station nobody added).
  One home per station.
- Its cards: the station (outdoor readings: temperature, humidity, wind,
  rain, pressure...) and one for each other sensor it reports (indoor,
  channels, soil, leak, air quality), made when first reported. Their
  external_id is the station's key, then ":part" (none for the station's).
- Units: each station's own (imperial or metric), kept on its card.
- A station not heard for OFFLINE_MINUTES: its cards go offline
  (refresh, each pass).
- Leak sensors are inputs (Triggered/Clear) for conditions, and send a
  "leak" alert when they find water.
- Tempest: rain and lightning come per minute; the day's are added up on
  the station card (reset at midnight in the home's time zone).
"""

import json
import threading
import time
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app import db_config, weather_stations
from app.features import integration_enabled
from app.models import Device, utcnow
from app.weather_stations import INTEGRATIONS, TEMPEST, Report

OFFLINE_MINUTES = 10
HEARD_SECONDS = 600  # how long a station not added stays in the list
TOUCH_SECONDS = 60  # a station's card's time, at most this often if nothing changed
MAX_HEARD = 50
_heard: dict[tuple[str, str], dict[str, Any]] = {}
_lock = threading.Lock()


class WeatherError(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


# ------------------------------------------------------------ cards


def _station_cards(db: Session, integration: str, key: str) -> list[Device]:
    found = db.scalars(
        select(Device).where(
            Device.integration == integration,
            or_(Device.external_id == key, Device.external_id.like(f"{key}:%")),
        )
    )
    # (LIKE also takes "_" and "%" in a key as wildcards)
    return [
        d
        for d in found
        if d.external_id == key or (d.external_id or "").startswith(f"{key}:")
    ]


def _caps(device: Device) -> dict[str, Any]:
    try:
        caps = json.loads(device.capabilities or "{}")
    except ValueError:
        return {}
    return caps if isinstance(caps, dict) else {}


def stations(db: Session, home_id: str, integration: str) -> list[Device]:
    """The home's station cards (not their sensors') of this brand."""
    found = db.scalars(
        select(Device).where(
            Device.home_id == home_id, Device.integration == integration
        )
    )
    return [d for d in found if ":" not in (d.external_id or "")]


def _zone(db: Session, home_id: str) -> Any:
    from app import automation

    return automation.zone(automation.settings_for(db, home_id).time_zone)


# ------------------------------------------------------------ heard


def _note_heard(report: Report, address: str) -> None:
    now = time.time()
    with _lock:
        for old in [k for k, v in _heard.items() if v["seen"] < now - HEARD_SECONDS]:
            _heard.pop(old, None)
        if len(_heard) >= MAX_HEARD and (report.integration, report.key) not in _heard:
            return  # a flood of made-up stations: keep the ones there
        _heard[(report.integration, report.key)] = {
            "key": report.key,
            "model": report.model,
            "address": address,
            "seen": now,
            "sensors": sorted(p.name for p in report.parts.values()),
        }


def heard(integration: str) -> list[dict[str, Any]]:
    now = time.time()
    with _lock:
        return [
            {**v, "seen": datetime.fromtimestamp(v["seen"]).astimezone().isoformat()}
            for (brand, _), v in sorted(_heard.items())
            if brand == integration and v["seen"] >= now - HEARD_SECONDS
        ]


def clear_heard() -> None:  # tests
    with _lock:
        _heard.clear()


# ------------------------------------------------------------ receiving


def receive(report: Report, address: str) -> int:
    """A station's report, in its own session: its home's cards updated
    (or the station noted as heard, if nobody added it). Returns how many
    cards changed."""
    with db_config.SessionLocal() as db:
        return store(db, report, address)


def store(db: Session, report: Report, address: str) -> int:
    cards = _station_cards(db, report.integration, report.key)
    station = next((d for d in cards if d.external_id == report.key), None)
    if station is None:
        _note_heard(report, address)
        return 0
    home_id = station.home_id
    if not integration_enabled(db, home_id, report.integration):
        return 0
    caps = _caps(station)
    units = str(caps.get("units") or "imperial")
    if units not in weather_stations.UNITS:
        units = "imperial"
    now = utcnow()
    if report.integration == TEMPEST:
        _add_up(db, home_id, station, caps, report)
    by_part = {(d.external_id or "").partition(":")[2] or "main": d for d in cards}
    changed = 0
    for part_id, part in report.parts.items():
        device = by_part.get(part_id)
        if device is None:
            device = Device(
                home_id=home_id,
                integration=report.integration,
                type="sensor",
                name=f"{station.name} {part.name}"[:100],
                external_id=f"{report.key}:{part_id}",
                capabilities=json.dumps(
                    {
                        "station": report.key,
                        "part": part_id,
                        "binary": "leak" if part.leak is not None else None,
                    }
                ),
                state="{}",
                online=True,
                room=station.room,
            )
            db.add(device)
        old = json.loads(device.state or "{}")
        new = weather_stations.format_part(part, units)
        if part_id == "main" and report.integration == TEMPEST:
            new.update(_day_totals(caps, units))
        if part.leak is not None and new.get("input") != old.get("input"):
            new["since"] = now.isoformat()
        elif "since" in old:
            new["since"] = old["since"]
        quiet = (
            new == old
            and device.online
            and device.last_updated is not None
            and now - _aware(device.last_updated) < timedelta(seconds=TOUCH_SECONDS)
        )
        if quiet:
            continue
        device.state = json.dumps(new)
        device.online = True
        device.last_updated = now
        changed += 1
        if part.leak and old.get("input") != "Triggered":
            _leak_alert(db, home_id, device)
    station.capabilities = json.dumps(
        {**caps, "model": report.model, "address": address}
    )
    db.commit()
    return changed


def _aware(when: datetime) -> datetime:
    from datetime import UTC

    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _add_up(
    db: Session, home_id: str, station: Device, caps: dict[str, Any], report: Report
) -> None:
    """Tempest: the minute's rain and strikes into the day's."""
    today = datetime.now(_zone(db, home_id)).date().isoformat()
    if caps.get("day") != today:
        caps.update(day=today, rain_mm=0.0, strikes=0)
    caps["rain_mm"] = round(float(caps.get("rain_mm") or 0) + report.rain_mm, 3)
    caps["strikes"] = int(caps.get("strikes") or 0) + report.strikes


def _day_totals(caps: dict[str, Any], units: str) -> dict[str, str]:
    rain = float(caps.get("rain_mm") or 0)
    shown = weather_stations.format_part(
        weather_stations.Part(
            "",
            [
                ("rain_today", "rain", rain),
                ("lightning_today", "count", float(caps.get("strikes") or 0)),
            ],
        ),
        units,
    )
    return shown


def _leak_alert(db: Session, home_id: str, device: Device) -> None:
    from app import alerts

    alerts.deliver(
        db,
        home_id,
        "leak",
        f"Water: {device.name}",
        f"{device.name} found water.",
        f"leak-{device.id}-{int(time.time() // 60)}",
    )


# ------------------------------------------------------------ settings


def overview(db: Session, home_id: str, integration: str) -> dict[str, Any]:
    from app import weather_watch

    added = {d.external_id for d in stations(db, home_id, integration)}
    return {
        "integration": integration,
        "name": weather_stations.BRANDS[integration],
        "port": weather_watch.tempest_port()
        if integration == TEMPEST
        else weather_watch.push_port(),
        "path": weather_watch.PUSH_PATH,
        "listening": weather_watch.listening(integration),
        "stations": [
            {
                "id": d.id,
                "key": d.external_id,
                "name": d.name,
                "units": _caps(d).get("units", "imperial"),
                "model": _caps(d).get("model", ""),
                "online": bool(d.online),
                "last_updated": _aware(d.last_updated).isoformat()
                if d.last_updated
                else None,
            }
            for d in stations(db, home_id, integration)
        ],
        "heard": [h for h in heard(integration) if h["key"] not in added],
    }


def add(
    db: Session, home_id: str, integration: str, key: str, name: str, units: str
) -> Device:
    with _lock:
        found = _heard.get((integration, key))
    if found is None:
        raise WeatherError(404, "this server has not heard that station lately")
    if _station_cards(db, integration, key):
        raise WeatherError(
            409, "that station is already added (here or in another home)"
        )
    device = Device(
        home_id=home_id,
        integration=integration,
        type="sensor",
        name=name,
        external_id=key,
        capabilities=json.dumps(
            {
                "station": key,
                "part": "main",
                "units": units,
                "model": found["model"],
                "address": found["address"],
            }
        ),
        state="{}",
        online=True,
    )
    db.add(device)
    db.commit()
    with _lock:
        _heard.pop((integration, key), None)
    return device


def _station(db: Session, home_id: str, integration: str, device_id: str) -> Device:
    device = db.get(Device, device_id)
    if (
        device is None
        or device.home_id != home_id
        or device.integration != integration
        or ":" in (device.external_id or "")
    ):
        raise WeatherError(404, "no such station here")
    return device


def set_units(
    db: Session, home_id: str, integration: str, device_id: str, units: str
) -> Device:
    """Its cards change at its next report."""
    device = _station(db, home_id, integration, device_id)
    device.capabilities = json.dumps({**_caps(device), "units": units})
    db.commit()
    return device


def remove(db: Session, home_id: str, integration: str, device_id: str) -> int:
    """The station and its sensors' cards; returns how many."""
    station = _station(db, home_id, integration, device_id)
    cards = _station_cards(db, integration, station.external_id or "")
    for card in cards:
        db.delete(card)
    db.commit()
    return len(cards)


# ------------------------------------------------------------ each pass


def refresh(db: Session, home_id: str) -> int:
    """Stations not heard for OFFLINE_MINUTES: their cards go offline."""
    from app import weather_watch

    changed = 0
    limit = utcnow() - timedelta(minutes=OFFLINE_MINUTES)
    since = weather_watch.started_at()
    for integration in INTEGRATIONS:
        if not integration_enabled(db, home_id, integration):
            continue
        for station in stations(db, home_id, integration):
            heard_at = _aware(station.last_updated) if station.last_updated else None
            if since is None or since > limit:
                continue  # just started listening: give them time
            if heard_at is not None and heard_at > limit:
                continue
            for card in _station_cards(db, integration, station.external_id or ""):
                if card.online:
                    card.online = False
                    changed += 1
    if changed:
        db.commit()
    return changed
