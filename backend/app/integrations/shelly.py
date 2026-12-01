"""Shelly relays, plugs and power meters on the home network, over HTTP
(no account; a device with a password is not supported). Tests replace
these functions.

- Gen 2 and 3 (Plus, Pro, Mini): /rpc/Shelly.GetDeviceInfo, /rpc/Shelly.GetStatus
  ("switch:N" relays with apower and aenergy.total in Wh; "pm1:N" meters;
  "em:N" three-phase and "em1:N" meters with their "emdata"/"em1data"
  totals), /rpc/Switch.Set;
- Gen 1: /shelly, /status ("relays", "meters" with total in watt-minutes,
  "emeters" with total in Wh), /relay/N?turn=on|off.

Each relay is a channel ("switch"), each meter another ("meter"):
{"key", "kind", "name"}; a reading is {key: {"on"?, "power_w", "total_wh"}}.
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

PORT = 80
TIMEOUT = 4
SCAN_TIMEOUT = 1.0


class ShellyError(Exception):
    """No answer, a password, or not a Shelly."""


def _get(host: str, path: str, timeout: float = TIMEOUT) -> Any:
    try:
        reply = requests.get(f"http://{host}:{PORT}{path}", timeout=timeout)
    except requests.RequestException as error:
        raise ShellyError(f"{host}: {type(error).__name__}") from None
    if reply.status_code == 401:
        raise ShellyError(
            f"{host} has a password: turn it off in the Shelly app to use it here"
        )
    if reply.status_code != 200:
        raise ShellyError(f"{host} answered {reply.status_code}")
    try:
        return reply.json()
    except ValueError:
        raise ShellyError(f"{host} is not a Shelly") from None


def describe(host: str, timeout: float = TIMEOUT) -> dict[str, Any]:
    """{"mac", "gen", "model", "name", "channels"}."""
    info = _get(host, "/shelly", timeout)
    if not isinstance(info, dict) or not info.get("mac"):
        raise ShellyError(f"{host} is not a Shelly")
    gen = int(info.get("gen") or 1)
    model = str(info.get("model") or info.get("type") or "Shelly")
    name = str(info.get("name") or "") or None
    channels: list[dict[str, Any]] = []
    if gen >= 2:
        status = _get(host, "/rpc/Shelly.GetStatus", timeout)
        for key in sorted(status):
            kind, _, number = key.partition(":")
            if kind == "switch" and "apower" in status[key]:
                channels.append(
                    {"key": key, "kind": "switch", "name": f"Relay {int(number) + 1}"}
                )
            elif kind == "switch":
                channels.append(
                    {
                        "key": key,
                        "kind": "switch",
                        "name": f"Relay {int(number) + 1}",
                        "no_meter": True,
                    }
                )
            elif kind in ("pm1", "em", "em1"):
                channels.append(
                    {"key": key, "kind": "meter", "name": f"Meter {int(number) + 1}"}
                )
    else:
        status = _get(host, "/status", timeout)
        for number, _relay in enumerate(status.get("relays") or []):
            channels.append(
                {
                    "key": f"relay:{number}",
                    "kind": "switch",
                    "name": f"Relay {number + 1}",
                }
            )
        for number, _meter in enumerate(status.get("emeters") or []):
            channels.append(
                {
                    "key": f"emeter:{number}",
                    "kind": "meter",
                    "name": f"Meter {number + 1}",
                }
            )
    if not channels:
        raise ShellyError(f"{host}: nothing here to switch or measure")
    return {
        "mac": str(info["mac"]).lower().replace(":", ""),
        "gen": gen,
        "model": model,
        "name": name,
        "channels": channels,
    }


def read(host: str, gen: int) -> dict[str, dict[str, Any]]:
    """Each channel now: on (relays), power_w and total_wh (when measured)."""
    out: dict[str, dict[str, Any]] = {}
    if gen >= 2:
        status = _get(host, "/rpc/Shelly.GetStatus")
        for key, value in status.items():
            kind, _, number = key.partition(":")
            if not isinstance(value, dict):
                continue
            if kind == "switch":
                out[key] = {"on": bool(value.get("output"))}
                if "apower" in value:
                    out[key] |= {
                        "power_w": float(value["apower"]),
                        "total_wh": float((value.get("aenergy") or {}).get("total", 0)),
                    }
            elif kind == "pm1":
                out[key] = {
                    "power_w": float(value.get("apower", 0)),
                    "total_wh": float((value.get("aenergy") or {}).get("total", 0)),
                }
            elif kind == "em":
                data = status.get(f"emdata:{number}") or {}
                out[key] = {
                    "power_w": float(value.get("total_act_power", 0)),
                    "total_wh": float(data.get("total_act", 0)),
                }
            elif kind == "em1":
                data = status.get(f"em1data:{number}") or {}
                out[key] = {
                    "power_w": float(value.get("act_power", 0)),
                    "total_wh": float(data.get("total_act_energy", 0)),
                }
        return out
    status = _get(host, "/status")
    meters = status.get("meters") or []
    for number, relay in enumerate(status.get("relays") or []):
        reading: dict[str, Any] = {"on": bool(relay.get("ison"))}
        if number < len(meters):
            reading |= {
                "power_w": float(meters[number].get("power", 0)),
                "total_wh": float(meters[number].get("total", 0)) / 60,
            }
        out[f"relay:{number}"] = reading
    for number, meter in enumerate(status.get("emeters") or []):
        out[f"emeter:{number}"] = {
            "power_w": float(meter.get("power", 0)),
            "total_wh": float(meter.get("total", 0)),
        }
    return out


def switch(host: str, gen: int, key: str, on: bool) -> None:
    number = key.partition(":")[2]
    if gen >= 2:
        _get(host, f"/rpc/Switch.Set?id={int(number)}&on={'true' if on else 'false'}")
    else:
        _get(host, f"/relay/{int(number)}?turn={'on' if on else 'off'}")


def scan(hosts: list[str]) -> list[tuple[str, dict[str, Any]]]:
    """The Shellys among these addresses (asked side by side)."""

    def ask(host: str) -> tuple[str, dict[str, Any]] | None:
        try:
            return host, describe(host, SCAN_TIMEOUT)
        except ShellyError:
            return None

    with ThreadPoolExecutor(max_workers=32) as pool:
        return [found for found in pool.map(ask, hosts) if found]
