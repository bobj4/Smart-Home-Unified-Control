"""Conditions on schedules and scenes: each must hold for it to run.

A condition is {"kind", "state", ...}:
- {"kind": "sun", "state": "up"|"down"} (needs the home's location);
- {"kind": "away_mode", "state": "on"|"off"} (Away Mode: Pause every
  schedule). A schedule with "on" runs while Away Mode pauses the others:
  that is what it is for;
- {"kind": "someone_home", "state": "yes"|"no"} (app/presence.py);
- {"kind": "person", "id": person id, "state": "home"|"away"};
- {"kind": "input", "id": an input's sensor card, "state": "triggered"|"clear"};
- {"kind": "time", "after": "HH:MM", "before": "HH:MM"} (the home's time;
  "22:00" to "06:00" runs over midnight).

A scene whose conditions do not hold is not run, however it is started
(pressed, by a schedule, an input, someone arriving): the run says why. A
person or input since removed never holds.
"""

import json
import re
from datetime import datetime, time
from typing import Any

from sqlalchemy.orm import Session

from app import sun
from app.models import Device, Person, utcnow

MAX_CONDITIONS = 10
TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
STATES = {
    "sun": ("up", "down"),
    "away_mode": ("on", "off"),
    "someone_home": ("yes", "no"),
    "person": ("home", "away"),
    "input": ("triggered", "clear"),
}
# inputs, Zigbee sensors (contact, motion, leak...) and weather stations'
# leak sensors
INPUT_INTEGRATIONS = (
    "url_inputs",
    "mqtt_inputs",
    "wired_inputs",
    "zigbee2mqtt",
    "ecowitt",
    "ambient_weather",
)
SENSOR_INPUTS = ("zigbee2mqtt", "ecowitt", "ambient_weather")  # binary ones only


class ConditionError(ValueError):
    """A condition that does not fit; its text says why."""


def _input_card(db: Session, home_id: str, device_id: str) -> Device | None:
    device = db.get(Device, device_id)
    if (
        device is None
        or device.home_id != home_id
        or device.integration not in INPUT_INTEGRATIONS
        or device.type != "sensor"
    ):
        return None
    if device.integration in SENSOR_INPUTS and not json.loads(
        device.capabilities or "{}"
    ).get("binary"):
        return None  # a thermometer, say: nothing to trigger
    return device


def _person(db: Session, home_id: str, person_id: str) -> Person | None:
    person = db.get(Person, person_id)
    return person if person is not None and person.home_id == home_id else None


def check(
    db: Session, home_id: str, conditions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The conditions, checked: raises ConditionError."""
    if len(conditions) > MAX_CONDITIONS:
        raise ConditionError(f"at most {MAX_CONDITIONS} conditions")
    out: list[dict[str, Any]] = []
    for number, given in enumerate(conditions, start=1):
        kind = given.get("kind")
        if kind == "time":
            after, before = str(given.get("after", "")), str(given.get("before", ""))
            if not TIME.match(after) or not TIME.match(before):
                raise ConditionError(
                    f'condition {number}: times look like "22:00" (24-hour)'
                )
            if after == before:
                raise ConditionError(f"condition {number}: from and to are the same")
            out.append({"kind": "time", "after": after, "before": before})
            continue
        if kind not in STATES:
            raise ConditionError(f"condition {number}: not a condition")
        state = given.get("state")
        if state not in STATES[kind]:
            raise ConditionError(f"condition {number}: {' or '.join(STATES[kind])}")
        item: dict[str, Any] = {"kind": kind, "state": state}
        if kind == "person":
            target = str(given.get("id") or "")
            if _person(db, home_id, target) is None:
                raise ConditionError(f"condition {number}: no such person here")
            item["id"] = target
        elif kind == "input":
            target = str(given.get("id") or "")
            if _input_card(db, home_id, target) is None:
                raise ConditionError(f"condition {number}: no such input here")
            item["id"] = target
        out.append(item)
    return out


def _local(db: Session, home_id: str, now: datetime) -> tuple[Any, datetime]:
    from app import automation

    row = automation.settings_for(db, home_id)
    return row, now.astimezone(automation.zone(row.time_zone))


def _sun_up(db: Session, home_id: str, now: datetime) -> bool | None:
    row, local = _local(db, home_id, now)
    if row.latitude is None or row.longitude is None:
        return None
    rise, sets = sun.times(local.date(), row.latitude, row.longitude)
    if rise is None or sets is None:
        return None
    return rise <= now < sets


def _within(local: datetime, after: str, before: str) -> bool:
    start = time(int(after[:2]), int(after[3:]))
    end = time(int(before[:2]), int(before[3:]))
    now = local.time().replace(second=0, microsecond=0)
    if start < end:
        return start <= now < end
    return now >= start or now < end  # over midnight


def unmet(
    db: Session,
    home_id: str,
    conditions: list[dict[str, Any]],
    now: datetime | None = None,
) -> str | None:
    """None when every condition holds; otherwise why not (the first)."""
    from app import automation, presence

    now = now or utcnow()
    for item in conditions:
        kind, state = item["kind"], item.get("state")
        if kind == "sun":
            up = _sun_up(db, home_id, now)
            if up is None:
                return "the sun: the home's location is not set"
            if up != (state == "up"):
                return "the sun is up" if up else "the sun is down"
        elif kind == "away_mode":
            paused = bool(automation.settings_for(db, home_id).paused)
            if paused != (state == "on"):
                return "Away Mode is on" if paused else "Away Mode is off"
        elif kind == "someone_home":
            anyone = presence.someone_home(db, home_id)
            if anyone != (state == "yes"):
                return "someone is home" if anyone else "no one is home"
        elif kind == "person":
            person = _person(db, home_id, item["id"])
            if person is None:
                return "a person in its conditions was removed"
            if bool(person.home) != (state == "home"):
                return f"{person.name} is {'home' if person.home else 'away'}"
        elif kind == "input":
            card = _input_card(db, home_id, item["id"])
            if card is None:
                return "an input in its conditions was removed"
            shown = json.loads(card.state or "{}").get("input") == "Triggered"
            if shown != (state == "triggered"):
                return f"{card.name} is {'triggered' if shown else 'clear'}"
        elif kind == "time":
            _, local = _local(db, home_id, now)
            if not _within(local, item["after"], item["before"]):
                return f"it is not between {item['after']} and {item['before']}"
    return None


def runs_in_away_mode(conditions: list[dict[str, Any]]) -> bool:
    """A schedule meant for Away Mode runs while it pauses the others."""
    return any(c["kind"] == "away_mode" and c.get("state") == "on" for c in conditions)


def loads(text: str | None) -> list[dict[str, Any]]:
    try:
        found = json.loads(text or "[]")
    except ValueError:
        return []
    return found if isinstance(found, list) else []
