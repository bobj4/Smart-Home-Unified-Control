"""A home's WiZ and Govee lights (each its own integration): found on the
network or added by address, their state read every refresh pass, and
commands. Network calls go through app.integrations.wiz and .govee.

A device's external_id is the WiZ MAC or the Govee device id (a Govee light
added by address, before a search finds its id, uses its address);
capabilities keep its address ("host") and what it does (dimming, white,
color). A search updates the address of a light that moved.
"""

import ipaddress
import json
from functools import partial
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import neighbors, probes
from app.features import integration_enabled
from app.integrations import govee, wiz
from app.models import Device, utcnow

BRANDS = {"wiz": "WiZ", "govee": "Govee"}
ERRORS = (wiz.WizError, govee.GoveeError)


class LanLightsUnavailable(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


def _host(host: str) -> str:
    try:
        address = ipaddress.ip_address(host.strip())
    except ValueError:
        raise LanLightsUnavailable(422, "give the light's IP address") from None
    if address.version != 4 or not address.is_private:
        raise LanLightsUnavailable(422, "the address must be on the home network")
    return str(address)


def listed(db: Session, home_id: str, brand: str) -> list[Device]:
    return list(
        db.scalars(
            select(Device)
            .where(Device.home_id == home_id, Device.integration == brand)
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


def _keep(db: Session, home_id: str, brand: str, info: dict[str, Any]) -> bool:
    """Add or update one found light; returns whether it is new."""
    devices = listed(db, home_id, brand)
    device = next((d for d in devices if d.external_id == info["id"]), None)
    if device is None:  # added by address before its id was known
        device = next(
            (d for d in devices if d.external_id == f"ip:{info['host']}"), None
        )
        if device is not None:
            device.external_id = info["id"]
    new = device is None
    if device is None:
        number = len(devices) + 1
        device = Device(
            home_id=home_id,
            integration=brand,
            external_id=info["id"],
            type=info.get("type", "light"),
            name=f"{BRANDS[brand]} {info.get('type', 'light')} {number}",
            state="{}",
            online=True,
        )
        db.add(device)
    caps = json.loads(device.capabilities or "{}")
    caps |= {
        "host": info["host"],
        "model": info.get("model") or caps.get("model"),
        "dimming": info.get("dimming", True),
        "white": info.get("white", True),
        "color": info.get("color", True),
    }
    device.capabilities = json.dumps(caps)
    device.online = True
    if info.get("state"):
        device.state = json.dumps({**json.loads(device.state or "{}"), **info["state"]})
    device.last_updated = utcnow()
    return new


def _guard(action: Any) -> Any:
    try:
        return action()
    except ERRORS as error:
        raise LanLightsUnavailable(502, str(error)) from None


def add(db: Session, home_id: str, brand: str, host: str) -> Device:
    """Add (or update) the light at that address."""
    host = _host(host)
    if brand == "wiz":
        info = _guard(lambda: wiz.describe(host))
        info["model"] = info.pop("module")
        info["state"] = _guard(lambda: wiz.read(host))
    else:
        states = _guard(lambda: govee.read_all([host]))
        if host not in states:
            raise LanLightsUnavailable(
                502, f"{host} did not answer: is LAN Control on in the Govee Home app?"
            )
        existing = [
            d
            for d in listed(db, home_id, brand)
            if json.loads(d.capabilities or "{}").get("host") == host
        ]
        info = {
            "id": existing[0].external_id if existing else f"ip:{host}",
            "host": host,
            "state": states[host],
        }
    _keep(db, home_id, brand, info)
    db.commit()
    return next(
        d
        for d in listed(db, home_id, brand)
        if json.loads(d.capabilities or "{}").get("host") == host
    )


def discover(db: Session, home_id: str, brand: str) -> dict[str, int]:
    """Search the network; add new lights, update moved ones."""
    if brand == "wiz":
        network = neighbors.own_network()
        broadcast = str(network.broadcast_address) if network else "255.255.255.255"
        hosts = _guard(lambda: wiz.discover(broadcast))
        found = []
        for host in hosts:
            try:
                info = wiz.describe(host)
            except wiz.WizError:
                continue
            info["model"] = info.pop("module")
            found.append(info)
    else:
        found = _guard(govee.scan)
    created = sum(_keep(db, home_id, brand, info) for info in found)
    db.commit()
    return {"created": created, "updated": len(found) - created}


def send_command(
    db: Session, device: Device, command: str, state: dict[str, Any]
) -> None:
    host = json.loads(device.capabilities or "{}").get("host")
    if not host:
        raise LanLightsUnavailable(409, "no address: add the light again")
    sender = wiz.send if device.integration == "wiz" else govee.send
    _guard(lambda: sender(host, command, state))


def _apply(device: Device, state: dict[str, Any] | None) -> bool:
    online = state is not None
    changed = device.online != online
    device.online = online
    if state is not None:
        old = json.loads(device.state or "{}")
        new = {**old, **state}
        if new != old:
            device.state = json.dumps(new)
            changed = True
    if changed:
        device.last_updated = utcnow()
    return changed


def refresh(db: Session, home_id: str) -> int:
    """Read the home's WiZ and Govee lights; returns how many changed."""
    changed = 0
    if integration_enabled(db, home_id, "wiz"):
        devices = {
            json.loads(d.capabilities or "{}").get("host"): d
            for d in listed(db, home_id, "wiz")
        }
        due = [h for h in devices if h and probes.due(f"wiz:{h}")]
        answers = probes.gather({h: partial(wiz.read, h) for h in due})
        for host in due:
            answer = answers[host]
            if isinstance(answer, Exception) and not isinstance(answer, wiz.WizError):
                raise answer
            ok = not isinstance(answer, Exception)
            probes.answered(f"wiz:{host}", ok)
            changed += _apply(devices[host], answer if ok else None)
    if integration_enabled(db, home_id, "govee"):
        devices = {
            json.loads(d.capabilities or "{}").get("host"): d
            for d in listed(db, home_id, "govee")
        }
        hosts = [h for h in devices if h]
        if hosts:
            try:
                states = govee.read_all(hosts)
            except govee.GoveeError:
                states = None  # the port is busy: try next pass
            if states is not None:
                for host in hosts:
                    changed += _apply(devices[host], states.get(host))
    db.commit()
    return changed
