"""Who may use the Home AI integration, and what they may do (Settings > AI
Agents, admins; docs/AI-AGENTS.md).

An AI agent sends an API key: "Authorization: Bearer shk_<prefix>_<secret>"
(or "X-API-Key: ..."). Each request then passes, in order:

1. The key: its prefix finds it, its secret's SHA-256 must match (the
   secret itself is shown once and never kept), not expired. An address
   that sends MAX_FAILURES wrong keys in FAILURE_SECONDS is refused for a
   while. The home must have the Home AI integration on, and its devices
   here (not at another site).
2. Where from: the key's networks ("home": private addresses, "any", or
   listed addresses and ranges).
3. Signed requests, for a key with a public key: X-Signature-Timestamp
   (Unix seconds, within SIGNATURE_SECONDS), X-Signature-Nonce (used once)
   and X-Signature: the Ed25519 signature (base64) of
   "METHOD\\nPATH?QUERY\\nTIMESTAMP\\nNONCE\\nSHA256(BODY) in hex". The
   private key stays with the agent (the cryptography library checks it).
4. At most the home's rate_per_minute actions a minute per key (REST calls,
   MCP tool calls; MCP's own messages: PROTOCOL_FACTOR times as many). Over
   it: 429 with Retry-After, and for an MCP tool call a tool answer saying so.

What it may do: the key reads, or reads and controls; only its devices if
it lists them. Each kind of action (CATEGORIES) is allowed, waits for a
person to approve it, or is never allowed: the home's rules. A device
command can have a rule of its own (Permissions: lights on and off allowed,
their brightness asked first). Camera events and snapshots (Frigate; never
clips) are seen or not; a guest invite is always asked first, or never.
"""

import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.features import integration_enabled
from app.models import AiKey, AiSettings, utcnow

INTEGRATION = "home_ai"
TOKEN = re.compile(r"^shk_([a-z2-7]{10})_([A-Za-z0-9_-]{43})$")
SIGNATURE_SECONDS = 300
NONCE_KEEP = 2 * SIGNATURE_SECONDS
MAX_NONCES = 50_000
MAX_FAILURES = 20
FAILURE_SECONDS = 300
TOUCH_SECONDS = 60  # last used: written at most this often
MAX_NETWORKS = 20
# id: (label, device types, the rule a new home starts with)
CATEGORIES: dict[str, tuple[str, tuple[str, ...], str]] = {
    "lights": ("Lights and plugs", ("light", "plug"), "allow"),
    "climate": ("Thermostats", ("thermostat",), "allow"),
    "media": ("TVs and speakers", ("tv", "speaker"), "allow"),
    "water_heater": ("Water heaters", ("water_heater",), "approve"),
    "garage": ("Garage doors", ("garage_door",), "approve"),
    "scenes": ("Running scenes", (), "approve"),
    "away_mode": ("Away Mode", (), "approve"),
    "cameras": ("Camera events and snapshots", (), "never"),
    "guests": ("Inviting guests", (), "never"),
}
RULES = ("allow", "approve", "never")
# Kinds that cannot take every rule: seeing is allowed or not; an invite
# always waits for an admin.
CATEGORY_RULES = {"cameras": ("allow", "never"), "guests": ("approve", "never")}
HIDDEN_TYPES = ("camera",)  # camera devices: never shown (events: "cameras")

_lock = threading.Lock()
_nonces: dict[str, float] = {}
_failures: dict[str, deque[float]] = {}
_calls: dict[str, deque[float]] = {}


class AiError(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


@dataclass
class Caller:
    key: AiKey
    home_id: str
    settings: AiSettings
    address: str | None

    @property
    def rules(self) -> dict[str, str]:
        return rules_of(self.settings)

    def rule_for(self, device_type: str, command: str | None = None) -> str:
        """allow, approve or never: the command's own rule, else its kind's;
        "read only" for a key that only reads or a device type with no
        commands."""
        category = category_of(device_type)
        if not self.key.can_control or category is None:
            return "read only"
        if command is not None:
            own = command_rules_of(self.settings).get(f"{device_type}.{command}")
            if own is not None:
                return own
        return self.rules[category]


def category_of(device_type: str) -> str | None:
    for category, (_, types, _) in CATEGORIES.items():
        if device_type in types:
            return category
    return None


def reset() -> None:  # tests
    with _lock:
        _nonces.clear()
        _failures.clear()
        _calls.clear()


# ------------------------------------------------------------ keys


def new_token() -> tuple[str, str, str]:
    """(prefix, secret, the key as given to the agent)."""
    prefix = base64.b32encode(secrets.token_bytes(10)).decode().lower()[:10]
    secret = secrets.token_urlsafe(32)
    return prefix, secret, f"shk_{prefix}_{secret}"


def secret_hash(secret: str) -> str:
    # The secret is 256 random bits: a plain hash is enough (no guessing).
    return hashlib.sha256(secret.encode()).hexdigest()


def token_from(headers: Any) -> str | None:
    auth = str(headers.get("authorization") or "")
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    key = headers.get("x-api-key")
    return str(key).strip() if key else None


# ------------------------------------------------------------ networks


def parse_networks(items: list[str]) -> list[str]:
    """Checked and tidied: "home", "any", or addresses and ranges."""
    if not items:
        raise AiError(422, "say where the key may be used from")
    if len(items) > MAX_NETWORKS:
        raise AiError(422, f"at most {MAX_NETWORKS} addresses")
    out: list[str] = []
    for item in items:
        text = str(item).strip().lower()
        if text in ("home", "any"):
            value = text
        else:
            try:
                value = str(ipaddress.ip_network(text, strict=False))
            except ValueError:
                raise AiError(422, f"not an address or range: {item}") from None
        if value not in out:
            out.append(value)
    return out


def _ip(address: str | None) -> Any:
    try:
        ip = ipaddress.ip_address(address or "")
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def network_allows(networks: list[str], address: str | None) -> bool:
    ip = _ip(address)
    if ip is None:
        return "any" in networks
    for network in networks:
        if network == "any":
            return True
        if network == "home":
            if ip.is_private or ip.is_loopback:
                return True
            continue
        try:
            if ip in ipaddress.ip_network(network, strict=False):
                return True
        except (ValueError, TypeError):
            continue
    return False


# ------------------------------------------------------------ signatures


def new_keypair() -> tuple[str, str]:
    """(the private key as PEM, for the agent; the public key, base64)."""
    private = Ed25519PrivateKey.generate()
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    raw = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return pem, base64.b64encode(raw).decode()


def public_key_from(text: str) -> str:
    """An Ed25519 public key (PEM, or 32 bytes in base64) as base64."""
    text = text.strip()
    try:
        if text.startswith("-----BEGIN"):
            key = serialization.load_pem_public_key(text.encode())
            if not isinstance(key, Ed25519PublicKey):
                raise ValueError("not Ed25519")
            raw = key.public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
        else:
            raw = base64.b64decode(text, validate=True)
            Ed25519PublicKey.from_public_bytes(raw)
    except (ValueError, binascii.Error, TypeError):
        raise AiError(422, "not an Ed25519 public key (PEM or base64)") from None
    return base64.b64encode(raw).decode()


def signed_text(
    method: str, path: str, timestamp: str, nonce: str, body: bytes
) -> bytes:
    digest = hashlib.sha256(body).hexdigest()
    return f"{method.upper()}\n{path}\n{timestamp}\n{nonce}\n{digest}".encode()


def check_signature(
    public_key: str, headers: Any, method: str, path: str, body: bytes
) -> None:
    timestamp = str(headers.get("x-signature-timestamp") or "")
    nonce = str(headers.get("x-signature-nonce") or "")
    signature = str(headers.get("x-signature") or "")
    if not (timestamp and nonce and signature):
        raise AiError(401, "this key signs its requests: signature headers missing")
    if not timestamp.isdigit() or abs(time.time() - int(timestamp)) > SIGNATURE_SECONDS:
        raise AiError(401, "the signature's time is too far from now")
    if not 16 <= len(nonce) <= 64 or not nonce.isprintable():
        raise AiError(401, "the nonce must be 16 to 64 characters")
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key))
        key.verify(
            base64.b64decode(signature, validate=True),
            signed_text(method, path, timestamp, nonce, body),
        )
    except (InvalidSignature, ValueError, binascii.Error):
        raise AiError(401, "the signature does not match") from None
    now = time.time()
    with _lock:
        if len(_nonces) > MAX_NONCES:
            for old in [n for n, until in _nonces.items() if until < now]:
                _nonces.pop(old, None)
        if _nonces.get(nonce, 0) > now:
            raise AiError(401, "this nonce was used already")
        _nonces[nonce] = now + NONCE_KEEP


# ------------------------------------------------------------ limits


def _recent(store: dict[str, deque[float]], name: str, seconds: float) -> deque[float]:
    now = time.monotonic()
    found = store.setdefault(name, deque())
    while found and found[0] < now - seconds:
        found.popleft()
    return found


def blocked(address: str | None) -> bool:
    with _lock:
        return len(_recent(_failures, address or "?", FAILURE_SECONDS)) >= MAX_FAILURES


def failed(address: str | None) -> None:
    with _lock:
        _recent(_failures, address or "?", FAILURE_SECONDS).append(time.monotonic())
        if len(_failures) > 10_000:
            _failures.clear()


class RateLimited(AiError):
    """Over a key's limit: retry_after, the seconds until it may again."""

    def __init__(self, reason: str, retry_after: int) -> None:
        super().__init__(429, reason)
        self.retry_after = retry_after


# MCP's own messages (initialize, tools/list, ping...) are not actions: they
# have a limit of their own, this many times the home's, so that an agent's
# setup never uses up what it may do.
PROTOCOL_FACTOR = 10


def rate_wait(name: str, per_minute: int) -> int:
    """0 (and counted) if another call fits in the minute; else the seconds
    until one does."""
    with _lock:
        calls = _recent(_calls, name, 60)
        if len(calls) >= per_minute:
            return max(1, int(calls[0] + 60 - time.monotonic()) + 1)
        calls.append(time.monotonic())
        return 0


def rate_ok(key_id: str, per_minute: int) -> bool:
    return rate_wait(key_id, per_minute) == 0


# ------------------------------------------------------------ the home's rules


def settings_for(db: Session, home_id: str) -> AiSettings:
    row = db.get(AiSettings, home_id)
    if row is None:
        row = AiSettings(
            home_id=home_id,
            rules=json.dumps({c: v[2] for c, v in CATEGORIES.items()}),
            command_rules="{}",
            approval_minutes=2,
            rate_per_minute=60,
            mcp=True,
            rest=True,
        )
        db.add(row)
        db.flush()
    return row


def _loaded(text: str | None, empty: Any) -> Any:
    try:
        found = json.loads(text) if text else empty
    except ValueError:
        return empty
    return found if isinstance(found, type(empty)) else empty


def rules_of(row: AiSettings) -> dict[str, str]:
    saved = _loaded(row.rules, {})
    return {
        category: saved[category]
        if saved.get(category) in CATEGORY_RULES.get(category, RULES)
        else default
        for category, (_, _, default) in CATEGORIES.items()
    }


def command_rules_of(row: AiSettings) -> dict[str, str]:
    """ "type.command" -> its own rule (those not listed follow their kind)."""
    from app.ai_commands import COMMANDS

    saved = _loaded(row.command_rules, {})
    return {
        name: rule
        for name, rule in saved.items()
        if rule in RULES
        and name.partition(".")[2] in COMMANDS.get(name.partition(".")[0], {})
    }


def cameras_of(row: AiSettings) -> list[str] | None:
    """The Frigate cameras agents may see; None for all."""
    found = _loaded(row.cameras, [])
    return None if row.cameras is None else [str(c) for c in found]


def settings_out(row: AiSettings) -> dict[str, Any]:
    return {
        "rules": rules_of(row),
        "command_rules": command_rules_of(row),
        "cameras": cameras_of(row),
        "approval_minutes": row.approval_minutes,
        "rate_per_minute": row.rate_per_minute,
        "mcp": bool(row.mcp),
        "rest": bool(row.rest),
    }


def save_settings(db: Session, home_id: str, changes: dict[str, Any]) -> AiSettings:
    from app.ai_commands import COMMANDS

    row = settings_for(db, home_id)
    if "rules" in changes:
        rules = {**rules_of(row), **(changes["rules"] or {})}
        unknown = set(rules) - set(CATEGORIES)
        if unknown or any(
            v not in CATEGORY_RULES.get(k, RULES) for k, v in rules.items()
        ):
            raise AiError(422, "rules: allow, approve or never, for the listed kinds")
        row.rules = json.dumps(rules)
    if "command_rules" in changes:
        wanted = changes["command_rules"] or {}
        for name, rule in wanted.items():
            kind, _, command = name.partition(".")
            if command not in COMMANDS.get(kind, {}) or rule not in RULES:
                raise AiError(422, f"command_rules: no rule {rule} for {name}")
        row.command_rules = json.dumps(dict(sorted(wanted.items())))
    if "cameras" in changes:
        cameras = changes["cameras"]
        row.cameras = None if cameras is None else json.dumps(sorted(set(cameras)))
    for key in ("approval_minutes", "rate_per_minute", "mcp", "rest"):
        if key in changes:
            setattr(row, key, changes[key])
    db.commit()
    return row


# ------------------------------------------------------------ each request


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def authenticate(
    db: Session,
    headers: Any,
    address: str | None,
    method: str,
    path: str,
    body: bytes,
    way: str,
    action: bool = True,
) -> Caller:
    """The checks above; raises AiError (401, 403, 409, 429: RateLimited).
    action: a REST call or an MCP tool call (counted against the home's
    rate_per_minute); otherwise an MCP message of its own (PROTOCOL_FACTOR)."""
    from app import federation
    from app.audit import record_event

    if blocked(address):
        raise AiError(429, "too many wrong keys from this address: wait a few minutes")
    match = TOKEN.match(token_from(headers) or "")
    key = (
        db.scalars(select(AiKey).where(AiKey.prefix == match.group(1))).first()
        if match
        else None
    )
    given = secret_hash(match.group(2)) if match else ""
    if key is None or not hmac.compare_digest(key.secret_hash, given):
        failed(address)
        raise AiError(401, "not a valid key")

    def deny(status: int, reason: str) -> AiError:
        record_event(
            db,
            "ai_denied",
            home_id=key.home_id,
            ip_address=address,
            details={"agent": key.name, "reason": reason},
        )
        return AiError(status, reason)

    if key.expires_at is not None and _aware(key.expires_at) <= utcnow():
        raise deny(401, "this key has expired")
    if not integration_enabled(db, key.home_id, INTEGRATION):
        raise deny(403, "the Home AI integration is turned off")
    if key.home_id in federation.remote_homes(db):
        raise deny(
            409, "this home's devices are at another site: use a key from its server"
        )
    settings = settings_for(db, key.home_id)
    if not (settings.mcp if way == "mcp" else settings.rest):
        raise deny(403, f"{'MCP' if way == 'mcp' else 'REST'} access is turned off")
    if not network_allows(json.loads(key.networks or '["home"]'), address):
        raise deny(403, f"this key may not be used from {address or 'here'}")
    if key.public_key:
        try:
            check_signature(key.public_key, headers, method, path, body)
        except AiError as error:
            raise deny(error.status_code, error.reason) from None
    per_minute = settings.rate_per_minute * (1 if action else PROTOCOL_FACTOR)
    wait = rate_wait(key.id if action else f"{key.id}:protocol", per_minute)
    if wait:
        what = "actions" if action else "messages"
        raise RateLimited(
            f"rate limit: {per_minute} {what} a minute for this key (the home's"
            f" setting); nothing is wrong with the devices. Try again in {wait}"
            " seconds; to change several lights, use their group (one call).",
            wait,
        )
    now = utcnow()
    if (
        key.last_used_at is None
        or now - _aware(key.last_used_at) > timedelta(seconds=TOUCH_SECONDS)
        or key.last_used_ip != address
    ):
        key.last_used_at = now
        key.last_used_ip = address
    db.commit()
    return Caller(key, key.home_id, settings, address)
