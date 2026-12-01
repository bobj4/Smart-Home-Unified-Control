"""WiZ lights and plugs on the home network: JSON over UDP port 38899, no
login. Tests replace these functions.

- getSystemConfig: the MAC and the module name (its kind: "RGB" color and
  white, "TW" white, "DW" dimmable; "SOCKET" a plug);
- getPilot: on, dimming (10-100), temp (kelvin), r/g/b;
- setPilot: the same, to change them.
Found by a broadcast of getPilot to the home network (each light answers).
"""

import json
import socket
import time
from typing import Any

PORT = 38899
TIMEOUT = 1.5
MIN_DIMMING = 10


class WizError(Exception):
    """The light did not answer, or refused."""


def _ask(
    host: str, method: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    message = json.dumps({"id": 1, "method": method, "params": params or {}}).encode()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(TIMEOUT)
    try:
        for _ in range(2):  # UDP: one more try
            sock.sendto(message, (host, PORT))
            try:
                data, _addr = sock.recvfrom(4096)
            except TimeoutError:
                continue
            reply = json.loads(data.decode(errors="replace") or "{}")
            if "error" in reply:
                raise WizError(
                    f"{host} refused: {reply['error'].get('message', reply['error'])}"
                )
            result = reply.get("result")
            return result if isinstance(result, dict) else {}
    except (OSError, ValueError) as error:
        raise WizError(f"{host}: {error}") from None
    finally:
        sock.close()
    raise WizError(f"{host} did not answer")


def kind(module: str) -> dict[str, Any]:
    """What a module name says the device does."""
    name = module.upper()
    if "SOCKET" in name:
        return {"type": "plug", "dimming": False, "white": False, "color": False}
    return {
        "type": "light",
        "dimming": True,
        "white": "RGB" in name or "TW" in name,
        "color": "RGB" in name,
    }


def describe(host: str) -> dict[str, Any]:
    """{"id" (the MAC), "host", "module", and kind()}."""
    config = _ask(host, "getSystemConfig")
    mac = str(config.get("mac") or "").lower()
    if not mac:
        raise WizError(f"{host} is not a WiZ device")
    module = str(config.get("moduleName") or "")
    return {"id": mac, "host": host, "module": module, **kind(module)}


def state_of(pilot: dict[str, Any]) -> dict[str, Any]:
    state: dict[str, Any] = {"on": bool(pilot.get("state"))}
    if isinstance(pilot.get("dimming"), int):
        state["brightness"] = pilot["dimming"]
    if pilot.get("temp"):
        state |= {"color_mode": "temp", "color_temp": int(pilot["temp"])}
    elif all(isinstance(pilot.get(c), int) for c in "rgb"):
        state |= {
            "color_mode": "rgb",
            "color": "#{:02x}{:02x}{:02x}".format(pilot["r"], pilot["g"], pilot["b"]),
        }
    return state


def read(host: str) -> dict[str, Any]:
    return state_of(_ask(host, "getPilot"))


def pilot_for(command: str, state: dict[str, Any]) -> dict[str, Any]:
    if command in ("turn_on", "turn_off"):
        return {"state": command == "turn_on"}
    if command == "set_brightness":
        if state["brightness"] == 0:
            return {"state": False}
        return {"state": True, "dimming": max(MIN_DIMMING, state["brightness"])}
    if command == "set_color_temp":
        return {"state": True, "temp": state["color_temp"]}
    if command == "set_color":
        color = state["color"].lstrip("#")
        r, g, b = (int(color[i : i + 2], 16) for i in (0, 2, 4))
        return {"state": True, "r": r, "g": g, "b": b}
    raise WizError("unsupported command")


def send(host: str, command: str, state: dict[str, Any]) -> None:
    _ask(host, "setPilot", pilot_for(command, state))


def discover(broadcast: str, seconds: float = 2.5) -> list[str]:
    """The addresses that answered a broadcast getPilot."""
    message = json.dumps({"id": 1, "method": "getPilot", "params": {}}).encode()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(0.3)
    found: list[str] = []
    try:
        sock.sendto(message, (broadcast, PORT))
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                _data, (ip, _port) = sock.recvfrom(4096)
            except TimeoutError:
                continue
            if ip not in found:
                found.append(ip)
    except OSError as error:
        raise WizError(f"could not search the network: {error}") from None
    finally:
        sock.close()
    return found
