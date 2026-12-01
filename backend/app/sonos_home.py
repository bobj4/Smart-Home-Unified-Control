"""A home's Sonos speakers: found on the network (SSDP) or added by address,
read each refresh pass (playing, volume, what plays), commands, and
announcements (app/announce.py: a chime, then the words from Piper; what
was playing comes back after). Network calls go through
app.integrations.sonos.

Settings (Settings > Integrations > Sonos, kept with the integration's
credentials): the Piper server ("piper_host", "piper_port") and the
announcement volume.
"""

import ipaddress
import json
import logging
import threading
from functools import partial
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import announce, credentials, probes
from app.features import integration_enabled
from app.integrations import sonos
from app.models import Device, utcnow
from app.vault import VaultError

log = logging.getLogger(__name__)
INTEGRATION = "sonos"
DEFAULT_VOLUME = 40


class SonosUnavailable(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


def settings(db: Session, home_id: str) -> dict[str, Any]:
    try:
        saved = credentials.load(db, home_id, INTEGRATION) or {}
    except VaultError:
        saved = {}
    return {
        "piper_host": saved.get("piper_host"),
        "piper_port": saved.get("piper_port") or 10200,
        "volume": saved.get("volume") or DEFAULT_VOLUME,
    }


def save_settings(db: Session, home_id: str, body: dict[str, Any]) -> dict[str, Any]:
    host = (body.get("piper_host") or "").strip() or None
    if host is not None and not all(c.isalnum() or c in ".-:" for c in host):
        raise SonosUnavailable(422, "the Piper server is a host name or IP address")
    saved = {
        "piper_host": host,
        "piper_port": int(body.get("piper_port") or 10200),
        "volume": int(body.get("volume") or DEFAULT_VOLUME),
    }
    try:
        credentials.save(db, home_id, INTEGRATION, host or "chime only", saved)
    except VaultError as error:
        raise SonosUnavailable(409, str(error)) from None
    return settings(db, home_id)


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
    except sonos.SonosError as error:
        raise SonosUnavailable(502, str(error)) from None


def _keep(db: Session, home_id: str, info: dict[str, Any]) -> bool:
    device = next((d for d in listed(db, home_id) if d.external_id == info["id"]), None)
    new = device is None
    if device is None:
        device = Device(
            home_id=home_id,
            integration=INTEGRATION,
            external_id=info["id"],
            type="speaker",
            name=info["name"],
            room=info["name"],
            state="{}",
            online=True,
        )
        db.add(device)
    device.capabilities = json.dumps({"host": info["host"], "model": info.get("model")})
    device.online = True
    device.last_updated = utcnow()
    return new


def add(db: Session, home_id: str, host: str) -> Device:
    try:
        address = ipaddress.ip_address(host.strip())
    except ValueError:
        raise SonosUnavailable(422, "give the speaker's IP address") from None
    if address.version != 4 or not address.is_private:
        raise SonosUnavailable(422, "the address must be on the home network")
    info = _guard(lambda: sonos.describe(str(address)))
    _keep(db, home_id, info)
    db.commit()
    return next(d for d in listed(db, home_id) if d.external_id == info["id"])


def discover(db: Session, home_id: str) -> dict[str, int]:
    found = []
    for host in _guard(sonos.discover):
        try:
            found.append(sonos.describe(host))
        except sonos.SonosError:
            continue
    created = sum(_keep(db, home_id, info) for info in found)
    db.commit()
    return {"created": created, "updated": len(found) - created}


def _host(device: Device) -> str:
    host = json.loads(device.capabilities or "{}").get("host")
    if not host:
        raise SonosUnavailable(409, "no address: add the speaker again")
    return str(host)


def send_command(
    db: Session,
    device: Device,
    command: str,
    payload: dict[str, Any],
    state: dict[str, Any],
) -> None:
    host = _host(device)
    if command == "play":
        _guard(lambda: sonos.play(host))
    elif command == "pause":
        _guard(lambda: sonos.pause(host))
    elif command == "set_volume":
        _guard(lambda: sonos.set_volume(host, state["volume"]))
    elif command == "announce":
        home = settings(db, device.home_id)
        volume = payload.get("volume") or home["volume"]
        piper = (
            (home["piper_host"], int(home["piper_port"]))
            if home["piper_host"]
            else None
        )
        start_announcement(
            host, payload.get("text", ""), payload.get("chime", True), volume, piper
        )
    else:
        raise SonosUnavailable(422, "unsupported command")


def start_announcement(
    host: str, text: str, with_chime: bool, volume: int, piper: tuple[str, int] | None
) -> None:
    """Make the clip now (so a Piper problem is reported), play it in the
    background (the speaker takes a few seconds, then plays on)."""
    try:
        body = announce.clip(text.strip(), with_chime, piper)
        url = announce.serve(body, host)
    except announce.AnnounceError as error:
        raise SonosUnavailable(502, str(error)) from None

    def play() -> None:
        try:
            sonos.play_clip(host, url, volume, announce.seconds_of(body))
        except sonos.SonosError as error:
            log.warning("announcement on %s: %s", host, error)

    threading.Thread(target=play, name="announce", daemon=True).start()


def refresh(db: Session, home_id: str) -> int:
    if not integration_enabled(db, home_id, INTEGRATION):
        return 0
    devices = {
        _host(d): d
        for d in listed(db, home_id)
        if json.loads(d.capabilities or "{}").get("host")
    }
    due = [h for h in devices if probes.due(f"sonos:{h}")]
    answers = probes.gather({h: partial(sonos.read, h) for h in due})
    changed = 0
    for host in due:
        answer, device = answers[host], devices[host]
        if isinstance(answer, Exception) and not isinstance(answer, sonos.SonosError):
            raise answer
        ok = not isinstance(answer, Exception)
        probes.answered(f"sonos:{host}", ok)
        old = json.loads(device.state or "{}")
        new = {**old, **answer} if ok else old
        if new != old or device.online != ok:
            device.state = json.dumps(new)
            device.online = ok
            device.last_updated = utcnow()
            changed += 1
    db.commit()
    return changed
