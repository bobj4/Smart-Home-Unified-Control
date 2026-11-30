"""Keeps the MQTT connections and the wired (GPIO) watching of the homes'
inputs (app/inputs.py) in step with their settings: run_forever checks
every CHECK_SECONDS and starts, changes or stops them.

MQTT: one paho-mqtt client per home whose MQTT inputs are on, subscribed to
each MQTT input's topic; a message equal to its "on" payload triggers it,
its "off" payload clears it (case and spaces ignored).

Wired: one thread per home whose wired inputs are on, reading the GPIO lines
every POLL_SECONDS through libgpiod (the gpiod package, Linux only; in
Docker the chip must be passed to the container, docs/INPUTS.md). A line
must read the same twice in a row (debounce). Active low (the default):
triggered when the relay pulls it to ground; the line is pulled up.

status(home_id) says how each is doing, for the Inputs panel.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import select

from app import inputs
from app.db_config import SessionLocal
from app.models import InputTrigger

log = logging.getLogger(__name__)
CHECK_SECONDS = 10
POLL_SECONDS = 0.1

# home id -> status text, per kind
_status: dict[str, dict[str, str]] = {}
_mqtt: dict[str, "MqttWatch"] = {}
_wired: dict[str, "WiredWatch"] = {}


def status(home_id: str) -> dict[str, str]:
    return dict(_status.get(home_id, {}))


def _note(home_id: str, kind: str, text: str | None) -> None:
    if text is None:
        _status.get(home_id, {}).pop(kind, None)
    else:
        _status.setdefault(home_id, {})[kind] = text


def _apply(home_id: str, trigger_id: str, triggered: bool, how: str) -> None:
    """One change from a watcher's thread, in its own session."""
    try:
        with SessionLocal() as db:
            trigger = db.get(InputTrigger, trigger_id)
            if trigger is not None and trigger.home_id == home_id:
                inputs.change(db, trigger, triggered, how)
    except Exception:
        log.exception("an input change could not be handled")


def matches(payload: bytes | str, wanted: str) -> bool:
    text = payload.decode(errors="replace") if isinstance(payload, bytes) else payload
    return text.strip().lower() == wanted.strip().lower()


# ------------------------------------------------------------ MQTT


class MqttWatch:
    """One home's broker connection and its topics."""

    def __init__(
        self,
        home_id: str,
        config: tuple[Any, ...],
        topics: dict[str, list[tuple[str, str, str]]],
    ):
        import paho.mqtt.client as mqtt

        self.home_id, self.config, self.topics = home_id, config, topics
        host, port, username, password, tls = config
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=f"smart-home-{home_id[:8]}"
        )
        if username:
            self.client.username_pw_set(username, password)
        if tls:
            self.client.tls_set()
        self.client.on_connect = self._connected
        self.client.on_disconnect = self._disconnected
        self.client.on_message = self._message
        self.client.reconnect_delay_set(1, 60)
        _note(home_id, "mqtt", "connecting")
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
            _note(self.home_id, "mqtt", f"refused: {reason}")
            return
        _note(self.home_id, "mqtt", "connected")
        for topic in self.topics:
            client.subscribe(topic)

    def _disconnected(
        self,
        client: Any,
        userdata: Any,
        flags: Any,
        reason: Any,
        properties: Any = None,
    ) -> None:
        _note(self.home_id, "mqtt", f"not connected ({reason}); trying again")

    def _message(self, client: Any, userdata: Any, message: Any) -> None:
        for trigger_id, on, off in self.topics.get(message.topic, []):
            if matches(message.payload, on):
                _apply(self.home_id, trigger_id, True, "mqtt")
            elif matches(message.payload, off):
                _apply(self.home_id, trigger_id, False, "mqtt")

    def stop(self) -> None:
        self.client.loop_stop()
        self.client.disconnect()


# ------------------------------------------------------------ wired


def _open_lines(chip: str, lines: dict[int, bool]) -> Any:
    """Ask libgpiod for the lines as inputs (pulled up when active low)."""
    import gpiod
    from gpiod.line import Bias, Direction

    config: dict[Any, Any] = {
        line: gpiod.LineSettings(
            direction=Direction.INPUT, bias=Bias.PULL_UP if low else Bias.PULL_DOWN
        )
        for line, low in lines.items()
    }
    return gpiod.request_lines(chip, consumer="smart-home-inputs", config=config)


class WiredWatch:
    """One home's GPIO lines, read in a thread."""

    def __init__(
        self,
        home_id: str,
        config: tuple[Any, ...],
        opener: Callable[[str, dict[int, bool]], Any] = _open_lines,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.home_id, self.config = home_id, config
        self.chip, self.lines = config  # lines: ((line, trigger id, active low), ...)
        self.opener, self.sleep = opener, sleep
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        try:
            request = self.opener(self.chip, {line: low for line, _, low in self.lines})
        except Exception as error:  # no gpiod, no chip, a line in use...
            _note(
                self.home_id, "wired", f"not available: {type(error).__name__}: {error}"
            )
            return
        _note(
            self.home_id, "wired", f"watching {len(self.lines)} line(s) on {self.chip}"
        )
        seen: dict[int, bool | None] = {line: None for line, _, _ in self.lines}
        steady: dict[int, bool | None] = dict(seen)
        try:
            while not self.stopping.is_set():
                for line, trigger_id, low in self.lines:
                    active = bool(int(request.get_value(line)))  # Value.ACTIVE is 1
                    on = not active if low else active
                    if seen[line] == on and steady[line] != on:
                        steady[line] = on
                        _apply(self.home_id, trigger_id, on, "wired")
                    seen[line] = on
                self.sleep(POLL_SECONDS)
        except Exception as error:
            _note(self.home_id, "wired", f"stopped: {type(error).__name__}: {error}")
        finally:
            try:
                request.release()
            except Exception as error:  # already gone
                log.debug("GPIO lines released already: %s", error)

    def stop(self) -> None:
        self.stopping.set()


# ------------------------------------------------------------ keeping in step


def wanted(db: Any) -> tuple[dict[str, tuple[Any, ...]], dict[str, tuple[Any, ...]]]:
    """What should run: home id -> config, for MQTT and for wired."""
    mqtt: dict[str, tuple[Any, ...]] = {}
    wired: dict[str, tuple[Any, ...]] = {}
    from app.features import integration_enabled

    homes = set(db.scalars(select(InputTrigger.home_id).distinct()))
    for row in (inputs.settings_for(db, home_id) for home_id in sorted(homes)):
        triggers = [
            t
            for t in db.scalars(
                select(InputTrigger).where(
                    InputTrigger.home_id == row.home_id, InputTrigger.enabled.is_(True)
                )
            )
        ]
        if row.mqtt_host and integration_enabled(db, row.home_id, "mqtt_inputs"):
            topics: dict[str, list[tuple[str, str, str]]] = {}
            for t in triggers:
                if t.source == "mqtt" and t.topic:
                    topics.setdefault(t.topic, []).append(
                        (t.id, t.on_payload, t.off_payload)
                    )
            if topics:
                broker = (
                    row.mqtt_host,
                    row.mqtt_port,
                    row.mqtt_username,
                    inputs.mqtt_password(db, row.home_id),
                    row.mqtt_tls,
                )
                mqtt[row.home_id] = (
                    broker,
                    tuple(sorted((k, tuple(v)) for k, v in topics.items())),
                )
        if integration_enabled(db, row.home_id, "wired_inputs"):
            lines = tuple(
                sorted(
                    (t.line, t.id, t.active_low)
                    for t in triggers
                    if t.source == "wired" and t.line is not None
                )
            )
            if lines:
                wired[row.home_id] = (row.wired_chip, lines)
    return mqtt, wired


def reconcile() -> None:
    with SessionLocal() as db:
        mqtt, wired = wanted(db)
    for home_id in list(_mqtt):
        if mqtt.get(home_id) != _mqtt[home_id].config:
            _mqtt.pop(home_id).stop()
            _note(home_id, "mqtt", None)
    for home_id, config in mqtt.items():
        if home_id not in _mqtt:
            broker, topics = config
            try:
                watch = MqttWatch(home_id, broker, {k: list(v) for k, v in topics})
            except Exception as error:
                _note(
                    home_id, "mqtt", f"could not start: {type(error).__name__}: {error}"
                )
                continue
            watch.config = config
            _mqtt[home_id] = watch
    for home_id in list(_wired):
        if wired.get(home_id) != _wired[home_id].config:
            _wired.pop(home_id).stop()
            _note(home_id, "wired", None)
    for home_id, config in wired.items():
        if home_id not in _wired:
            _wired[home_id] = WiredWatch(home_id, config)


async def run_forever() -> None:
    while True:
        try:
            await asyncio.to_thread(reconcile)
        except Exception:
            log.exception("inputs could not be kept in step")
        await asyncio.sleep(CHECK_SECONDS)
