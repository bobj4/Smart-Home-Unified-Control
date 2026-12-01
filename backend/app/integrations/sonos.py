"""Sonos speakers on the home network: UPnP (SOAP over HTTP port 1400), no
account. Tests replace these functions.

- found by SSDP (a multicast M-SEARCH for ZonePlayer), or added by address;
- described by /xml/device_description.xml (room name, model, its id);
- AVTransport: play, pause, what it plays and where (to put it back after
  an announcement), play a URL; RenderingControl: volume.
Replies are read with regular expressions (and unescaped), like Roku's: no
XML parser is given what the network sends.
"""

import contextlib
import html
import re
import socket
import time
from typing import Any

import requests

PORT = 1400
TIMEOUT = 5
SERVICES = {
    "AVTransport": "/MediaRenderer/AVTransport/Control",
    "RenderingControl": "/MediaRenderer/RenderingControl/Control",
}
SSDP = ("239.255.255.250", 1900)
SEARCH = (
    "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
    'MAN: "ssdp:discover"\r\nMX: 1\r\n'
    "ST: urn:schemas-upnp-org:device:ZonePlayer:1\r\n\r\n"
)


class SonosError(Exception):
    """The speaker did not answer, or refused."""


def _tag(text: str, name: str) -> str | None:
    found = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
    return html.unescape(found.group(1)) if found else None


def soap(
    host: str, service: str, action: str, args: dict[str, Any] | None = None
) -> str:
    urn = f"urn:schemas-upnp-org:service:{service}:1"
    params = {"InstanceID": 0, **(args or {})}
    if service == "RenderingControl":
        params.setdefault("Channel", "Master")
    inner = "".join(
        f"<{k}>{html.escape(str(v), quote=False)}</{k}>" for k, v in params.items()
    )
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"'
        ' s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{urn}">{inner}</u:{action}></s:Body></s:Envelope>'
    )
    try:
        reply = requests.post(
            f"http://{host}:{PORT}{SERVICES[service]}",
            data=body.encode(),
            headers={
                "Content-Type": 'text/xml; charset="utf-8"',
                "SOAPACTION": f'"{urn}#{action}"',
            },
            timeout=TIMEOUT,
        )
    except requests.RequestException as error:
        raise SonosError(f"{host}: {type(error).__name__}") from None
    if reply.status_code != 200:
        code = _tag(reply.text, "errorCode") or reply.status_code
        raise SonosError(f"{host} refused {action} (error {code})")
    return reply.text


def describe(host: str) -> dict[str, Any]:
    """{"id" (RINCON_...), "host", "name" (its room), "model"}."""
    try:
        reply = requests.get(
            f"http://{host}:{PORT}/xml/device_description.xml", timeout=TIMEOUT
        )
    except requests.RequestException as error:
        raise SonosError(f"{host}: {type(error).__name__}") from None
    udn = _tag(reply.text, "UDN") if reply.status_code == 200 else None
    if not udn or "RINCON" not in udn:
        raise SonosError(f"{host} is not a Sonos speaker")
    return {
        "id": udn.removeprefix("uuid:"),
        "host": host,
        "name": _tag(reply.text, "roomName") or "Sonos",
        "model": _tag(reply.text, "modelName") or "",
    }


def read(host: str) -> dict[str, Any]:
    """{"playing", "volume", "title"}."""
    transport = _tag(
        soap(host, "AVTransport", "GetTransportInfo"), "CurrentTransportState"
    )
    volume = _tag(soap(host, "RenderingControl", "GetVolume"), "CurrentVolume")
    position = soap(host, "AVTransport", "GetPositionInfo")
    meta = _tag(position, "TrackMetaData") or ""
    title = _tag(meta, "dc:title")
    state: dict[str, Any] = {
        "playing": transport == "PLAYING",
        "volume": int(volume) if volume and volume.isdigit() else None,
    }
    if title:
        state["title"] = title[:120]
    return state


def play(host: str) -> None:
    soap(host, "AVTransport", "Play", {"Speed": 1})


def pause(host: str) -> None:
    soap(host, "AVTransport", "Pause")


def set_volume(host: str, volume: int) -> None:
    soap(host, "RenderingControl", "SetVolume", {"DesiredVolume": volume})


def snapshot(host: str) -> dict[str, Any]:
    """What it plays, where, and how loud: to put back after a clip."""
    media = soap(host, "AVTransport", "GetMediaInfo")
    position = soap(host, "AVTransport", "GetPositionInfo")
    return {
        "uri": _tag(media, "CurrentURI") or "",
        "meta": _tag(media, "CurrentURIMetaData") or "",
        "track": _tag(position, "Track") or "1",
        "time": _tag(position, "RelTime") or "0:00:00",
        "playing": _tag(
            soap(host, "AVTransport", "GetTransportInfo"), "CurrentTransportState"
        )
        == "PLAYING",
        "volume": _tag(soap(host, "RenderingControl", "GetVolume"), "CurrentVolume")
        or "20",
    }


def play_clip(host: str, url: str, volume: int | None, seconds: float) -> None:
    """Play the clip at that URL, then put back what was playing."""
    before = snapshot(host)
    if volume is not None:
        set_volume(host, volume)
    meta = (
        '<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/"'
        ' xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/"'
        ' xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
        '<item id="announcement" parentID="-1" restricted="true">'
        "<dc:title>Announcement</dc:title>"
        "<upnp:class>object.item.audioItem.musicTrack</upnp:class></item></DIDL-Lite>"
    )
    try:
        soap(
            host,
            "AVTransport",
            "SetAVTransportURI",
            {"CurrentURI": url, "CurrentURIMetaData": meta},
        )
        play(host)
        time.sleep(1.0)
        end = time.monotonic() + seconds + 8
        while time.monotonic() < end:
            state = _tag(
                soap(host, "AVTransport", "GetTransportInfo"), "CurrentTransportState"
            )
            if state in ("STOPPED", "PAUSED_PLAYBACK"):
                break
            time.sleep(0.5)
    finally:
        restore(host, before)


def restore(host: str, before: dict[str, Any]) -> None:
    set_volume(host, int(before["volume"]) if str(before["volume"]).isdigit() else 20)
    if not before["uri"]:
        return
    soap(
        host,
        "AVTransport",
        "SetAVTransportURI",
        {"CurrentURI": before["uri"], "CurrentURIMetaData": before["meta"]},
    )
    if before["uri"].startswith("x-rincon-queue:"):
        with contextlib.suppress(SonosError):  # some tracks cannot seek
            soap(
                host,
                "AVTransport",
                "Seek",
                {"Unit": "TRACK_NR", "Target": before["track"]},
            )
            soap(
                host,
                "AVTransport",
                "Seek",
                {"Unit": "REL_TIME", "Target": before["time"]},
            )
    if before["playing"]:
        play(host)


def discover(seconds: float = 2.0) -> list[str]:
    """The addresses that answered an SSDP search for Sonos speakers."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    sock.settimeout(0.3)
    found: list[str] = []
    try:
        sock.sendto(SEARCH.encode(), SSDP)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                data, (ip, _port) = sock.recvfrom(4096)
            except TimeoutError:
                continue
            if b"Sonos" in data and ip not in found:
                found.append(ip)
    except OSError as error:
        raise SonosError(f"could not search the network: {error}") from None
    finally:
        sock.close()
    return found
