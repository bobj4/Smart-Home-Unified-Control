"""A UPS through NUT (Network UPS Tools): its upsd answers plain text on TCP
port 3493. LIST UPS names the UPSes; LIST VAR <ups> gives their readings
(ups.status "OL", "OB LB", battery.charge, battery.runtime in seconds,
ups.load). Reading needs no login on a default upsd; a login is sent when
one is given. Tests replace these functions.
"""

import re
import socket
from typing import Any

PORT = 3493
TIMEOUT = 5
LINE = re.compile(r'^(UPS|VAR) (\S+) (?:(\S+) )?"(.*)"$')


class NutError(Exception):
    """No answer, or upsd refused."""


def _talk(
    host: str, port: int, commands: list[str], login: tuple[str, str] | None
) -> list[str]:
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT) as sock:
            stream = sock.makefile("rwb")
            lines: list[str] = []
            sent = []
            if login:
                sent += [f"USERNAME {login[0]}", f"PASSWORD {login[1]}"]
            for command in sent + commands:
                stream.write((command + "\n").encode())
                stream.flush()
                first = stream.readline().decode(errors="replace").strip()
                if first.startswith("ERR"):
                    raise NutError(f"upsd: {first.removeprefix('ERR ').lower()}")
                if not first.startswith("BEGIN LIST"):
                    continue  # OK for the login
                while True:
                    line = stream.readline().decode(errors="replace").strip()
                    if not line or line.startswith("END LIST"):
                        break
                    lines.append(line)
            stream.write(b"LOGOUT\n")
            stream.flush()
            return lines
    except OSError as error:
        raise NutError(f"upsd at {host}:{port}: {error}") from None


def list_ups(
    host: str, port: int = PORT, login: tuple[str, str] | None = None
) -> dict[str, str]:
    """UPS name -> its description."""
    found = {}
    for line in _talk(host, port, ["LIST UPS"], login):
        match = LINE.match(line)
        if match and match.group(1) == "UPS":
            found[match.group(2)] = match.group(4)
    return found


def read(
    host: str, port: int, ups: str, login: tuple[str, str] | None = None
) -> dict[str, str]:
    """The UPS's variables: name -> value."""
    found = {}
    for line in _talk(host, port, [f"LIST VAR {ups}"], login):
        match = LINE.match(line)
        if match and match.group(1) == "VAR" and match.group(3):
            found[match.group(3)] = match.group(4)
    if not found:
        raise NutError(f"upsd has no UPS called {ups}")
    return found


def summary(variables: dict[str, Any]) -> dict[str, Any]:
    """{"status", "battery", "runtime", "load"} as shown on its card."""
    flags = str(variables.get("ups.status", "")).split()
    if "OB" in flags and "LB" in flags:
        status = "Low battery"
    elif "OB" in flags:
        status = "On battery"
    elif "OL" in flags:
        status = "On mains"
    else:
        status = " ".join(flags) or "Unknown"
    out: dict[str, Any] = {"status": status}
    if "battery.charge" in variables:
        out["battery"] = f"{round(float(variables['battery.charge']))}%"
    if "battery.runtime" in variables:
        out["runtime"] = f"{round(float(variables['battery.runtime']) / 60)} min"
    if "ups.load" in variables:
        out["load"] = f"{round(float(variables['ups.load']))}%"
    return out
