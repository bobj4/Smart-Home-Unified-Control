"""Integrations (device brands) a home can turn on or off.

A turned-off integration accepts no commands and no new devices.
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.models import HomeIntegration


@dataclass(frozen=True)
class Integration:
    id: str
    name: str
    description: str
    default_enabled: bool
    available: bool  # its code exists in this version


INTEGRATIONS: tuple[Integration, ...] = (
    Integration(
        "simulated",
        "Demo Devices",
        "Simulated devices for trying the app without hardware.",
        True,
        True,
    ),
    Integration(
        "cync",
        "GE Cync",
        "Cync lights, plugs and the thermostat.",
        False,
        True,
    ),
    Integration(
        "hue",
        "Philips Hue",
        "Hue lights and smart plugs, through the Hue Bridge on your network.",
        False,
        True,
    ),
    Integration(
        "kasa",
        "TP-Link Kasa",
        "Kasa plugs, power strips, switches, dimmers and bulbs on your network.",
        False,
        True,
    ),
    Integration(
        "samsung_tv", "Samsung TV", "Samsung smart TVs on your network.", False, True
    ),
    Integration(
        "lg_tv",
        "LG TV",
        "LG webOS smart TVs (2014 and newer) on your network.",
        False,
        True,
    ),
    Integration(
        "roku_tv",
        "Roku TV",
        "Roku TVs and players on your network (TCL, Hisense, Sharp and more).",
        False,
        True,
    ),
    Integration(
        "rheem_econet",
        "Rheem EcoNet",
        "Rheem water heaters through EcoNet.",
        False,
        True,
    ),
    Integration(
        "ratgdo",
        "ratgdo Garage Doors",
        "Garage door openers with a ratgdo (ESPHome firmware) on your network.",
        False,
        True,
    ),
    Integration(
        "frigate",
        "Frigate Cameras",
        "Camera feeds and events from your Frigate server.",
        False,
        True,
    ),
    Integration(
        "google_nest",
        "Google Nest",
        "Nest thermostats, and camera and doorbell alerts, through Google's Device"
        " Access (Google charges a one-time, non-refundable US$5 to register).",
        False,
        True,
    ),
    Integration(
        "url_inputs",
        "URL Inputs",
        "Alarm relays and other contacts from network modules (Shelly, ESPHome...)"
        " calling a secret address: sensors that run scenes and alert.",
        False,
        True,
    ),
    Integration(
        "mqtt_inputs",
        "MQTT Inputs",
        "Alarm relays and other contacts from your MQTT broker: sensors that run"
        " scenes and alert.",
        False,
        True,
    ),
    Integration(
        "wired_inputs",
        "Wired Inputs",
        "Alarm relays and other contacts wired to this server's GPIO: sensors that"
        " run scenes and alert.",
        False,
        True,
    ),
    Integration(
        "zigbee2mqtt",
        "Zigbee2MQTT",
        "Zigbee lights, plugs and sensors from your Zigbee2MQTT, through its MQTT"
        " broker.",
        False,
        True,
    ),
    Integration(
        "wiz",
        "WiZ",
        "WiZ lights and plugs on your network (Philips WiZ Connected).",
        False,
        True,
    ),
    Integration(
        "govee",
        "Govee",
        "Govee lights on your network (turn on LAN Control in the Govee Home app).",
        False,
        True,
    ),
    Integration(
        "sonos",
        "Sonos",
        "Sonos speakers on your network: play, pause, volume, and announcements"
        " (a chime, then words spoken by Piper) from scenes.",
        False,
        True,
    ),
    Integration(
        "shelly",
        "Shelly",
        "Shelly relays, plugs and power meters on your network: on/off, and power"
        " on the Energy window.",
        False,
        True,
    ),
    Integration(
        "ups",
        "UPS (NUT)",
        "The server's UPS through Network UPS Tools: alerts when the power goes"
        " out, comes back, or the battery runs low.",
        False,
        True,
    ),
    Integration(
        "ecowitt",
        "Ecowitt",
        "Ecowitt weather stations, gateways and their sensors (temperature,"
        " wind, rain, soil, leak, air quality) on the home network.",
        False,
        True,
    ),
    Integration(
        "ambient_weather",
        "Ambient Weather",
        "Ambient Weather stations (WS-2902 and others) on the home network,"
        " through their console's custom server upload.",
        False,
        True,
    ),
    Integration(
        "tempest",
        "WeatherFlow Tempest",
        "A Tempest weather station, through its hub's broadcasts on the home network.",
        False,
        True,
    ),
    Integration(
        "home_ai",
        "Home AI (agents)",
        "AI agents (Claude, ChatGPT and others) see and control the home through"
        " MCP or REST with an API key, within the rules in Settings > AI Agents.",
        False,
        True,
    ),
)
BY_ID = {i.id: i for i in INTEGRATIONS}


def _rows(db: Session, home_id: str) -> dict[str, HomeIntegration]:
    rows = db.scalars(select(HomeIntegration).where(HomeIntegration.home_id == home_id))
    return {r.integration: r for r in rows}


def _out(integration: Integration, row: HomeIntegration | None) -> dict[str, Any]:
    return {
        "id": integration.id,
        "name": integration.name,
        "description": integration.description,
        "enabled": row.enabled if row else integration.default_enabled,
        "available": integration.available,
    }


def list_integrations(db: Session, home_id: str) -> list[dict[str, Any]]:
    rows = _rows(db, home_id)
    return [_out(i, rows.get(i.id)) for i in INTEGRATIONS]


def integration_enabled(db: Session, home_id: str, integration_id: str) -> bool:
    integration = BY_ID.get(integration_id)
    if integration is None:
        return False
    row = _rows(db, home_id).get(integration_id)
    return row.enabled if row else integration.default_enabled


def set_integration(
    db: Session,
    home_id: str,
    integration_id: str,
    enabled: bool,
    user_id: str | None,
    ip_address: str | None,
) -> dict[str, Any]:
    """Turn one integration on or off for a home, and audit it."""
    integration = BY_ID[integration_id]
    row = _rows(db, home_id).get(integration_id)
    if row is None:
        row = HomeIntegration(home_id=home_id, integration=integration_id)
        db.add(row)
    row.enabled = enabled
    db.commit()
    record_event(
        db,
        "integration_toggled",
        user_id=user_id,
        home_id=home_id,
        ip_address=ip_address,
        details={"integration": integration_id, "enabled": enabled},
    )
    return _out(integration, row)
