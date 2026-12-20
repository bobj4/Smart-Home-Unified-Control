"""A scene's Cync lights and plugs, changed together (its Run and Reset).

Each device's commands become one change: a light's power, brightness and
colour in Cync's single "combo" command, a plug's power. All of them go over
one connection: the live one (app/cync_live.py), or, while it reconnects,
one opened for the lot. Cync sends commands without waiting for the lights,
and the Bluetooth mesh drops some when they come too fast: so a whole Cync
room or group told the same thing gets one command, the rest go a moment
apart, and a light whose report does not show its change is sent it again
(_all). Before, each command was sent on its own and,
without the live connection, each opened a connection of its own (which
also drops the live one, as Cync allows one per account): slow, and lights
were skipped when Cync stopped answering.

A device that fails keeps its stored state and is reported; the others go
ahead. Validation and the stored state follow app/routes/devices.py.
"""

import asyncio
import contextlib
import json
from typing import Any

import aiohttp
from pycync import Auth, Cync
from pycync.devices.capabilities import CyncCapability
from sqlalchemy.orm import Session

from app import cync_home, cync_live, flash
from app.audit import record_event
from app.integrations import cync
from app.models import Device, utcnow

COMMANDS = ("turn_on", "turn_off", "set_brightness", "set_color", "set_color_temp")
DEVICE_SECONDS = 15  # each device's change
PACE_SECONDS = 0.3  # between commands: Cync sends without waiting for the mesh
CHECK_SECONDS = 3.0  # then how long the lights have to report back
RETRIES = 2  # sends again to a light that did not take its change
COLOR_COMMANDS = ("set_color", "set_color_temp")


def takes(device: Device, command: str) -> bool:
    return (
        device.integration == cync_home.INTEGRATION
        and device.type in ("light", "plug")
        and command in COMMANDS
    )


def change_for(
    device: Device, state: dict[str, Any], commands: list[str]
) -> dict[str, Any]:
    """What one device is told: {"on", "brightness"?, "color_temp"? (Cync's
    scale), "rgb"?}. Colour only when a command set it; brightness with it,
    for a light that dims."""
    caps = json.loads(device.capabilities or "{}")
    change: dict[str, Any] = {"on": bool(state.get("on"))}
    if device.type != "light" or not change["on"]:
        return change
    if caps.get("dimming") and isinstance(state.get("brightness"), int):
        change["brightness"] = state["brightness"]
    colored = [c for c in commands if c in COLOR_COMMANDS]
    if colored and colored[-1] == "set_color_temp" and caps.get("white"):
        change["color_temp"] = cync_home.kelvin_to_cync(state["color_temp"])
    elif colored and colored[-1] == "set_color" and caps.get("color"):
        text = state["color"].lstrip("#")
        change["rgb"] = tuple(int(text[i : i + 2], 16) for i in (0, 2, 4))
    return change


async def _one(api: Any, device: Any, change: dict[str, Any]) -> None:
    """One device's (or room's) change. A white (colour temperature) goes as
    Cync's own white command after the rest: in the combo command, lights
    that show a colour stay on that colour (red stayed red on Reset)."""
    client = api._command_client  # noqa: SLF001 (as app/integrations/cync.py)
    caps = getattr(device, "capabilities", None) or ()

    def can(capability: Any) -> bool:
        return not caps or capability in caps  # a room: its lights decide

    if not change["on"] or "brightness" not in change:
        await client.set_power_state(device, change["on"])
        if change["on"] and "rgb" in change and can(CyncCapability.RGB_COLOR):
            await client.set_rgb(device, change["rgb"])
    else:
        await client.set_combo(
            device, True, change["brightness"], None, change.get("rgb")
        )
    if change["on"] and "color_temp" in change and can(CyncCapability.CCT_COLOR):
        await asyncio.sleep(PACE_SECONDS)
        await client.set_color_temp(device, change["color_temp"])


def _members(api: Any) -> list[tuple[Any, frozenset[str]]]:
    """The account's Cync rooms and groups, with their devices' ids:
    one command to a room or group reaches all its lights at once."""
    found: list[tuple[Any, frozenset[str]]] = []
    for home in api.get_homes() or []:
        for room in getattr(home, "rooms", None) or []:
            groups = list(getattr(room, "groups", None) or [])
            inside = list(room.devices) + [d for g in groups for d in g.devices]
            found.append((room, frozenset(str(d.unique_id) for d in inside)))
            found += [
                (g, frozenset(str(d.unique_id) for d in g.devices)) for g in groups
            ]
    return [(item, ids) for item, ids in found if len(ids) > 1]


def _shared(change: dict[str, Any]) -> bool:
    """A change one room or group command can carry: power, or a combo."""
    return not change["on"] or "brightness" in change or set(change) == {"on"}


def reported(device: Any, change: dict[str, Any]) -> bool:
    """Whether the device's own last report shows the change (allowing for
    rounding); a device that reports nothing counts as done."""
    is_on = getattr(device, "_is_on", None)
    if is_on is None:
        return True
    if bool(is_on) != change["on"]:
        return False
    if not change["on"]:
        return True
    brightness = getattr(device, "_brightness", None)
    if "brightness" in change and isinstance(brightness, int):
        if abs(brightness - change["brightness"]) > 3:
            return False
    mode = getattr(device, "_color_temp", None)
    if "color_temp" in change and isinstance(mode, int) and 1 <= mode <= 100:
        if abs(mode - change["color_temp"]) > 3:
            return False
    if "color_temp" in change and isinstance(mode, int) and mode > 100:
        return False  # still in colour (or an effect)
    if "rgb" in change and isinstance(mode, int) and 1 <= mode <= 100:
        return False  # still white
    rgb = getattr(device, "_rgb", None)
    if "rgb" in change and rgb and isinstance(mode, int) and mode > 100:
        from app.lights import close_rgb

        return close_rgb(tuple(rgb), tuple(change["rgb"]))
    return True


async def _send_one(api: Any, target: Any, change: dict[str, Any]) -> str | None:
    try:
        await asyncio.wait_for(_one(api, target, change), DEVICE_SECONDS)
    except TimeoutError:
        return "Cync did not answer in time"
    except Exception as error:  # one device must not stop the rest
        return f"Cync refused: {type(error).__name__}"
    await asyncio.sleep(PACE_SECONDS)  # the mesh drops packets sent too fast
    return None


async def _all(api: Any, changes: dict[str, dict[str, Any]]) -> dict[str, str | None]:
    """device id -> None (done) or why not.

    1. Devices told the same thing that make up a whole Cync room or group
       get one command for the room or group (all at once, as the Cync app
       does it); the rest one by one, PACE_SECONDS apart.
    2. CHECK_SECONDS later, each device's own report is compared with what
       it was told; those that did not take it are sent it again (up to
       RETRIES times). A device that reports nothing counts as done.
    """
    await cync.ensure_hub(api)
    by_id = {str(d.unique_id): d for d in api.get_devices()}
    out: dict[str, str | None] = {}
    waiting = {}
    for device_id, change in changes.items():
        if device_id in by_id:
            waiting[device_id] = change
        else:
            out[device_id] = "this device is no longer on the Cync account"
    alike: dict[str, list[str]] = {}
    for device_id, change in waiting.items():
        if _shared(change):
            alike.setdefault(json.dumps(change, sort_keys=True), []).append(device_id)
    done: set[str] = set()
    rooms = _members(api) if any(len(ids) > 1 for ids in alike.values()) else []
    for ids in alike.values():
        left = set(ids)
        for target, members in sorted(rooms, key=lambda r: -len(r[1])):
            if members <= left:
                error = await _send_one(api, target, waiting[next(iter(members))])
                if error is None:
                    done |= members
                    left -= members
    for device_id, change in waiting.items():
        if device_id not in done:
            out[device_id] = await _send_one(api, by_id[device_id], change)
        else:
            out[device_id] = None
    for _ in range(RETRIES):
        sent = [d for d, why in out.items() if why is None and d in waiting]
        if not sent:
            break
        await asyncio.sleep(CHECK_SECONDS)
        missed = [d for d in sent if not reported(by_id[d], waiting[d])]
        if not missed:
            break
        for device_id in missed:
            out[device_id] = await _send_one(api, by_id[device_id], waiting[device_id])
    return out


async def _opened(tokens: dict[str, Any], changes: dict[str, dict[str, Any]]) -> Any:
    async with aiohttp.ClientSession() as web:
        auth = Auth(web, user=cync._user(tokens))  # noqa: SLF001
        api = await Cync.create(auth)
        try:
            return await _all(api, changes), cync._tokens(auth.user)  # noqa: SLF001
        finally:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(api.shut_down(), 5)


def send(
    db: Session, home_id: str, changes: dict[str, dict[str, Any]]
) -> dict[str, str | None]:
    """Send every change (Cync device id -> change); each device's outcome.
    Raises CyncUnavailable when Cync cannot be reached at all."""
    saved = cync_home._login_for_home(db, home_id)  # noqa: SLF001
    seconds = (
        cync.TIMEOUT_SECONDS
        + (DEVICE_SECONDS + PACE_SECONDS) * len(changes) * (1 + RETRIES)
        + CHECK_SECONDS * RETRIES
    )
    live = cync_live.connection(home_id)
    if live is not None:
        api, loop = live

        async def limited() -> dict[str, str | None]:
            return await asyncio.wait_for(_all(api, changes), seconds)

        return dict(
            cync_home._call(  # noqa: SLF001
                lambda: cync._mapped(  # noqa: SLF001
                    lambda: asyncio.run_coroutine_threadsafe(limited(), loop).result()
                )
            )
        )
    outcome, tokens = cync_home._call(  # noqa: SLF001
        lambda: cync._run(_opened(saved["tokens"], changes))  # noqa: SLF001
    )
    cync_home._save(db, home_id, saved["email"], tokens)  # noqa: SLF001
    return dict(outcome)


def apply(
    db: Session,
    home_id: str,
    work: list[tuple[Device, list[Any]]],
    audit: dict[str, Any],
) -> tuple[int, list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Validate, send and store each device's commands (DeviceCommand list):
    (commands done, failures {"device_id", "name", "reason"}, new states)."""
    from app.routes.devices import CommandRejected, _new_state

    failed: list[dict[str, Any]] = []
    planned: dict[str, tuple[Device, str, dict[str, Any], list[Any]]] = {}
    for device, commands in work:
        flash.release(device.id)
        original = device.state
        try:
            state: dict[str, Any] = json.loads(device.state or "{}")
            for cmd in commands:
                state = _new_state(db, device, cmd)
                device.state = json.dumps(state)  # the next command builds on it
        except CommandRejected as rejected:
            device.state = original
            failed.append(
                {"device_id": device.id, "name": device.name, "reason": rejected.reason}
            )
            continue
        device.state = original
        planned[str(device.external_id)] = (device, original, state, commands)
    if not planned:
        db.commit()
        return 0, failed, {}
    changes = {
        external: change_for(device, state, [c.command for c in commands])
        for external, (device, _, state, commands) in planned.items()
    }
    try:
        outcome = send(db, home_id, changes)
    except cync_home.CyncUnavailable as error:
        outcome = dict.fromkeys(planned, error.reason)
    done, states = 0, {}
    for external, (device, _, state, commands) in planned.items():
        reason = outcome.get(external, "no answer")
        for cmd in commands:
            details = {
                "device_id": device.id,
                "command": cmd.command,
                "payload": cmd.payload,
            }
            if reason is None:
                record_event(db, "device_command", **audit, details=details)
            else:
                record_event(
                    db,
                    "device_command_rejected",
                    **audit,
                    details={**details, "reason": reason},
                )
        if reason is not None:
            failed.append(
                {"device_id": device.id, "name": device.name, "reason": reason}
            )
            continue
        device.state = json.dumps(state)
        device.last_updated = utcnow()
        states[device.id] = state
        done += len(commands)
    db.commit()
    return done, failed, states
