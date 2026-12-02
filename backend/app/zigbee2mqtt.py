"""Zigbee2MQTT (Settings > Integrations > Zigbee2MQTT): the Zigbee devices
of a Zigbee2MQTT install, through its MQTT broker.

The broker (host, port, login, TLS) and Zigbee2MQTT's base topic are kept
encrypted (app/credentials.py). One paho-mqtt client per home whose
integration is on (run_forever keeps them in step every CHECK_SECONDS):
- <base>/bridge/devices (retained): the device list. Lights (on/off,
  brightness, white, color), switches and plugs, and sensors (contact,
  motion, water leak, smoke, vibration as a sensor card that can be an
  "Only when" condition; temperature and humidity as readings) are added,
  changed and removed to match;
- <base>/<name>: a device's state; <base>/<name>/availability: online or not;
- commands go to <base>/<name>/set ({"state": "ON"}, {"brightness": 0-254},
  {"color_temp": mireds}, {"color": {"hex": ...}}).

A device's capabilities keep its Zigbee2MQTT name ("topic") and the names
of its properties ("props"), since a device can call them otherwise.
"""

import asyncio
import json
import logging
import re
import threading
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import credentials, integration_status
from app.db_config import SessionLocal
from app.models import Device, utcnow
from app.vault import VaultError

log = logging.getLogger(__name__)
INTEGRATION = "zigbee2mqtt"
CHECK_SECONDS = 10
HOST = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,253}$")
BASE = re.compile(r"^[A-Za-z0-9_\-]+(/[A-Za-z0-9_\-]+)*$")
# binary sensor property -> (value meaning triggered, triggered, clear)
BINARY = {
    "contact": (False, "Open", "Closed"),
    "occupancy": (True, "Motion", "No motion"),
    "presence": (True, "Someone there", "No one"),
    "water_leak": (True, "Leak", "Dry"),
    "smoke": (True, "Smoke", "Clear"),
    "vibration": (True, "Vibration", "Still"),
    "tamper": (True, "Tampered", "Clear"),
}
READINGS = ("temperature", "humidity", "pressure", "illuminance", "battery")


class Zigbee2MqttUnavailable(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


# ------------------------------------------------------------ the broker


def broker(db: Session, home_id: str) -> dict[str, Any] | None:
    try:
        return credentials.load(db, home_id, INTEGRATION)
    except VaultError as error:
        raise Zigbee2MqttUnavailable(409, str(error)) from None


def save_broker(db: Session, home_id: str, body: dict[str, Any]) -> dict[str, Any]:
    host = str(body.get("host") or "").strip()
    if not HOST.match(host):
        raise Zigbee2MqttUnavailable(422, "the broker is a host name or IP address")
    port = body.get("port", 1883)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise Zigbee2MqttUnavailable(422, "the port is from 1 to 65535")
    base = str(body.get("base") or "zigbee2mqtt").strip().strip("/")
    if not BASE.match(base) or len(base) > 64:
        raise Zigbee2MqttUnavailable(422, "the base topic: letters, digits, _ - and /")
    old = broker(db, home_id) or {}
    username = str(body.get("username") or "").strip() or None
    secret = body.get("password") or (old.get("password") if username else None)
    saved = {
        "host": host,
        "port": port,
        "username": username,
        "password": secret,
        "tls": bool(body.get("tls")),
        "base": base,
    }
    try:
        credentials.save(db, home_id, INTEGRATION, host, saved)
    except VaultError as error:
        raise Zigbee2MqttUnavailable(409, str(error)) from None
    return saved


def remove_broker(db: Session, home_id: str) -> None:
    credentials.remove(db, home_id, INTEGRATION)


def overview(db: Session, home_id: str) -> dict[str, Any]:
    saved = broker(db, home_id)
    devices = db.scalars(
        select(Device).where(
            Device.home_id == home_id, Device.integration == INTEGRATION
        )
    ).all()
    out: dict[str, Any] = {
        "configured": saved is not None,
        "status": _status.get(home_id, "not connected"),
        "devices": len(devices),
    }
    if saved:
        out |= {
            "host": saved["host"],
            "port": saved["port"],
            "username": saved.get("username"),
            "password_saved": bool(saved.get("password")),
            "tls": bool(saved.get("tls")),
            "base": saved["base"],
        }
    return out


# ------------------------------------------------------------ devices


def _features(expose: dict[str, Any]) -> dict[str, str]:
    """name -> property, of a light's or switch's features."""
    found = {}
    for feature in expose.get("features") or []:
        name = feature.get("name")
        if name and feature.get("property"):
            found[name] = feature["property"]
    return found


def describe(info: dict[str, Any]) -> dict[str, Any] | None:
    """What a device in bridge/devices is here, or None (not supported)."""
    definition = info.get("definition") or {}
    name = info.get("friendly_name")
    if info.get("type") == "Coordinator" or not definition or not name:
        return None
    exposes = definition.get("exposes") or []
    for kind in ("light", "switch"):
        expose = next((e for e in exposes if e.get("type") == kind), None)
        if expose is None:
            continue
        props = _features(expose)
        if "state" not in props:
            continue
        caps: dict[str, Any] = {"topic": name, "props": props}
        if kind == "light":
            caps |= {
                "dimming": "brightness" in props,
                "white": "color_temp" in props,
                "color": "color_xy" in props or "color_hs" in props,
            }
        return {
            "id": info.get("ieee_address") or name,
            "name": name,
            "type": "light" if kind == "light" else "plug",
            "caps": caps,
        }
    properties = [e.get("property") for e in exposes if e.get("property")]
    binary = next((p for p in properties if p in BINARY), None)
    readings = [p for p in properties if p in READINGS]
    if binary is None and not readings:
        return None
    return {
        "id": info.get("ieee_address") or name,
        "name": name,
        "type": "sensor",
        "caps": {"topic": name, "binary": binary, "readings": readings},
    }


def sync(db: Session, home_id: str, listed: list[dict[str, Any]]) -> dict[str, int]:
    """Make the home's Zigbee2MQTT devices match bridge/devices."""
    existing = {
        d.external_id: d
        for d in db.scalars(
            select(Device).where(
                Device.home_id == home_id, Device.integration == INTEGRATION
            )
        )
    }
    created = updated = 0
    for info in listed:
        found = describe(info)
        if found is None:
            continue
        device = existing.pop(found["id"], None)
        if device is None:
            device = Device(
                home_id=home_id,
                integration=INTEGRATION,
                external_id=found["id"],
                type=found["type"],
                name=found["name"],
                state="{}",
                online=True,
            )
            db.add(device)
            created += 1
        else:
            updated += 1
        device.type = found["type"]
        device.capabilities = json.dumps(found["caps"])
    for gone in existing.values():
        db.delete(gone)
    db.commit()
    return {"created": created, "updated": updated, "removed": len(existing)}


def state_from(
    device_type: str, caps: dict[str, Any], old: dict[str, Any], report: dict[str, Any]
) -> dict[str, Any]:
    """The device's state after a Zigbee2MQTT report."""
    new = dict(old)
    if device_type in ("light", "plug"):
        props = caps.get("props") or {}
        if props.get("state") in report:
            new["on"] = str(report[props["state"]]).upper() == "ON"
        bri = props.get("brightness")
        if bri in report and isinstance(report[bri], int | float):
            new["brightness"] = round(report[bri] * 100 / 254)
        ct = props.get("color_temp")
        if ct in report and isinstance(report[ct], int | float) and report[ct] > 0:
            new["color_temp"] = round(1_000_000 / report[ct])
        mode = report.get("color_mode")
        if mode == "color_temp":
            new["color_mode"] = "temp"
        elif mode in ("xy", "hs"):
            new["color_mode"] = "rgb"
        return new
    binary = caps.get("binary")
    if binary and binary in report and isinstance(report[binary], bool):
        when, yes, no = BINARY[binary]
        triggered = report[binary] == when
        text = "Triggered" if triggered else "Clear"
        if new.get("input") != text:
            new["since"] = utcnow().isoformat()
        new["input"], new["label"] = text, yes if triggered else no
    for key in caps.get("readings") or []:
        if key in report and isinstance(report[key], int | float):
            new[key] = report[key]
    return new


def command_payload(
    device: Device, command: str, state: dict[str, Any]
) -> dict[str, Any]:
    caps = json.loads(device.capabilities or "{}")
    props = caps.get("props") or {}
    if command in ("turn_on", "turn_off"):
        return {props.get("state", "state"): "ON" if command == "turn_on" else "OFF"}
    if command == "set_brightness" and props.get("brightness"):
        return {props["brightness"]: round(state["brightness"] * 254 / 100)}
    if command == "set_color_temp" and props.get("color_temp"):
        return {props["color_temp"]: round(1_000_000 / state["color_temp"])}
    if command == "set_color" and caps.get("color"):
        return {"color": {"hex": state["color"]}}
    raise Zigbee2MqttUnavailable(422, "this device does not do that")


# ------------------------------------------------------------ messages


def handle(home_id: str, base: str, topic: str, payload: bytes) -> None:
    """One message from the broker, in its own session."""
    if not topic.startswith(base + "/"):
        return
    rest = topic[len(base) + 1 :]
    try:
        data = json.loads(payload.decode() or "null")
    except ValueError:
        data = payload.decode(errors="replace").strip()
    with SessionLocal() as db:
        if rest == "bridge/devices" and isinstance(data, list):
            sync(db, home_id, data)
            return
        if rest.startswith("bridge/"):
            return
        name, _, tail = rest.partition("/")
        if tail not in ("", "availability"):
            return
        device = _by_topic(db, home_id, name)
        if device is None:
            return
        before = (device.state, device.online)
        if tail == "availability":
            text = data.get("state") if isinstance(data, dict) else data
            device.online = str(text).lower() == "online"
        elif isinstance(data, dict):
            caps = json.loads(device.capabilities or "{}")
            old = json.loads(device.state or "{}")
            device.state = json.dumps(state_from(device.type, caps, old, data))
            device.online = True
        if (device.state, device.online) != before:  # sensors repeat themselves
            device.last_updated = utcnow()
            db.commit()


def _by_topic(db: Session, home_id: str, name: str) -> Device | None:
    for device in db.scalars(
        select(Device).where(
            Device.home_id == home_id, Device.integration == INTEGRATION
        )
    ):
        if json.loads(device.capabilities or "{}").get("topic") == name:
            return device
    return None


_status: dict[str, str] = {}
_bridges: dict[str, "Bridge"] = {}


class Bridge:
    """One home's broker connection."""

    def __init__(self, home_id: str, config: tuple[Any, ...]) -> None:
        import paho.mqtt.client as mqtt

        self.home_id, self.config = home_id, config
        host, port, username, secret, tls, base = config
        self.base = base
        self.connected = threading.Event()
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=f"smart-home-z2m-{home_id[:8]}"
        )
        if username:
            self.client.username_pw_set(username, secret)
        if tls:
            self.client.tls_set()
        self.client.on_connect = self._connected
        self.client.on_disconnect = self._disconnected
        self.client.on_message = self._message
        self.client.reconnect_delay_set(1, 60)
        _status[home_id] = "connecting"
        self.client.connect_async(host, port, keepalive=60)
        self.client.loop_start()

    def _connected(
        self,
        client: Any,
        userdata: Any,
        flags: Any,
        reason: Any,
        properties: Any = None,
    ) -> None:
        if getattr(reason, "is_failure", False):
            _status[self.home_id] = f"refused: {reason}"
            integration_status.failed(
                self.home_id, INTEGRATION, f"the broker refused: {reason}"
            )
            return
        _status[self.home_id] = "connected"
        integration_status.worked(self.home_id, INTEGRATION)
        self.connected.set()
        client.subscribe(f"{self.base}/#")

    def _disconnected(
        self,
        client: Any,
        userdata: Any,
        flags: Any,
        reason: Any,
        properties: Any = None,
    ) -> None:
        self.connected.clear()
        _status[self.home_id] = f"not connected ({reason}); trying again"

    def _message(self, client: Any, userdata: Any, message: Any) -> None:
        try:
            handle(self.home_id, self.base, message.topic, message.payload)
        except Exception:  # one bad message must not stop the others
            log.exception("zigbee2mqtt: a message could not be handled")

    def publish(self, topic: str, payload: dict[str, Any]) -> None:
        if not self.connected.is_set():
            raise Zigbee2MqttUnavailable(503, "not connected to the MQTT broker")
        result = self.client.publish(f"{self.base}/{topic}", json.dumps(payload), qos=1)
        if result.rc != 0:
            raise Zigbee2MqttUnavailable(
                502, f"the broker did not take it ({result.rc})"
            )

    def stop(self) -> None:
        self.client.loop_stop()
        self.client.disconnect()


def _bridge(home_id: str) -> Bridge:
    bridge = _bridges.get(home_id)
    if bridge is None:
        raise Zigbee2MqttUnavailable(503, "not connected to the MQTT broker yet")
    return bridge


def send_command(
    db: Session, device: Device, command: str, state: dict[str, Any]
) -> None:
    caps = json.loads(device.capabilities or "{}")
    _bridge(device.home_id).publish(
        f"{caps.get('topic', device.name)}/set", command_payload(device, command, state)
    )


def permit_join(home_id: str, seconds: int = 254) -> None:
    """Let new Zigbee devices join (Zigbee2MQTT 2.x)."""
    _bridge(home_id).publish("bridge/request/permit_join", {"time": seconds})


def wanted(db: Session) -> dict[str, tuple[Any, ...]]:
    from app.features import integration_enabled
    from app.models import IntegrationCredential

    out = {}
    homes = db.scalars(
        select(IntegrationCredential.home_id).where(
            IntegrationCredential.integration == INTEGRATION
        )
    )
    for home_id in sorted(set(homes)):
        if not integration_enabled(db, home_id, INTEGRATION):
            continue
        try:
            saved = broker(db, home_id)
        except Zigbee2MqttUnavailable as error:
            _status[home_id] = error.reason
            continue
        if saved:
            out[home_id] = (
                saved["host"],
                saved["port"],
                saved.get("username"),
                saved.get("password"),
                bool(saved.get("tls")),
                saved["base"],
            )
    return out


def reconcile() -> None:
    with SessionLocal() as db:
        wanted_now = wanted(db)
    for home_id in list(_bridges):
        if wanted_now.get(home_id) != _bridges[home_id].config:
            _bridges.pop(home_id).stop()
            _status.pop(home_id, None)
    for home_id, config in wanted_now.items():
        if home_id not in _bridges:
            try:
                _bridges[home_id] = Bridge(home_id, config)
            except Exception as error:
                _status[home_id] = f"could not start: {type(error).__name__}: {error}"


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(reconcile)
        except Exception:
            log.exception("zigbee2mqtt could not be kept in step")
        await asyncio.sleep(CHECK_SECONDS)
