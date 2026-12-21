"""Database models. Every id is a 36-character UUID string."""

import uuid
from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import false as sa_false
from sqlalchemy import true as sa_true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db_config import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class Role(str, Enum):
    """Roles in a home, lowest to highest."""

    MEMBER = "member"  # uses devices
    OPERATOR = "operator"  # also adds, edits and removes devices
    ADMIN = "admin"  # everything; the old "owner" role became admin


class Home(Base):
    __tablename__ = "homes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100))
    type: Mapped[str] = mapped_column(String(20), default="residential")
    address: Mapped[str | None] = mapped_column(Text)
    # Owner setting: every member must use two-factor login to use this home.
    # Devices page: False (default) shows a group as one tile in its room and
    # hides its devices there; True also lists them and shows groups apart.
    show_grouped_devices: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    # Set by admins, for everyone in the home (and every screen): thermostats
    # and water heaters only on their own page (#/devices/thermostats), and
    # remote doors only on theirs (#/devices/doors), not on the Devices page.
    thermostats_apart: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    doors_apart: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    require_two_factor: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    # Settings > Safety Settings: the lowest role that may change a
    # thermostat's installer settings (system type, wires, thresholds...).
    thermostat_installer_role: Mapped[str] = mapped_column(
        String(10), default="admin", server_default="admin"
    )
    # Shown at the top right: a built-in icon's name (app/home_icons.py), or
    # a small picture of one's own (a data: URL, PNG/JPEG/WebP) that wins.
    icon: Mapped[str | None] = mapped_column(String(20))
    icon_image: Mapped[str | None] = mapped_column(Text)
    # A home whose devices are at another site, run by that site's own
    # server (app/federation.py): its home there, the SHA-256 of the token it
    # connects with (None: not linked, the devices are here), its name, and
    # a pairing code waiting to be used (SHA-256, and until when).
    site_home_id: Mapped[str | None] = mapped_column(String(36))
    site_token_hash: Mapped[str | None] = mapped_column(String(64))
    site_name: Mapped[str | None] = mapped_column(String(100))
    site_pairing_hash: Mapped[str | None] = mapped_column(String(64))
    site_pairing_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    memberships: Mapped[list["HomeMembership"]] = relationship(
        back_populates="home", cascade="all, delete-orphan"
    )
    devices: Mapped[list["Device"]] = relationship(
        back_populates="home", cascade="all, delete-orphan"
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    hashed_password: Mapped[str] = mapped_column(String(512))  # Argon2id
    name: Mapped[str | None] = mapped_column(String(100))
    # The home last viewed: opened first next time (none: the top home).
    last_home_id: Mapped[str | None] = mapped_column(String(36))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Failed logins in a row, and a lockout's end (app/login_failures.py).
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_superuser: Mapped[bool] = mapped_column(Boolean, default=False)
    totp_secret: Mapped[str | None] = mapped_column(String(128))  # base32
    is_totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Last accepted TOTP time step; codes from this step or earlier are refused.
    totp_last_step: Mapped[int | None] = mapped_column(Integer)
    # New secret during an authenticator reset, until a code from it is confirmed.
    pending_totp_secret: Mapped[str | None] = mapped_column(String(128))
    # Color scheme for the web app: "system", "light", "dark", "red" (black
    # and red) or "violet" (purple and black).
    theme: Mapped[str] = mapped_column(
        String(10), default="system", server_default="system"
    )
    # theme "custom": "#rrggbb dark" or "#rrggbb light".
    theme_custom: Mapped[str | None] = mapped_column(String(16))
    # A picture behind the dashboard (loaded only when asked for: deferred).
    background_image: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    background_type: Mapped[str | None] = mapped_column(String(20))
    motd_dismissed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Settings sections this person folded shut: JSON list of "page/section".
    settings_collapsed: Mapped[str | None] = mapped_column(Text)
    background_on: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    # JSON list of Argon2id hashes; a used code is replaced by null.
    recovery_codes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    memberships: Mapped[list["HomeMembership"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    sessions: Mapped[list["Session"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class HomeMembership(Base):
    __tablename__ = "home_memberships"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(20))  # a Role value
    # Where this home sits in the person's list of homes (lowest first): the
    # top one opens first on a first login.
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    user: Mapped[User] = relationship(back_populates="memberships")
    home: Mapped[Home] = relationship(back_populates="memberships")


class Session(Base):
    """Server-side login session. Logout deletes the row (SEC-03)."""

    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # SHA-256 of the session token; the token itself is never stored.
    hash_token: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_activity: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    ip_address: Mapped[str | None] = mapped_column(String(45))
    # "Keep me logged in": lasts KEEP_LOGGED_IN_SECONDS with no idle timeout.
    keep: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )

    user: Mapped[User] = relationship(back_populates="sessions")


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    event_type: Mapped[str] = mapped_column(String(50), index=True)
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    home_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="SET NULL")
    )
    ip_address: Mapped[str | None] = mapped_column(String(45))
    details: Mapped[str | None] = mapped_column(Text)  # JSON, secrets redacted
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    integration: Mapped[str] = mapped_column(String(50))
    # The integration's own id for the device (Rheem: serial number).
    external_id: Mapped[str | None] = mapped_column(String(100))
    type: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    room: Mapped[str | None] = mapped_column(String(50))
    capabilities: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    state: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    # This device's own safety limits (thermostats, water heaters): they can
    # only narrow the home's limits for the type. None = use the type's.
    min_temperature: Mapped[float | None] = mapped_column(Float)
    max_temperature: Mapped[float | None] = mapped_column(Float)
    # active_history: the old value is loaded when it changes, so verbose
    # logging can tell a real online/offline change (app/verbose.py).
    online: Mapped[bool] = mapped_column(Boolean, default=False, active_history=True)
    last_updated: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )

    home: Mapped[Home] = relationship(back_populates="devices")


class DeviceSafetyLimits(Base):
    """Per-home temperature limits for one device type. Thermostat and
    water-heater control stays off until an enabled row exists (SEC-42).
    Temperatures are in `unit` ("F" or "C")."""

    __tablename__ = "device_safety_limits"
    __table_args__ = (
        UniqueConstraint("home_id", "device_type", name="uq_safety_limits_home_type"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    device_type: Mapped[str] = mapped_column(String(20))
    unit: Mapped[str] = mapped_column(String(1), default="F", server_default="F")
    min_temperature: Mapped[float | None] = mapped_column(Float)
    max_temperature: Mapped[float | None] = mapped_column(Float)
    # Target given to a new device of this type; within min and max.
    default_target: Mapped[float | None] = mapped_column(Float)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class Enrollment(Base):
    """One-time code an owner creates to add a household member. Only the
    SHA-256 of the code is stored; it expires and works once."""

    __tablename__ = "enrollments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    email: Mapped[str] = mapped_column(String(255))
    name: Mapped[str | None] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(20))
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # The code encrypted, to show the admin while it is active (dropped once
    # used; see app/member_codes.py).
    code_secret: Mapped[str | None] = mapped_column(Text)
    # TOTP secret offered by /enroll/start, confirmed by /enroll/finish.
    pending_totp_secret: Mapped[str | None] = mapped_column(String(128))
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HomeIntegration(Base):
    """Whether one integration (device brand) is turned on for a home. A
    missing row means the integration's default (see app/features.py)."""

    __tablename__ = "home_integrations"
    __table_args__ = (
        UniqueConstraint("home_id", "integration", name="uq_home_integration"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    integration: Mapped[str] = mapped_column(String(50))
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class IntegrationCredential(Base):
    """A home's login for one integration, encrypted with SECRETS_KEY
    (app/vault.py). `label` is the non-secret part shown in the app (email)."""

    __tablename__ = "integration_credentials"
    __table_args__ = (
        UniqueConstraint(
            "home_id", "integration", name="uq_credential_home_integration"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    integration: Mapped[str] = mapped_column(String(50))
    label: Mapped[str] = mapped_column(String(255))
    secret: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class SystemSettings(Base):
    """Login rules for every account (one row, id 1). Accounts are not tied to
    one home, so these apply across the whole installation."""

    __tablename__ = "system_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    require_email: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_true()
    )
    allow_recovery: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    password_min_length: Mapped[int] = mapped_column(
        Integer, default=12, server_default="12"
    )
    password_upper: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    password_lower: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    password_digit: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    password_special: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    # HTTPS (scripts/serve.py reads these when the server starts). The key is
    # encrypted with the vault (SECRETS_KEY); the certificate is public.
    https_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    tls_certificate: Mapped[str | None] = mapped_column(Text)
    tls_private_key: Mapped[str | None] = mapped_column(Text)
    # Email server for sending recovery codes (optional). The password is
    # encrypted with the vault.
    smtp_host: Mapped[str | None] = mapped_column(String(255))
    smtp_port: Mapped[int] = mapped_column(Integer, default=587, server_default="587")
    smtp_security: Mapped[str] = mapped_column(
        String(10), default="starttls", server_default="starttls"
    )
    smtp_username: Mapped[str | None] = mapped_column(String(255))
    smtp_password: Mapped[str | None] = mapped_column(Text)
    smtp_from: Mapped[str | None] = mapped_column(String(255))
    # How long the login page's choices last (Settings > Admin > Login times).
    # Each: days; 0 = never expires; None = turned off (its checkbox hidden).
    # "Keep me logged in": how long a kept session lasts.
    keep_logged_in_days: Mapped[int | None] = mapped_column(
        Integer, default=30, server_default="30", nullable=True
    )
    # "Remember me": how long the login name stays filled in.
    remember_me_days: Mapped[int | None] = mapped_column(
        Integer, default=365, server_default="365", nullable=True
    )
    # "Remember this device": how long an approved device skips the code.
    remember_device_days: Mapped[int | None] = mapped_column(
        Integer, default=0, server_default="0", nullable=True
    )
    # After repeated failed logins in a row (app/login_failures.py); each a
    # number, None (blank) = that rule is off. Lockout: blocked for
    # login_lockout_minutes (0 = until the password is reset). Lockdown:
    # account turned off until an admin turns it on again.
    login_lockout_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    login_lockout_minutes: Mapped[int | None] = mapped_column(
        Integer, default=15, server_default="15", nullable=True
    )
    login_lockdown_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Message of the day: shown after login until each person dismisses it
    # for good; a new text (new version) shows again to everyone.
    motd_text: Mapped[str | None] = mapped_column(Text)
    motd_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # The HTTPS certificate taken from this server's web server (Apache,
    # nginx, Caddy or certbot) by `smarthome cert-import`, when on.
    cert_auto_import: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    cert_import_source: Mapped[str | None] = mapped_column(String(300))
    cert_imported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # People may change their own name and email (My Account).
    users_edit_own_info: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    # Settings > Activity Log: also record integration detail (app/verbose.py).
    verbose_logging: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class PasswordReset(Base):
    """A one-time code an owner gives a member who forgot their password.
    Only the SHA-256 of the code is stored; it expires and works once."""

    __tablename__ = "password_resets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # An admin's code encrypted, to show while it is active (dropped once used).
    code_secret: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeviceGroup(Base):
    """Devices controlled together (for example the ceiling lights). Made in
    this app or imported from a Cync room or group; after import it is this
    app's to edit (changes are not sent back to Cync). A deleted imported
    group is kept as `deleted` so the next sync does not bring it back."""

    __tablename__ = "device_groups"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(20), default="app")  # app | cync
    external_id: Mapped[str | None] = mapped_column(String(100))
    room: Mapped[str | None] = mapped_column(String(50))
    device_ids: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    deleted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Room(Base):
    """A room of a home, so rooms can exist before any device is in them.
    Devices and groups name their room (Device.room, DeviceGroup.room)."""

    __tablename__ = "rooms"
    __table_args__ = (UniqueConstraint("home_id", "name", name="uq_rooms_home_name"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(50))


class TrustedDevice(Base):
    """A browser a user approved at login ("Remember this device"): logging
    in there needs the password but not the two-factor code. The browser
    holds a random token in an HttpOnly cookie; only its SHA-256 is stored.
    It lasts SystemSettings.remember_device_days from created_at (0 =
    forever) and ends when the user or an admin removes it, the password
    changes, the authenticator is reset or the account is turned off."""

    __tablename__ = "trusted_devices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))  # "Chrome on Windows"
    ip_address: Mapped[str | None] = mapped_column(String(45))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RoomLayout(Base):
    """One user's order of the rooms on a home's Devices page (a JSON list
    of room names; THERMOSTATS_ROOM stands for the thermostats' own room),
    per screen type ("phone" or "wide"), and the rooms they folded shut.
    Rooms not in the list follow in name order."""

    __tablename__ = "room_layouts"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "home_id", "screen", name="uq_room_layout_user_home_screen"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    room_order: Mapped[str] = mapped_column(Text, default="[]")
    screen: Mapped[str] = mapped_column(
        String(10), default="wide", server_default="wide"
    )
    collapsed: Mapped[str | None] = mapped_column(Text)  # JSON list of room names
    filters: Mapped[str | None] = mapped_column(Text)  # JSON {"text", "type", "on"}
    # Rooms side by side: JSON {"columns": 1-4, "sizes": {room: columns wide}}.
    grid: Mapped[str | None] = mapped_column(Text)
    # (Thermostats and doors only on their own pages: the home's, Home.)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


GUEST_ROLE = "guest"  # below member; not in Role, so require_role refuses it


class GuestAccess(Base):
    """What one guest may do in one home (Settings > Admin > Users, the
    guest's Access window). Guests reach devices only through the guest
    routes (app/guest_access.py); every other home route refuses them."""

    __tablename__ = "guest_access"
    __table_args__ = (
        UniqueConstraint("home_id", "user_id", name="uq_guest_access_home_user"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    light_power: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    light_settings: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    cameras: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    water_heater: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    # Devices they may not use: shown greyed out (True) or hidden (False).
    show_blocked: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    # Their thermostats' Settings window (Early On, screen unit, daylight
    # saving), and the installer settings there (system, wires, thresholds...).
    thermostat_settings: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    thermostat_installer: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    thermostat_ids: Mapped[str] = mapped_column(Text, default="[]")  # JSON list
    # With cameras: only these Frigate Cameras (JSON list; empty: every one).
    camera_names: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # Run the home's scenes (Schedules and Scenes), whatever their devices.
    scenes: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Scene(Base):
    """A set of device and group commands run together, on demand or by a
    schedule. steps: JSON [{"kind": "device"|"group", "id", "command",
    "payload"}] (see app/automation.py)."""

    __tablename__ = "scenes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    steps: Mapped[str] = mapped_column(Text, default="[]")
    # JSON [{"kind", "state", ...}]: each must hold for it to run
    # (app/conditions.py)
    conditions: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # Its Reset (app/scene_reset.py): what the devices were like before it
    # ran, JSON {device id: {"aspects", "state"}}; None when nothing to undo.
    before: Mapped[str | None] = mapped_column(Text, nullable=True)
    ran_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Schedule(Base):
    """Run by this server (not the device's own schedule): at a time of
    day, or at sunrise or sunset (with an offset), on chosen weekdays; runs
    a scene and/or its own steps. trigger: JSON {"kind": "time", "at":
    "HH:MM"} or {"kind": "sunrise"|"sunset", "offset": minutes}; days: JSON
    weekdays, Monday 0."""

    __tablename__ = "schedules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa_true()
    )
    trigger: Mapped[str] = mapped_column(Text)
    days: Mapped[str] = mapped_column(Text, default="[0, 1, 2, 3, 4, 5, 6]")
    scene_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("scenes.id", ondelete="SET NULL")
    )
    steps: Mapped[str] = mapped_column(Text, default="[]")
    conditions: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    next_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_result: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ScheduleSettings(Base):
    """A home's settings for its schedules (Admin > Schedules and Scenes):
    its time zone and location (for sunrise and sunset), who may make and
    change scenes and schedules, and a switch pausing every schedule."""

    __tablename__ = "schedule_settings"

    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), primary_key=True
    )
    time_zone: Mapped[str] = mapped_column(String(64), default="UTC")
    latitude: Mapped[float | None] = mapped_column(Float)
    longitude: Mapped[float | None] = mapped_column(Float)
    editors: Mapped[str] = mapped_column(
        String(10), default="admin"
    )  # or operator, member
    # Where latitude and longitude came from: "address" (the home's address,
    # looked up; follows it when it changes) or "manual" (typed in).
    location_source: Mapped[str] = mapped_column(
        String(10), default="manual", server_default="manual"
    )
    paused: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    # When a doorbell rings (Google Nest), run this scene (an announcement).
    doorbell_scene_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("scenes.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class InputSettings(Base):
    """A home's input settings: the MQTT broker (Integrations > MQTT Inputs;
    its password in the credentials vault, "mqtt_inputs") and the GPIO chip
    (Wired Inputs). Each kind is turned on as its own integration. See
    app/inputs.py."""

    __tablename__ = "input_settings"

    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), primary_key=True
    )
    mqtt_host: Mapped[str | None] = mapped_column(String(255))
    mqtt_port: Mapped[int] = mapped_column(Integer, default=1883)
    mqtt_username: Mapped[str | None] = mapped_column(String(255))
    mqtt_tls: Mapped[bool] = mapped_column(Boolean, default=False)
    wired_chip: Mapped[str] = mapped_column(String(64), default="/dev/gpiochip0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class InputTrigger(Base):
    """One input (an alarm relay's output, say): where it comes from
    (source "webhook", "mqtt" or "wired"), what it runs when it triggers and
    clears, whether it alerts, and its sensor card (device_id)."""

    __tablename__ = "input_triggers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(10))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # webhook: the SHA-256 of its secret URL part (shown once)
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    # mqtt: the topic and the payloads meaning triggered and clear
    topic: Mapped[str | None] = mapped_column(String(255))
    on_payload: Mapped[str] = mapped_column(String(64), default="ON")
    off_payload: Mapped[str] = mapped_column(String(64), default="OFF")
    # wired: the GPIO line; active_low: triggered when pulled to ground
    line: Mapped[int | None] = mapped_column(Integer)
    active_low: Mapped[bool] = mapped_column(Boolean, default=True)
    on_scene_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("scenes.id", ondelete="SET NULL")
    )
    off_scene_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("scenes.id", ondelete="SET NULL")
    )
    alert: Mapped[bool] = mapped_column(Boolean, default=True)
    device_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("devices.id", ondelete="SET NULL")
    )
    triggered: Mapped[bool] = mapped_column(Boolean, default=False)
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class PresenceSettings(Base):
    """A home's presence settings (Admin > Schedules and Scenes > Presence,
    app/presence.py): Away Mode on when everyone has left (auto_away) and
    off when someone comes home; how long a phone may be unseen on the
    Wi-Fi before its person counts as gone; how near the home a check-in
    counts as home; the scenes run when the first person arrives and when
    the last one leaves. someone_home: the last count (None: not counted
    yet); set_away: presence turned Away Mode on (an arrival turns it off;
    Away Mode turned on by hand stays)."""

    __tablename__ = "presence_settings"

    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), primary_key=True
    )
    auto_away: Mapped[bool] = mapped_column(Boolean, default=False)
    away_minutes: Mapped[int] = mapped_column(Integer, default=10)
    radius_m: Mapped[int] = mapped_column(Integer, default=150)
    arrive_scene_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("scenes.id", ondelete="SET NULL")
    )
    leave_scene_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("scenes.id", ondelete="SET NULL")
    )
    someone_home: Mapped[bool | None] = mapped_column(Boolean)
    set_away: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class Person(Base):
    """Someone whose coming and going the home follows (app/presence.py):
    their phone on the home Wi-Fi (its address), the app's check-in (the
    member it belongs to, user_id), and a manual switch (mode "auto", or
    "home" or "away" until switched back). home: what was worked out last."""

    __tablename__ = "people"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    phone_ip: Mapped[str | None] = mapped_column(String(45))
    phone_mac: Mapped[str | None] = mapped_column(String(17))
    mode: Mapped[str] = mapped_column(String(5), default="auto")
    # The app checks in from their phone (their own choice).
    app_checkin: Mapped[bool] = mapped_column(Boolean, default=False)
    wifi_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checkin_home: Mapped[bool | None] = mapped_column(Boolean)
    checkin_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    home: Mapped[bool] = mapped_column(Boolean, default=False)
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class AlertSettings(Base):
    """A home's camera alerts: the Frigate labels that alert (comma-separated,
    "" = none; Integrations > Frigate). What each device watches for is set
    per device (DeviceAlert, Settings > Devices)."""

    __tablename__ = "alert_settings"

    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), primary_key=True
    )
    frigate_labels: Mapped[str] = mapped_column(String(200), default="person")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class DeviceAlert(Base):
    """What one device alerts about (the bell in Settings > Devices): on or
    off, and its own settings (JSON; see app/device_alerts.py)."""

    __tablename__ = "device_alerts"

    device_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    settings: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class FilterReminder(Base):
    """A thermostat's air-filter reminder (its installer settings): every so
    many run hours or days since the filter was last changed. When due, the
    bell shows it until someone presses Changed Filter (app/filter_reminders.py)."""

    __tablename__ = "filter_reminders"

    device_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    mode: Mapped[str] = mapped_column(String(10), default="off")  # off, hours, days
    every: Mapped[int] = mapped_column(Integer, default=90)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    # The thermostat's own filter run-time counter when it was changed.
    runtime_at_change: Mapped[float | None] = mapped_column(Float, nullable=True)
    notified: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class AlertPrefs(Base):
    """What one person wants from a home's alerts (My Account > Alerts):
    kinds is a JSON list (see app/alerts.py KINDS); nothing until chosen."""

    __tablename__ = "alert_prefs"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), primary_key=True
    )
    email: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    push: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    kinds: Mapped[str] = mapped_column(Text, default="[]")


class PushSubscription(Base):
    """A browser (phone or computer) that takes this person's notifications."""

    __tablename__ = "push_subscriptions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    endpoint: Mapped[str] = mapped_column(String(1000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    label: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class AlertItem(Base):
    """An alert that went out, for the bell at the top of the page (the
    newest KEEP_ALERTS per home are kept; app/alerts.py)."""

    __tablename__ = "alert_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class AlertSeen(Base):
    """When a person last opened the bell for a home: newer alerts count."""

    __tablename__ = "alert_seen"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), primary_key=True
    )
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AlertDismissed(Base):
    """An alert a person dismissed from their bell (an X on a computer, a
    swipe on a phone): gone from their list, not from anyone else's."""

    __tablename__ = "alert_dismissed"

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("alert_items.id", ondelete="CASCADE"), primary_key=True
    )


class ServerKey(Base):
    """This server's own keys (the push notification key), encrypted."""

    __tablename__ = "server_keys"

    name: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class ThermostatReading(Base):
    """A thermostat's reading, kept for its History window: every few
    minutes, and whenever it starts or stops heating or cooling. Readings
    older than thermostat_history.KEEP_DAYS are deleted."""

    __tablename__ = "thermostat_readings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("devices.id", ondelete="CASCADE"), index=True
    )
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    temperature: Mapped[float | None] = mapped_column(Float)  # F
    heat_setpoint: Mapped[float | None] = mapped_column(Float)
    cool_setpoint: Mapped[float | None] = mapped_column(Float)
    humidity: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str | None] = mapped_column(
        String(10)
    )  # heating, cooling, idle, off
    mode: Mapped[str | None] = mapped_column(String(12))


class AiKey(Base):
    """An API key for AI agents (app/ai_access.py): shown once, kept as a
    SHA-256 hash. Its permissions: read only or control too, which devices
    (devices: JSON list of ids, None for all), where from (networks: JSON
    list of "home", "any" or addresses), and, with public_key (Ed25519,
    base64), every request must be signed with its private key."""

    __tablename__ = "ai_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(60))
    prefix: Mapped[str] = mapped_column(String(12), unique=True, index=True)
    secret_hash: Mapped[str] = mapped_column(String(64))
    can_control: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=sa_false()
    )
    devices: Mapped[str | None] = mapped_column(Text)
    networks: Mapped[str] = mapped_column(Text, default='["home"]')
    public_key: Mapped[str | None] = mapped_column(String(64))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_ip: Mapped[str | None] = mapped_column(String(45))


class AiSettings(Base):
    """A home's rules for AI agents: for each kind of action (rules: JSON,
    "allow", "approve" or "never") and, where set, each device command
    (command_rules: JSON, "light.set_brightness": "approve"), which Frigate
    cameras they may see (cameras: JSON list, None for all), how long a
    request waits for someone to approve it, how many requests a key may
    make a minute, and which ways in are open (MCP, REST)."""

    __tablename__ = "ai_settings"

    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), primary_key=True
    )
    rules: Mapped[str] = mapped_column(Text, default="{}")
    command_rules: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    cameras: Mapped[str | None] = mapped_column(Text)
    approval_minutes: Mapped[int] = mapped_column(
        Integer, default=2, server_default="2"
    )
    rate_per_minute: Mapped[int] = mapped_column(
        Integer, default=60, server_default="60"
    )
    mcp: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    rest: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())


class AiApproval(Base):
    """An AI agent's request that waits for a person to approve it: a device
    command, a scene, Away Mode, a guest invite. status: pending, approved
    (being carried out), done, failed, denied or expired; result: what
    running it gave, or why it failed (JSON; never an invite's code)."""

    __tablename__ = "ai_approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    home_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("homes.id", ondelete="CASCADE"), index=True
    )
    key_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ai_keys.id", ondelete="SET NULL")
    )
    key_name: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(10))  # device, group, scene, away, invite
    target_id: Mapped[str | None] = mapped_column(String(36))
    command: Mapped[str] = mapped_column(String(50))
    payload: Mapped[str] = mapped_column(Text, default="{}")
    summary: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10), default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    result: Mapped[str | None] = mapped_column(Text)
