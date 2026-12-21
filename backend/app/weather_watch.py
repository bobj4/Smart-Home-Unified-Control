"""Hearing weather stations (app/weather_home.py keeps what they say).

- Ecowitt and Ambient Weather: their "Customized" upload, plain HTTP on
  WEATHER_PORT (8012): consoles cannot use HTTPS. Any path is taken (the
  setup suggests PUSH_PATH); Ambient's consoles put "&" where "?" goes, which
  is fine too. Only from addresses on the home network (private ones), at
  most a request a second from each, up to MAX_BODY bytes; a connection
  that stops sending is closed after READ_SECONDS.
- WeatherFlow Tempest: its hub's UDP broadcasts on port TEMPEST_PORT
  (50222), shared with other programs listening there.

Each listens only while a home has that integration on (run_forever looks
every CHECK_SECONDS). The server uses host networking (deploy/docker-
compose.yml): the firewall must let these ports in (docs/WEATHER.md).
WEATHER_BIND limits the address listened on (all by default).
"""

import asyncio
import ipaddress
import json
import logging
import os
import socket
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

from sqlalchemy import select

from app import db_config, weather_home
from app.features import integration_enabled
from app.models import Home, utcnow
from app.weather_stations import (
    AMBIENT,
    ECOWITT,
    MAX_FIELDS,
    TEMPEST,
    parse_push,
    parse_tempest,
)

log = logging.getLogger(__name__)
PUSH_PATH = "/data/report/"
MAX_BODY = 16_384
READ_SECONDS = 10
MIN_SECONDS = 1.0  # between two uploads from one address
CHECK_SECONDS = 30
_lock = threading.Lock()
_pace_lock = threading.Lock()
_push: ThreadingHTTPServer | None = None
_udp: tuple[socket.socket, threading.Event] | None = None
_problems: dict[str, str] = {}
_since: datetime | None = None
_last: dict[str, float] = {}


def push_port() -> int:
    try:
        return int(os.environ.get("WEATHER_PORT", "8012"))
    except ValueError:
        return 8012


def tempest_port() -> int:
    try:
        return int(os.environ.get("TEMPEST_PORT", "50222"))
    except ValueError:
        return 50222


def _bind() -> str:
    return os.environ.get("WEATHER_BIND", "")


def at_home(address: str) -> bool:
    """An address on the home network (or this computer)."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_private or ip.is_loopback


def _too_soon(address: str) -> bool:
    now = time.monotonic()
    with _pace_lock:
        if now - _last.get(address, -MIN_SECONDS) < MIN_SECONDS:
            return True
        if len(_last) > 1000:
            _last.clear()
        _last[address] = now
        return False


# ------------------------------------------------------------ uploads


def query_of(path: str) -> str:
    if "?" in path:
        return path.split("?", 1)[1]
    if "&" in path:  # Ambient Weather: /data/report&PASSKEY=...
        return path.split("&", 1)[1]
    return ""


def fields_of(text: str) -> dict[str, str]:
    """name=value pairs (the last of each); raises ValueError past MAX_FIELDS."""
    found = parse_qs(text, max_num_fields=MAX_FIELDS)
    return {name: values[-1] for name, values in found.items() if values}


class _PushHandler(BaseHTTPRequestHandler):
    # A connection that stops sending is closed, not kept (each one is a
    # thread): a station sends its whole report at once.
    timeout = READ_SECONDS

    def do_GET(self) -> None:  # noqa: N802 (the standard library's name)
        self._take(query_of(self.path))

    def do_POST(self) -> None:  # noqa: N802
        if not at_home(str(self.client_address[0])):
            self._answer(403)  # before reading anything it sends
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._answer(413)
            return
        try:
            raw = self.rfile.read(length)
        except TimeoutError:
            self.close_connection = True  # it stopped sending: let it go
            return
        body = raw.decode("utf-8", errors="replace")
        query = query_of(self.path)
        self._take("&".join(part for part in (query, body) if part))

    def _take(self, text: str) -> None:
        address = str(self.client_address[0])
        if not at_home(address):
            self._answer(403)
            return
        if _too_soon(address):
            self._answer(429)
            return
        try:
            report = parse_push(fields_of(text))
        except ValueError:
            report = None
        if report is None:
            self._answer(400)
            return
        try:
            weather_home.receive(report, address)
        except Exception:  # one bad report must not stop the listener
            log.exception("weather: a report from %s failed", address)
        self._answer(200)

    def _answer(self, status: int) -> None:
        body = b"OK" if status == 200 else b""
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # quiet


def _start_push() -> None:
    global _push
    try:
        server = ThreadingHTTPServer((_bind(), push_port()), _PushHandler)
    except OSError as error:
        _problems["push"] = f"cannot listen on port {push_port()}: {error}"
        return
    _problems.pop("push", None)
    server.daemon_threads = True
    _push = server
    threading.Thread(target=server.serve_forever, daemon=True).start()


def _stop_push() -> None:
    global _push
    if _push is not None:
        _push.shutdown()
        _push.server_close()
        _push = None


# ------------------------------------------------------------ Tempest


def tempest_message(data: bytes, address: str) -> int:
    """One UDP message: shown if it is a Tempest's; returns cards changed."""
    if not at_home(address):
        return 0
    try:
        message = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return 0
    report = parse_tempest(message)
    return weather_home.receive(report, address) if report else 0


def _listen_udp(sock: socket.socket, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            data, sender = sock.recvfrom(4096)
        except TimeoutError:
            continue
        except OSError:
            return
        try:
            tempest_message(data, str(sender[0]))
        except Exception:
            log.exception("weather: a Tempest message failed")


def _start_udp() -> None:
    global _udp
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):  # others may listen there too
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.bind((_bind(), tempest_port()))
    except OSError as error:
        sock.close()
        _problems["udp"] = f"cannot listen on UDP port {tempest_port()}: {error}"
        return
    _problems.pop("udp", None)
    sock.settimeout(1.0)
    stop = threading.Event()
    _udp = (sock, stop)
    threading.Thread(target=_listen_udp, args=(sock, stop), daemon=True).start()


def _stop_udp() -> None:
    global _udp
    if _udp is not None:
        sock, stop = _udp
        stop.set()
        sock.close()
        _udp = None


# ------------------------------------------------------------ on and off


def ensure(push: bool, udp: bool) -> None:
    """Listen (or stop) as the homes' integrations want."""
    global _since
    with _lock:
        if push and _push is None:
            _start_push()
        elif not push:
            _stop_push()
            _problems.pop("push", None)
        if udp and _udp is None:
            _start_udp()
        elif not udp:
            _stop_udp()
            _problems.pop("udp", None)
        if (_push or _udp) and _since is None:
            _since = utcnow()
        elif not (_push or _udp):
            _since = None


def stop_all() -> None:
    ensure(False, False)


def started_at() -> datetime | None:
    return _since


def listening(integration: str) -> dict[str, Any]:
    which = "udp" if integration == TEMPEST else "push"
    on = (_udp if which == "udp" else _push) is not None
    return {"on": on, "problem": _problems.get(which)}


def wanted() -> tuple[bool, bool]:
    """(push, udp): whether any home has those integrations on."""
    push = udp = False
    with db_config.SessionLocal() as db:
        for home_id in db.scalars(select(Home.id)):
            push = push or any(
                integration_enabled(db, home_id, i) for i in (ECOWITT, AMBIENT)
            )
            udp = udp or integration_enabled(db, home_id, TEMPEST)
    return push, udp


async def run_forever() -> None:
    """Started with the app (main.py)."""
    while True:
        try:
            push, udp = await asyncio.to_thread(wanted)
            ensure(push, udp)
        except Exception:  # keep looking
            log.exception("weather: checking the listeners failed")
        await asyncio.sleep(CHECK_SECONDS)
