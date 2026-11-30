"""Inputs: an alarm relay's output (or any contact) that tells the app
something happened. Admin > Schedules and Scenes > Inputs.

Three kinds, each turned on there:
- by URL ("webhook"): a network module (Shelly i4/Uni/Plus, ESPHome...)
  calls the input's secret address, ending /on or /off (GET or POST);
- over MQTT ("mqtt"): a topic on the home's broker; its "on" and "off"
  payloads (app/input_watch.py keeps the connection);
- wired ("wired"): a GPIO line of the server (app/input_watch.py polls it;
  the container needs the chip, docs/INPUTS.md).

Each input shows as a sensor card ("Triggered" or "Clear", and since when),
can run a scene when it triggers and another when it clears, and can alert
("input" alerts, in My Account > Alerts). Each change is in the Activity
Log. The same state twice in a row does nothing.
"""

import hashlib
import json
import secrets
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import credentials
from app.audit import record_event
from app.models import Device, InputSettings, InputTrigger, Scene, utcnow
from app.vault import VaultError

INTEGRATION = "inputs"  # the sensor cards' integration (always on)
SOURCES = ("webhook", "mqtt", "wired")
SOURCE_SWITCH = {
    "webhook": "webhook_enabled",
    "mqtt": "mqtt_enabled",
    "wired": "wired_enabled",
}
MQTT_VAULT = "mqtt_inputs"
WEBHOOK_PATH = "/api/v1/hooks/input/{token}"


class InputError(ValueError):
    def __init__(self, status_code: int, reason: str) -> None:
        super().__init__(reason)
        self.status_code = status_code
        self.reason = reason


def settings_for(db: Session, home_id: str) -> InputSettings:
    row = db.get(InputSettings, home_id)
    if row is None:
        row = InputSettings(
            home_id=home_id,
            webhook_enabled=False,
            mqtt_enabled=False,
            wired_enabled=False,
            mqtt_port=1883,
            mqtt_tls=False,
            wired_chip="/dev/gpiochip0",
        )
    return row


def mqtt_password(db: Session, home_id: str) -> str | None:
    try:
        data = credentials.load(db, home_id, MQTT_VAULT)
    except VaultError:
        return None
    return str(data["password"]) if data and data.get("password") else None


def settings_out(db: Session, home_id: str) -> dict[str, Any]:
    row = settings_for(db, home_id)
    return {
        "webhook_enabled": row.webhook_enabled,
        "mqtt_enabled": row.mqtt_enabled,
        "wired_enabled": row.wired_enabled,
        "mqtt_host": row.mqtt_host,
        "mqtt_port": row.mqtt_port,
        "mqtt_username": row.mqtt_username,
        "mqtt_tls": row.mqtt_tls,
        "mqtt_password_set": mqtt_password(db, home_id) is not None,
        "wired_chip": row.wired_chip,
    }


def save_settings(db: Session, home_id: str, body: dict[str, Any]) -> dict[str, Any]:
    row = settings_for(db, home_id)
    db.add(row)
    for key in (
        "webhook_enabled",
        "mqtt_enabled",
        "wired_enabled",
        "mqtt_host",
        "mqtt_port",
        "mqtt_username",
        "mqtt_tls",
        "wired_chip",
    ):
        if key in body and body[key] is not None:
            setattr(row, key, body[key] if body[key] != "" else None)
    if row.mqtt_enabled and not row.mqtt_host:
        raise InputError(422, "enter the MQTT broker's address")
    if body.get("mqtt_password") is not None:
        try:
            if body["mqtt_password"]:
                credentials.save(
                    db,
                    home_id,
                    MQTT_VAULT,
                    row.mqtt_username or "mqtt",
                    {"password": body["mqtt_password"]},
                )
            else:
                credentials.remove(db, home_id, MQTT_VAULT)
        except VaultError as error:
            raise InputError(409, str(error)) from None
    db.commit()
    return settings_out(db, home_id)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token(trigger: InputTrigger) -> str:
    """A new secret address part for a URL input (the old one stops)."""
    token = secrets.token_urlsafe(32)
    trigger.token_hash = hash_token(token)
    return token


def _scene(db: Session, home_id: str, scene_id: str | None) -> str | None:
    if not scene_id:
        return None
    scene = db.get(Scene, scene_id)
    if scene is None or scene.home_id != home_id:
        raise InputError(422, "no such scene in this home")
    return scene.id


def save(
    db: Session, home_id: str, body: dict[str, Any], trigger: InputTrigger | None = None
) -> tuple[InputTrigger, str | None]:
    """Create or change an input; returns it and, for a new URL input, its
    secret address part (shown once)."""
    source = body.get("source") or (trigger.source if trigger else None)
    if source not in SOURCES:
        raise InputError(422, "choose by URL, MQTT or wired")
    if source == "mqtt" and not (body.get("topic") or (trigger and trigger.topic)):
        raise InputError(422, "enter the MQTT topic")
    if (
        source == "wired"
        and body.get("line") is None
        and not (trigger and trigger.line is not None)
    ):
        raise InputError(422, "enter the GPIO line")
    token = None
    if trigger is None:
        trigger = InputTrigger(home_id=home_id, source=source, name=body["name"])
        db.add(trigger)
    trigger.source = source
    for key in (
        "name",
        "enabled",
        "topic",
        "on_payload",
        "off_payload",
        "line",
        "active_low",
        "alert",
    ):
        if key in body and body[key] is not None:
            setattr(trigger, key, body[key])
    trigger.on_scene_id = _scene(db, home_id, body.get("on_scene_id"))
    trigger.off_scene_id = _scene(db, home_id, body.get("off_scene_id"))
    if source == "webhook" and not trigger.token_hash:
        token = new_token(trigger)
    if source != "webhook":
        trigger.token_hash = None
    db.flush()
    _card(db, trigger, body.get("room"))
    db.commit()
    return trigger, token


def _card(db: Session, trigger: InputTrigger, room: str | None) -> Device:
    """Its sensor card: made, or named and placed again."""
    device = db.get(Device, trigger.device_id) if trigger.device_id else None
    if device is None:
        device = Device(
            home_id=trigger.home_id,
            integration=INTEGRATION,
            external_id=trigger.id,
            type="sensor",
            name=trigger.name,
            room=room,
            capabilities=json.dumps({"input": True}),
            state=json.dumps(_state(trigger)),
            online=True,
        )
        db.add(device)
        db.flush()
        trigger.device_id = device.id
    device.name = trigger.name
    if room is not None:
        device.room = room or None
    return device


def _state(trigger: InputTrigger) -> dict[str, Any]:
    since = trigger.changed_at.isoformat() if trigger.changed_at else None
    return {"input": "Triggered" if trigger.triggered else "Clear", "since": since}


def remove(db: Session, trigger: InputTrigger) -> None:
    if trigger.device_id:
        device = db.get(Device, trigger.device_id)
        if device is not None:
            db.delete(device)
    db.delete(trigger)
    db.commit()


def out(trigger: InputTrigger) -> dict[str, Any]:
    return {
        "id": trigger.id,
        "name": trigger.name,
        "source": trigger.source,
        "enabled": trigger.enabled,
        "topic": trigger.topic,
        "on_payload": trigger.on_payload,
        "off_payload": trigger.off_payload,
        "line": trigger.line,
        "active_low": trigger.active_low,
        "on_scene_id": trigger.on_scene_id,
        "off_scene_id": trigger.off_scene_id,
        "alert": trigger.alert,
        "device_id": trigger.device_id,
        "triggered": trigger.triggered,
        "changed_at": trigger.changed_at.isoformat() if trigger.changed_at else None,
        "has_url": bool(trigger.token_hash),
    }


def listed(db: Session, home_id: str) -> list[InputTrigger]:
    return list(
        db.scalars(
            select(InputTrigger)
            .where(InputTrigger.home_id == home_id)
            .order_by(InputTrigger.name)
        )
    )


def source_on(db: Session, trigger: InputTrigger) -> bool:
    return bool(
        getattr(settings_for(db, trigger.home_id), SOURCE_SWITCH[trigger.source])
    )


def change(
    db: Session,
    trigger: InputTrigger,
    triggered: bool,
    how: str,
    now: datetime | None = None,
) -> bool:
    """The input says triggered (True) or clear (False). Returns whether
    anything happened (off, or the same state again: nothing)."""
    from app import alerts, automation

    if (
        not trigger.enabled
        or not source_on(db, trigger)
        or trigger.triggered == triggered
    ):
        return False
    trigger.triggered = triggered
    trigger.changed_at = now or utcnow()
    device = _card(db, trigger, None)
    device.state = json.dumps(_state(trigger))
    device.last_updated = trigger.changed_at
    device.online = True
    db.commit()
    record_event(
        db,
        "input_changed",
        home_id=trigger.home_id,
        details={"input": trigger.name, "triggered": triggered, "via": how},
    )
    scene_id = trigger.on_scene_id if triggered else trigger.off_scene_id
    scene = db.get(Scene, scene_id) if scene_id else None
    if scene is not None and scene.home_id == trigger.home_id:
        automation.run_scene(db, scene, None, f"input {trigger.name}")
    if triggered and trigger.alert:
        from app.models import Home

        home = db.get(Home, trigger.home_id)
        where = home.name if home else "home"
        alerts.deliver(
            db,
            trigger.home_id,
            "input",
            f"{trigger.name} triggered",
            f"{trigger.name} at {where} triggered.",
            f"input-{trigger.id}",
        )
    return True


def by_token(db: Session, token: str) -> InputTrigger | None:
    return db.scalars(
        select(InputTrigger).where(InputTrigger.token_hash == hash_token(token))
    ).first()
