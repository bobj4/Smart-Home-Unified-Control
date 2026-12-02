"""Announcements on speakers: a chime, then the words spoken by Piper.

- The chime is made here (two soft notes), no file needed.
- The words: Piper, through the Wyoming protocol (TCP, JSON lines and raw
  audio), as the rhasspy/wyoming-piper container serves it
  (deploy/docker-compose.piper.yml, `smarthome piper-setup`). Without it,
  only the chime plays.
- The clip (one WAV) is served to the speaker over plain HTTP on
  ANNOUNCE_PORT (8010), at a random address, for CLIP_SECONDS: speakers do
  not accept this server's own HTTPS certificate. The speaker must reach
  this server on that port (host networking). ANNOUNCE_BIND limits the
  address it listens on (all by default).
"""

import io
import json
import math
import os
import secrets
import socket
import struct
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

RATE = 22050
CLIP_SECONDS = 300
MAX_TEXT = 300
_clips: dict[str, tuple[bytes, float]] = {}
_lock = threading.Lock()
_server: ThreadingHTTPServer | None = None


class AnnounceError(Exception):
    """The words could not be made, or the clip cannot be served."""


def port() -> int:
    try:
        return int(os.environ.get("ANNOUNCE_PORT", "8010"))
    except ValueError:
        return 8010


# ------------------------------------------------------------ sound


def chime(rate: int = RATE) -> bytes:
    """Two soft notes (E5, then C5), 16-bit mono samples."""
    out = bytearray()
    for freq, seconds in ((659.25, 0.28), (523.25, 0.55)):
        count = int(rate * seconds)
        for i in range(count):
            t = i / rate
            fade = math.exp(-4.5 * t / seconds) * min(1.0, i / (rate * 0.01))
            value = (
                0.35
                * fade
                * (
                    math.sin(2 * math.pi * freq * t)
                    + 0.25 * math.sin(4 * math.pi * freq * t)
                )
            )
            out += struct.pack("<h", int(max(-1.0, min(1.0, value)) * 32767))
    return bytes(out)


def silence(seconds: float, rate: int = RATE) -> bytes:
    return b"\x00\x00" * int(rate * seconds)


def wav(samples: bytes, rate: int = RATE) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(samples)
    return buffer.getvalue()


def seconds_of(clip: bytes) -> float:
    with wave.open(io.BytesIO(clip)) as read:
        return read.getnframes() / read.getframerate()


# ------------------------------------------------------------ Piper (Wyoming)


def _read_event(stream: Any) -> tuple[dict[str, Any], bytes]:
    line = stream.readline()
    if not line:
        raise AnnounceError("Piper closed the connection")
    header = json.loads(line)
    data = dict(header.get("data") or {})
    if header.get("data_length"):
        data |= json.loads(stream.read(header["data_length"]))
    payload = (
        stream.read(header["payload_length"]) if header.get("payload_length") else b""
    )
    return {"type": header.get("type"), "data": data}, payload


def speak(
    host: str, piper_port: int, text: str, timeout: float = 20
) -> tuple[bytes, int]:
    """The words as 16-bit mono samples, and their rate."""
    event = {"type": "synthesize", "data": {"text": text}}
    try:
        with socket.create_connection((host, piper_port), timeout=timeout) as sock:
            sock.sendall((json.dumps(event) + "\n").encode())
            stream = sock.makefile("rb")
            rate, width, channels, audio = RATE, 2, 1, bytearray()
            while True:
                got, payload = _read_event(stream)
                if got["type"] == "audio-start":
                    rate = int(got["data"].get("rate", RATE))
                    width = int(got["data"].get("width", 2))
                    channels = int(got["data"].get("channels", 1))
                elif got["type"] == "audio-chunk":
                    audio += payload
                elif got["type"] in ("audio-stop", "error"):
                    if got["type"] == "error":
                        raise AnnounceError(
                            f"Piper: {got['data'].get('text', 'error')}"
                        )
                    break
    except (OSError, ValueError) as error:
        raise AnnounceError(f"Piper at {host}:{piper_port}: {error}") from None
    if width != 2:
        raise AnnounceError("Piper sent audio this server cannot use")
    if channels > 1:  # keep the first channel
        frames = struct.iter_unpack(f"<{channels}h", bytes(audio))
        audio = bytearray(b"".join(struct.pack("<h", f[0]) for f in frames))
    return bytes(audio), rate


_made: dict[tuple[Any, ...], tuple[bytes, float]] = {}
MADE_SECONDS = 60


def clip(text: str, with_chime: bool, piper: tuple[str, int] | None) -> bytes:
    """The announcement as one WAV: the chime, then the words. The same one
    asked again within a minute (a scene announcing on several speakers)
    is made once."""
    key = (text, with_chime, piper)
    now = time.time()
    with _lock:
        for old in [k for k, (_, at) in _made.items() if now - at > MADE_SECONDS]:
            _made.pop(old, None)
        if key in _made:
            return _made[key][0]
    body = _make(text, with_chime, piper)
    with _lock:
        _made[key] = (body, now)
    return body


def _make(text: str, with_chime: bool, piper: tuple[str, int] | None) -> bytes:
    words, rate = b"", RATE
    if text and piper:
        words, rate = speak(piper[0], piper[1], text)
    parts = []
    if with_chime or not words:
        parts += [chime(rate), silence(0.25, rate)]
    parts.append(words)
    return wav(b"".join(parts), rate)


# ------------------------------------------------------------ serving it


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (the standard library's name)
        token = self.path.removeprefix("/announce/").removesuffix(".wav")
        with _lock:
            found = _clips.get(token)
        if found is None or found[1] < time.time():
            self.send_error(404)
            return
        body = found[0]
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # quiet


def _ensure_server() -> None:
    global _server
    with _lock:
        if _server is not None:
            return
        try:
            bind = os.environ.get("ANNOUNCE_BIND", "")
            _server = ThreadingHTTPServer(
                (bind, port()), _Handler
            )  # speakers fetch clips
        except OSError as error:
            raise AnnounceError(
                f"cannot serve the clip on port {port()}: {error}"
            ) from None
        threading.Thread(target=_server.serve_forever, daemon=True).start()


def own_address(toward: str) -> str:
    """This server's address as the speaker sees it (no packet is sent)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect((toward, 9))
        return str(probe.getsockname()[0])
    finally:
        probe.close()


def serve(body: bytes, toward: str) -> str:
    """Hold the clip for a while; its URL for a speaker at `toward`."""
    _ensure_server()
    token = secrets.token_urlsafe(16)
    now = time.time()
    with _lock:
        for old in [k for k, (_, until) in _clips.items() if until < now]:
            _clips.pop(old, None)
        _clips[token] = (body, now + CLIP_SECONDS)
    return f"http://{own_address(toward)}:{port()}/announce/{token}.wav"
