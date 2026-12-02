"""Govee lights on the home network: Govee's LAN API, JSON over UDP, no
login. "LAN Control" must be turned on for each light in the Govee Home
app. Tests replace these functions.

- scan: multicast to 239.255.255.250:4001; each light answers to port 4002
  with its IP, device id and model (sku);
- devStatus to the light's port 4003; it answers to port 4002 (onOff,
  brightness 1-100, color r/g/b, colorTemInKelvin);
- turn, brightness, colorwc to port 4003 (no answer).
Answers always come to port 4002, so this server listens there while it
waits (one socket at a time: reads are done together).
"""

import json
import socket
import threading
import time
from typing import Any

SCAN = ("239.255.255.250", 4001)
LISTEN_PORT = 4002
CONTROL_PORT = 4003
WAIT = 2.0
# One listener on LISTEN_PORT at a time (a refresh pass and a search could
# otherwise take each other's answers).
_listening = threading.Lock()


class GoveeError(Exception):
    """No answer, or the port is in use."""


def _message(cmd: str, data: dict[str, Any]) -> bytes:
    return json.dumps({"msg": {"cmd": cmd, "data": data}}).encode()


def _listener() -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("", LISTEN_PORT))  # the lights answer to this port
    except OSError as error:
        sock.close()
        raise GoveeError(f"cannot listen on UDP {LISTEN_PORT}: {error}") from None
    sock.settimeout(0.3)
    return sock


def _collect(
    sock: socket.socket, wanted: str, seconds: float, stop: Any = None
) -> dict[str, dict[str, Any]]:
    """Answers with that cmd, by sender IP, for `seconds` (or until stop())."""
    got: dict[str, dict[str, Any]] = {}
    end = time.monotonic() + seconds
    while time.monotonic() < end and not (stop and stop(got)):
        try:
            data, (ip, _port) = sock.recvfrom(4096)
        except TimeoutError:
            continue
        try:
            msg = json.loads(data.decode(errors="replace")).get("msg", {})
        except ValueError:
            continue
        if msg.get("cmd") == wanted and isinstance(msg.get("data"), dict):
            got[ip] = msg["data"]
    return got


def scan(seconds: float = 2.5) -> list[dict[str, Any]]:
    """[{"id", "host", "model"}] of the lights that answered."""
    with _listening:
        sock = _listener()
        try:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.sendto(_message("scan", {"account_topic": "reserve"}), SCAN)
            found = _collect(sock, "scan", seconds)
        except OSError as error:
            raise GoveeError(f"could not search the network: {error}") from None
        finally:
            sock.close()
    return [
        {
            "id": str(d.get("device") or ip).lower(),
            "host": d.get("ip") or ip,
            "model": d.get("sku") or "",
        }
        for ip, d in found.items()
    ]


def state_of(data: dict[str, Any]) -> dict[str, Any]:
    state: dict[str, Any] = {"on": bool(data.get("onOff"))}
    if isinstance(data.get("brightness"), int):
        state["brightness"] = data["brightness"]
    kelvin = data.get("colorTemInKelvin")
    color = data.get("color") or {}
    if kelvin:
        state |= {"color_mode": "temp", "color_temp": int(kelvin)}
    elif all(isinstance(color.get(c), int) for c in "rgb"):
        state |= {
            "color_mode": "rgb",
            "color": "#{:02x}{:02x}{:02x}".format(color["r"], color["g"], color["b"]),
        }
    return state


def read_all(hosts: list[str], seconds: float = WAIT) -> dict[str, dict[str, Any]]:
    """Each light's state, by address (missing: it did not answer)."""
    if not hosts:
        return {}
    with _listening:
        sock = _listener()
        try:
            for host in hosts:
                sock.sendto(_message("devStatus", {}), (host, CONTROL_PORT))
            got = _collect(
                sock, "devStatus", seconds, stop=lambda g: len(g) >= len(set(hosts))
            )
        except OSError as error:
            raise GoveeError(f"could not read the lights: {error}") from None
        finally:
            sock.close()
    return {ip: state_of(data) for ip, data in got.items() if ip in hosts}


def messages_for(command: str, state: dict[str, Any]) -> list[bytes]:
    if command in ("turn_on", "turn_off"):
        return [_message("turn", {"value": 1 if command == "turn_on" else 0})]
    if command == "set_brightness":
        if state["brightness"] == 0:
            return [_message("turn", {"value": 0})]
        return [_message("brightness", {"value": state["brightness"]})]
    if command == "set_color_temp":
        white = {
            "color": {"r": 255, "g": 255, "b": 255},
            "colorTemInKelvin": state["color_temp"],
        }
        return [_message("turn", {"value": 1}), _message("colorwc", white)]
    if command == "set_color":
        color = state["color"].lstrip("#")
        r, g, b = (int(color[i : i + 2], 16) for i in (0, 2, 4))
        rgb = {"color": {"r": r, "g": g, "b": b}, "colorTemInKelvin": 0}
        return [_message("turn", {"value": 1}), _message("colorwc", rgb)]
    raise GoveeError("unsupported command")


def send(host: str, command: str, state: dict[str, Any]) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for message in messages_for(command, state):
            sock.sendto(message, (host, CONTROL_PORT))
    except OSError as error:
        raise GoveeError(f"{host}: {error}") from None
    finally:
        sock.close()
