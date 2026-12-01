"""The server's UPS (Settings > Integrations > UPS (NUT)): read through NUT
(app.integrations.nut) every refresh pass, shown as a sensor card (On mains
/ On battery / Low battery, battery, runtime, load), and "ups" alerts:
the power goes out (on battery), the battery runs low, the power comes back.

Settings (kept encrypted with the integration's credentials): upsd's host
and port, the UPS's name there, and a login if upsd wants one.
"""

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import credentials, integration_status
from app.features import integration_enabled
from app.integrations import nut
from app.models import Device, utcnow
from app.vault import VaultError

INTEGRATION = "ups"


class UpsUnavailable(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


def settings(db: Session, home_id: str) -> dict[str, Any] | None:
    try:
        return credentials.load(db, home_id, INTEGRATION)
    except VaultError as error:
        raise UpsUnavailable(409, str(error)) from None


def _login(saved: dict[str, Any]) -> tuple[str, str] | None:
    if saved.get("username") and saved.get("password"):
        return str(saved["username"]), str(saved["password"])
    return None


def overview(db: Session, home_id: str) -> dict[str, Any]:
    saved = settings(db, home_id) or {}
    device = card(db, home_id)
    return {
        "host": saved.get("host"),
        "port": saved.get("port") or nut.PORT,
        "ups": saved.get("ups"),
        "username": saved.get("username"),
        "password_saved": bool(saved.get("password")),
        "state": json.loads(device.state or "{}") if device else None,
        "online": bool(device.online) if device else None,
    }


def save(db: Session, home_id: str, body: dict[str, Any]) -> dict[str, Any]:
    """Check upsd answers (and has that UPS: the only one, when not named),
    then keep the settings and make its card."""
    host = str(body.get("host") or "").strip()
    port = int(body.get("port") or nut.PORT)
    old = settings(db, home_id) or {}
    username = (body.get("username") or "").strip() or None
    secret = body.get("password") or (old.get("password") if username else None)
    login = (username, secret) if username and secret else None
    try:
        found = nut.list_ups(host, port, login)
    except nut.NutError as error:
        raise UpsUnavailable(502, str(error)) from None
    name = (body.get("ups") or "").strip() or None
    if name is None:
        if len(found) != 1:
            raise UpsUnavailable(
                422, f"upsd has {len(found)} UPSes: name one ({', '.join(found)})"
            )
        name = next(iter(found))
    elif name not in found:
        raise UpsUnavailable(
            422, f"upsd has no UPS called {name} ({', '.join(found) or 'none'})"
        )
    saved = {
        "host": host,
        "port": port,
        "ups": name,
        "username": username,
        "password": secret,
    }
    try:
        credentials.save(db, home_id, INTEGRATION, f"{name}@{host}", saved)
    except VaultError as error:
        raise UpsUnavailable(409, str(error)) from None
    device = card(db, home_id)
    if device is None:
        device = Device(
            home_id=home_id,
            integration=INTEGRATION,
            type="sensor",
            name="UPS",
            state="{}",
            online=True,
        )
        db.add(device)
    device.external_id = name
    device.capabilities = json.dumps({"description": found.get(name, "")})
    db.commit()
    refresh(db, home_id)
    return overview(db, home_id)


def remove(db: Session, home_id: str) -> None:
    credentials.remove(db, home_id, INTEGRATION)
    device = card(db, home_id)
    if device is not None:
        db.delete(device)
    db.commit()


def card(db: Session, home_id: str) -> Device | None:
    return db.scalars(
        select(Device).where(
            Device.home_id == home_id, Device.integration == INTEGRATION
        )
    ).first()


ALERTS = {
    "On battery": (
        "Power out: the UPS is on battery",
        "The power went out: {name} runs on battery ({battery}, about {runtime} left).",
    ),
    "Low battery": (
        "The UPS battery is low",
        "{name}'s battery is low ({battery}, about {runtime} left): the server may shut down soon.",
    ),
    "On mains": (
        "Power back",
        "The power is back: {name} is on mains again ({battery}).",
    ),
}


def refresh(db: Session, home_id: str) -> int:
    """Read the UPS; alert on a change of power. Returns 1 when it changed."""
    if not integration_enabled(db, home_id, INTEGRATION):
        return 0
    device = card(db, home_id)
    saved = settings(db, home_id)
    if device is None or not saved:
        return 0
    try:
        now = nut.summary(
            nut.read(saved["host"], int(saved["port"]), saved["ups"], _login(saved))
        )
    except nut.NutError as error:
        integration_status.failed(home_id, INTEGRATION, str(error))
        if device.online:
            device.online = False
            device.last_updated = utcnow()
            db.commit()
            return 1
        return 0
    integration_status.worked(home_id, INTEGRATION)
    old = json.loads(device.state or "{}")
    if now == old and device.online:
        return 0
    device.state = json.dumps(now)
    device.online = True
    device.last_updated = utcnow()
    db.commit()
    was, status = old.get("status"), now["status"]
    if (
        was
        and was != status
        and status in ALERTS
        and not (was == "Low battery" and status == "On battery")
    ):
        if status == "On mains" and was not in ("On battery", "Low battery"):
            return 1
        from app import alerts

        title, body = ALERTS[status]
        words = {
            "name": device.name,
            "battery": now.get("battery", "?"),
            "runtime": now.get("runtime", "?"),
        }
        alerts.deliver(
            db, home_id, "ups", title, body.format(**words), f"ups-{home_id}-{status}"
        )
    return 1
