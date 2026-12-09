"""Thermostat (and water heater) commands, one at a time per device.

A thermostat takes a few seconds to take each change (a Cync one is
written, then read back). Pressing + three times used to send three
writes at once, which collided. Now each device's commands wait their turn,
and a temperature change still waiting when a newer one for the same set
point arrives is dropped: only the latest is written. At most MAX_WAITING
commands wait per device; more are refused until some are done.
"""

import threading
from collections.abc import Callable
from typing import Any

QUEUED_TYPES = ("thermostat", "water_heater")
TEMPERATURE_COMMANDS = ("set_temperature", "set_cool_temperature")
MAX_WAITING = 10


class QueueFull(Exception):
    """Too many changes waiting for this device."""


_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
_waiting: dict[str, int] = {}
_latest: dict[tuple[str, str], int] = {}


def run(
    device_id: str, device_type: str, command: str, send: Callable[[], Any]
) -> bool:
    """Send in turn; False when a newer temperature replaced this one
    before its turn (nothing sent). Raises QueueFull."""
    if device_type not in QUEUED_TYPES:
        send()
        return True
    key = (device_id, command)
    with _guard:
        if _waiting.get(device_id, 0) >= MAX_WAITING:
            raise QueueFull
        _waiting[device_id] = _waiting.get(device_id, 0) + 1
        ticket = _latest[key] = _latest.get(key, 0) + 1
        lock = _locks.setdefault(device_id, threading.Lock())
    try:
        with lock:
            if command in TEMPERATURE_COMMANDS and _latest[key] != ticket:
                return False  # a newer temperature is waiting: it goes instead
            send()
            return True
    finally:
        with _guard:
            _waiting[device_id] -= 1
