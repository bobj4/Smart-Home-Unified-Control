"""Flashing lights: a scene (or schedule) step "flash" on a light or a group.

Payload: {"times" (1 to MAX_TIMES, or 0: until stopped), "on_seconds" (how
long a flash lasts), "off_seconds" (how long between flashes)}, seconds
from MIN_SECONDS to MAX_SECONDS, at most MAX_TOTAL_SECONDS in all (when
counted).

A flash is the light on for on_seconds, then off for off_seconds. A light
that is on first goes off for off_seconds, so the first flash shows. When
done, each light is back on or off as it was (its brightness and color are
not touched). The flashing runs in the background, after the scene's other
steps, so it shows what they set; a light already flashing is left to
finish. Each on and off is sent like any command, without filling the
Activity Log: one "light_flash" entry covers it.

Stopping: the scene's Stop flashing button (stop_scene), its Reset, or any
command to a light (app/routes/devices.apply_command calls release: that
light stops and keeps what it was told; the rest flash on). A restart of
the server ends every flash.
"""

import json
import logging
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.audit import record_event
from app.db_config import SessionLocal
from app.models import Device, utcnow

log = logging.getLogger(__name__)
COMMAND = "flash"
MAX_TIMES = 20
MIN_SECONDS = 0.5
MAX_SECONDS = 10.0
MAX_TOTAL_SECONDS = 300.0
DEFAULTS = {"times": 3, "on_seconds": 1.0, "off_seconds": 1.0}


@dataclass
class Run:
    """One flashing: its lights (a light leaves when released) and its stop."""

    home_id: str
    scene_id: str | None
    lights: set[str]
    stop: threading.Event = field(default_factory=threading.Event)


_runs: dict[str, Run] = {}
_lock = threading.Lock()


class FlashError(ValueError):
    """A flash step that does not fit."""


def check(payload: dict[str, Any]) -> dict[str, Any]:
    """The payload, checked: raises FlashError."""
    if set(payload) != set(DEFAULTS):
        raise FlashError("payload must contain exactly: off_seconds, on_seconds, times")
    times = payload["times"]
    if (
        isinstance(times, bool)
        or not isinstance(times, int)
        or not 0 <= times <= MAX_TIMES
    ):
        raise FlashError(
            f"times must be a whole number from 0 (until stopped) to {MAX_TIMES}"
        )
    out: dict[str, Any] = {"times": times}
    for key in ("on_seconds", "off_seconds"):
        value = payload[key]
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise FlashError(f"{key} must be a number")
        if not MIN_SECONDS <= value <= MAX_SECONDS:
            raise FlashError(f"{key} must be from {MIN_SECONDS} to {MAX_SECONDS:g}")
        out[key] = round(float(value), 1)
    total = times * (out["on_seconds"] + out["off_seconds"])
    if total > MAX_TOTAL_SECONDS:
        raise FlashError(f"at most {MAX_TOTAL_SECONDS:g} seconds of flashing in all")
    return out


def _flashing() -> set[str]:
    return {light for run in _runs.values() for light in run.lights}


def start(
    home_id: str,
    device_ids: list[str],
    payload: dict[str, Any],
    user_id: str | None,
    scene_id: str | None = None,
) -> list[str]:
    """Begin flashing these lights in the background; returns the ones
    started (not those already flashing)."""
    checked = check(payload)
    with _lock:
        busy = _flashing()
        mine = [d for d in dict.fromkeys(device_ids) if d not in busy]
        if not mine:
            return []
        run_id = secrets.token_hex(8)
        run = Run(home_id, scene_id, set(mine))
        _runs[run_id] = run
    thread = threading.Thread(
        target=_flash, args=(run_id, run, list(mine), checked, user_id), daemon=True
    )
    thread.start()
    return mine


def stop_scene(home_id: str, scene_id: str) -> int:
    """Stop the scene's flashing (its lights end as they were); how many lights."""
    with _lock:
        runs = [
            r for r in _runs.values() if (r.home_id, r.scene_id) == (home_id, scene_id)
        ]
        for run in runs:
            run.stop.set()
        return sum(len(r.lights) for r in runs)


def release(device_id: str) -> None:
    """Someone commanded this light: it stops flashing and keeps what it was told."""
    with _lock:
        for run in _runs.values():
            run.lights.discard(device_id)
            if not run.lights:
                run.stop.set()


def flashing_scenes(home_id: str) -> set[str]:
    with _lock:
        return {
            r.scene_id
            for r in _runs.values()
            if r.home_id == home_id and r.scene_id and r.lights and not r.stop.is_set()
        }


def _switch(db: Any, device: Device, on: bool) -> bool:
    """One on or off; False when the light cannot take it."""
    from app.device_io import DeviceUnavailable, send_to_device
    from app.routes.devices import CommandRejected, DeviceCommand, _new_state

    command = DeviceCommand(command="turn_on" if on else "turn_off", payload={})
    try:
        state = _new_state(db, device, command)
        send_to_device(db, device, command.command, {}, state)
    except (CommandRejected, DeviceUnavailable) as error:
        log.info("flash: %s: %s", device.name, getattr(error, "reason", error))
        return False
    device.state = json.dumps(state)
    device.last_updated = utcnow()
    db.commit()
    return True


def _flash(
    run_id: str,
    run: Run,
    device_ids: list[str],
    payload: dict[str, Any],
    user_id: str | None,
    wait: Callable[[float], bool] | None = None,
) -> None:
    """Flash the run's lights; wait(seconds) returns True when told to stop."""
    pause = wait or run.stop.wait

    def switch_all(db: Any, devices: list[Device], on: bool) -> list[Device]:
        kept = []
        for device in devices:
            if device.id not in run.lights:
                continue  # released: someone commanded it
            if _switch(db, device, on):
                kept.append(device)
        return kept

    try:
        with SessionLocal() as db:
            lights = [
                d
                for d in (db.get(Device, i) for i in device_ids)
                if d is not None and d.home_id == run.home_id
            ]
            was_on = {d.id: bool(json.loads(d.state or "{}").get("on")) for d in lights}
            record_event(
                db,
                "light_flash",
                user_id=user_id,
                home_id=run.home_id,
                details={"device_ids": [d.id for d in lights], **payload},
            )
            working = list(lights)
            stopped = False
            if any(was_on.values()):  # off first, so the first flash shows
                on_now = [d for d in working if was_on[d.id]]
                switch_all(db, on_now, False)
                stopped = pause(payload["off_seconds"])
            number = 0
            while (
                not stopped
                and working
                and (payload["times"] == 0 or number < payload["times"])
            ):
                working = switch_all(db, working, True)
                stopped = pause(payload["on_seconds"])
                working = switch_all(db, working, False)
                number += 1
                last = payload["times"] and number >= payload["times"]
                if not stopped and not last:
                    stopped = pause(payload["off_seconds"])
            for device in lights:  # back as they were (not one someone commanded)
                if device.id not in run.lights:
                    continue
                db.refresh(device)
                if was_on[device.id] != bool(
                    json.loads(device.state or "{}").get("on")
                ):
                    _switch(db, device, was_on[device.id])
    except Exception:  # a background thread: note it, never crash the server
        log.exception("flashing lights failed")
    finally:
        with _lock:
            _runs.pop(run_id, None)
