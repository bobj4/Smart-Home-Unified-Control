"""A home's Shelly devices (app.integrations.shelly): each relay is a plug
(on/off, and its power when it measures it), each meter a sensor with its
power. Added by address or found by a search of the server's /24; read
each refresh pass. Power shows on the Energy window (Devices page): plugs
add up to "now"; meters (a whole-home Shelly EM / Pro 3EM, say) are listed
on their own, so nothing counts twice.

State: "power_w", "total_wh" (the device's own count), "today_kwh" (since
midnight in the home's time zone: the count at the day's first reading is
kept as "day_start_wh"), and "on" for relays.
"""

import ipaddress
import json
from datetime import datetime
from functools import partial
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import neighbors, probes
from app.features import integration_enabled
from app.integrations import shelly
from app.models import Device, utcnow

INTEGRATION = "shelly"


class ShellyUnavailable(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


def listed(db: Session, home_id: str) -> list[Device]:
    return list(
        db.scalars(
            select(Device)
            .where(Device.home_id == home_id, Device.integration == INTEGRATION)
            .order_by(Device.name)
        )
    )


def device_out(device: Device) -> dict[str, Any]:
    caps = json.loads(device.capabilities or "{}")
    return {
        "id": device.id,
        "name": device.name,
        "host": caps.get("host"),
        "model": caps.get("model"),
        "online": bool(device.online),
    }


def _guard(action: Any) -> Any:
    try:
        return action()
    except shelly.ShellyError as error:
        raise ShellyUnavailable(502, str(error)) from None


def _keep(db: Session, home_id: str, host: str, info: dict[str, Any]) -> int:
    """Add or update a device's channels; returns how many are new."""
    existing = {d.external_id: d for d in listed(db, home_id)}
    several = len(info["channels"]) > 1
    base = info["name"] or f"Shelly {info['model']}"
    created = 0
    for channel in info["channels"]:
        external = f"{info['mac']}:{channel['key']}"
        device = existing.get(external)
        if device is None:
            device = Device(
                home_id=home_id,
                integration=INTEGRATION,
                external_id=external,
                type="plug" if channel["kind"] == "switch" else "sensor",
                name=f"{base} {channel['name']}" if several else base,
                state="{}",
                online=True,
            )
            db.add(device)
            created += 1
        device.capabilities = json.dumps(
            {
                "host": host,
                "gen": info["gen"],
                "model": info["model"],
                "channel": channel["key"],
                "meter": channel["kind"] == "meter",
                "energy": not channel.get("no_meter"),
            }
        )
        device.online = True
        device.last_updated = utcnow()
    return created


def _address(host: str) -> str:
    try:
        address = ipaddress.ip_address(host.strip())
    except ValueError:
        raise ShellyUnavailable(422, "give the device's IP address") from None
    if address.version != 4 or not address.is_private:
        raise ShellyUnavailable(422, "the address must be on the home network")
    return str(address)


def add(db: Session, home_id: str, host: str) -> list[Device]:
    host = _address(host)
    info = _guard(lambda: shelly.describe(host))
    _keep(db, home_id, host, info)
    db.commit()
    refresh(db, home_id, only=host)
    return [
        d
        for d in listed(db, home_id)
        if json.loads(d.capabilities or "{}").get("host") == host
    ]


def discover(db: Session, home_id: str) -> dict[str, int]:
    """Ask every address of the server's /24 (a few seconds)."""
    network = neighbors.own_network()
    if network is None:
        raise ShellyUnavailable(
            409, "this server is not on a home network it can search"
        )
    found = shelly.scan([str(h) for h in network.hosts()])
    created = sum(_keep(db, home_id, host, info) for host, info in found)
    db.commit()
    channels = sum(len(info["channels"]) for _, info in found)
    return {"created": created, "updated": channels - created}


def send_command(
    db: Session, device: Device, command: str, state: dict[str, Any]
) -> None:
    caps = json.loads(device.capabilities or "{}")
    if command not in ("turn_on", "turn_off") or caps.get("meter"):
        raise ShellyUnavailable(422, "unsupported command")
    _guard(
        lambda: shelly.switch(
            str(caps["host"]),
            int(caps.get("gen", 2)),
            str(caps["channel"]),
            command == "turn_on",
        )
    )


def today(
    state: dict[str, Any], reading: dict[str, Any], local_day: str
) -> dict[str, Any]:
    """The state after a reading, with use since the day began."""
    new = {**state, **reading}
    if "total_wh" in reading:
        if state.get("day") != local_day or reading["total_wh"] < state.get(
            "day_start_wh", 0
        ):
            new["day"], new["day_start_wh"] = local_day, reading["total_wh"]
        new["today_kwh"] = round((reading["total_wh"] - new["day_start_wh"]) / 1000, 3)
    if "power_w" in new:
        new["power_w"] = round(float(new["power_w"]), 1)
    return new


def refresh(db: Session, home_id: str, only: str | None = None) -> int:
    if not integration_enabled(db, home_id, INTEGRATION):
        return 0
    from app import automation

    zone = automation.zone(automation.settings_for(db, home_id).time_zone)
    local_day = datetime.now(zone).date().isoformat()
    by_host: dict[str, list[Device]] = {}
    for device in listed(db, home_id):
        caps = json.loads(device.capabilities or "{}")
        if caps.get("host") and (only is None or caps["host"] == only):
            by_host.setdefault(caps["host"], []).append(device)
    due = [h for h in by_host if only or probes.due(f"shelly:{h}")]
    gens = {
        h: int(json.loads(g[0].capabilities or "{}").get("gen", 2))
        for h, g in by_host.items()
    }
    answers = probes.gather({h: partial(shelly.read, h, gens[h]) for h in due})
    changed = 0
    for host in due:
        answer = answers[host]
        if isinstance(answer, Exception) and not isinstance(answer, shelly.ShellyError):
            raise answer
        ok = not isinstance(answer, Exception)
        probes.answered(f"shelly:{host}", ok)
        for device in by_host[host]:
            channel = json.loads(device.capabilities or "{}").get("channel")
            reading = answer.get(channel) if ok else None
            old = json.loads(device.state or "{}")
            new = today(old, reading, local_day) if reading is not None else old
            online = reading is not None
            if new != old or device.online != online:
                device.state = json.dumps(new)
                device.online = online
                device.last_updated = utcnow()
                changed += 1
    db.commit()
    return changed
