"""Zigbee2MQTT: the broker (admins, kept encrypted), devices made to match
bridge/devices (lights, plugs, sensors), their state and availability from
their topics, commands to <name>/set, letting devices join, and Zigbee
sensors as "Only when" conditions."""

import json

import pytest
from cryptography.fernet import Fernet
from playwright.sync_api import expect

from app import conditions, features, zigbee2mqtt
from app.models import AuditEvent, Device
from tests import test_ui as _ui

BASE = "zigbee2mqtt"


def light(name, *features_):
    return {
        "friendly_name": name,
        "ieee_address": f"0x{name.lower()}",
        "type": "Router",
        "definition": {
            "exposes": [
                {
                    "type": "light",
                    "features": [
                        {"name": f, "property": f} for f in ("state", *features_)
                    ],
                }
            ]
        },
    }


DEVICES = [
    {"friendly_name": "Coordinator", "type": "Coordinator", "ieee_address": "0x0"},
    light("Kitchen", "brightness", "color_temp", "color_xy"),
    {
        "friendly_name": "Heater plug",
        "ieee_address": "0xplug",
        "definition": {
            "exposes": [
                {"type": "switch", "features": [{"name": "state", "property": "state"}]}
            ]
        },
    },
    {
        "friendly_name": "Back door",
        "ieee_address": "0xdoor",
        "definition": {"exposes": [{"property": "contact"}, {"property": "battery"}]},
    },
    {
        "friendly_name": "Hall climate",
        "ieee_address": "0xclimate",
        "definition": {
            "exposes": [{"property": "temperature"}, {"property": "humidity"}]
        },
    },
    {
        "friendly_name": "Remote",
        "ieee_address": "0xremote",
        "definition": {"exposes": [{"property": "action"}]},
    },
]


def send(home_id, topic, payload):
    body = payload if isinstance(payload, str) else json.dumps(payload)
    zigbee2mqtt.handle(home_id, BASE, f"{BASE}/{topic}", body.encode())


def devices(db, home_id):
    db.expire_all()
    return {
        d.name: d
        for d in db.query(Device).filter_by(home_id=home_id, integration="zigbee2mqtt")
    }


class FakeBridge:
    def __init__(self, connected=True):
        self.sent = []
        self.connected = connected
        self.config = None

    def publish(self, topic, payload):
        if not self.connected:
            raise zigbee2mqtt.Zigbee2MqttUnavailable(
                503, "not connected to the MQTT broker"
            )
        self.sent.append((topic, payload))

    def stop(self):
        pass


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())


@pytest.fixture
def bridge(owner):
    fake = FakeBridge()
    zigbee2mqtt._bridges[owner.home_id] = fake
    yield fake
    zigbee2mqtt._bridges.clear()


def test_devices_follow_bridge_devices_and_their_topics(db, owner):
    h = owner.home_id
    send(h, "bridge/devices", DEVICES)
    found = devices(db, h)
    assert {n: d.type for n, d in found.items()} == {
        "Kitchen": "light",
        "Heater plug": "plug",
        "Back door": "sensor",
        "Hall climate": "sensor",
    }
    caps = json.loads(found["Kitchen"].capabilities)
    assert (caps["dimming"], caps["white"], caps["color"]) == (True, True, True)
    send(
        h,
        "Kitchen",
        {
            "state": "ON",
            "brightness": 127,
            "color_temp": 370,
            "color_mode": "color_temp",
        },
    )
    send(h, "Back door", {"contact": False, "battery": 90})
    send(h, "Hall climate", {"temperature": 21.5, "humidity": 40, "linkquality": 80})
    send(h, "Heater plug/availability", {"state": "offline"})
    send(h, "Nobody", {"state": "ON"})  # not ours: nothing
    send(h, "Kitchen/set", {"state": "OFF"})  # our own command: not a report
    found = devices(db, h)
    assert json.loads(found["Kitchen"].state) == {
        "on": True,
        "brightness": 50,
        "color_temp": 2703,
        "color_mode": "temp",
    }
    door = json.loads(found["Back door"].state)
    assert (door["input"], door["label"]) == ("Triggered", "Open") and door["since"]
    assert json.loads(found["Hall climate"].state) == {
        "temperature": 21.5,
        "humidity": 40,
    }
    assert found["Heater plug"].online is False
    # Removed from Zigbee2MQTT: removed here.
    send(h, "bridge/devices", DEVICES[:2])
    assert set(devices(db, h)) == {"Kitchen"}


def test_commands_go_to_the_device_set_topic(client, db, owner, login, csrf, bridge):
    h = owner.home_id
    features.set_integration(db, h, "zigbee2mqtt", True, None, None)
    send(h, "bridge/devices", DEVICES)
    kitchen = devices(db, h)["Kitchen"]
    assert login(client, owner).status_code == 200

    def command(name, **payload):
        return client.post(
            f"/api/v1/homes/{h}/devices/{kitchen.id}/command",
            json={"command": name, "payload": payload},
            headers=csrf(client),
        )

    assert command("turn_on").status_code == 200
    assert command("set_brightness", brightness=50).status_code == 200
    assert command("set_color_temp", kelvin=2700).status_code == 200
    assert command("set_color", color="#ff8800").status_code == 200
    assert bridge.sent == [
        ("Kitchen/set", {"state": "ON"}),
        ("Kitchen/set", {"brightness": 127}),
        ("Kitchen/set", {"color_temp": 370}),
        ("Kitchen/set", {"color": {"hex": "#ff8800"}}),
    ]
    bridge.connected = False
    r = command("turn_off")
    assert r.status_code == 503 and "MQTT broker" in r.text


def test_broker_settings_and_joining(client, db, owner, login, csrf, bridge, key):
    h = owner.home_id
    url = f"/api/v1/homes/{h}/integrations/zigbee2mqtt"
    assert login(client, owner).status_code == 200
    body = {"host": "192.168.1.10", "username": "z2m", "password": "s3cret-pass"}
    r = client.put(url + "/broker", json=body, headers=csrf(client))
    assert r.status_code == 409  # the integration is off
    features.set_integration(db, h, "zigbee2mqtt", True, None, None)
    bad = {**body, "base": "zigbee/#"}
    r = client.put(url + "/broker", json=bad, headers=csrf(client))
    assert r.status_code == 422 and "base topic" in r.text
    r = client.put(url + "/broker", json=body, headers=csrf(client))
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["password_saved"] is True and "password" not in out
    assert out["base"] == "zigbee2mqtt" and out["port"] == 1883
    # Saved again without the password: it is kept.
    r = client.put(
        url + "/broker", json={**body, "password": None}, headers=csrf(client)
    )
    assert zigbee2mqtt.broker(db, h)["password"] == "s3cret-pass"
    assert zigbee2mqtt.wanted(db)[h][0] == "192.168.1.10"
    r = client.post(url + "/permit-join", headers=csrf(client))
    assert r.json() == {"seconds": 254}
    assert bridge.sent == [("bridge/request/permit_join", {"time": 254})]
    r = client.delete(url + "/broker", headers=csrf(client))
    assert r.json()["configured"] is False and zigbee2mqtt.wanted(db) == {}
    logged = json.dumps([e.details for e in db.query(AuditEvent)])
    assert "s3cret-pass" not in logged


def test_a_zigbee_sensor_as_a_condition(db, owner):
    h = owner.home_id
    send(h, "bridge/devices", DEVICES)
    door = devices(db, h)["Back door"]
    only = [{"kind": "input", "id": door.id, "state": "triggered"}]
    assert conditions.check(db, h, only) == only
    send(h, "Back door", {"contact": True})
    db.expire_all()
    assert conditions.unmet(db, h, only) == "Back door is clear"
    send(h, "Back door", {"contact": False})
    db.expire_all()
    assert conditions.unmet(db, h, only) is None
    kitchen = devices(db, h)["Kitchen"]
    with pytest.raises(conditions.ConditionError):
        conditions.check(db, h, [{**only[0], "id": kitchen.id}])


def test_ui_zigbee_panel_and_sensor_card(open_page, db, owner, key):
    h = owner.home_id
    features.set_integration(db, h, "zigbee2mqtt", True, None, None)
    send(h, "bridge/devices", DEVICES)
    send(h, "Back door", {"contact": False})
    page = open_page()
    _ui.ui_login(page, owner)
    card = page.locator('[data-testid="device-card"]', has_text="Back door")
    expect(card.get_by_test_id("input-status")).to_contain_text("Open")
    panel = _ui.go_settings(page, "integrations").get_by_test_id("zigbee2mqtt")
    expect(panel.get_by_test_id("zigbee-status")).to_have_text("No broker yet.")
    panel.get_by_test_id("zigbee-host").fill("192.168.1.10")
    panel.get_by_test_id("zigbee-save").click()
    expect(page.get_by_test_id("status")).to_contain_text("broker saved")
    expect(panel.get_by_test_id("zigbee-status")).to_contain_text(
        "Broker 192.168.1.10:1883"
    )
    expect(panel.get_by_test_id("zigbee-status")).to_contain_text("4 devices")


def test_repeated_reports_write_nothing(db, owner):
    h = owner.home_id
    send(h, "bridge/devices", DEVICES)
    send(h, "Hall climate", {"temperature": 21.5})
    first = devices(db, h)["Hall climate"].last_updated
    send(h, "Hall climate", {"temperature": 21.5, "linkquality": 90})
    assert devices(db, h)["Hall climate"].last_updated == first
    send(h, "Hall climate", {"temperature": 22.0})
    assert devices(db, h)["Hall climate"].last_updated != first


def test_a_thermometer_is_not_an_input(db, owner):
    h = owner.home_id
    send(h, "bridge/devices", DEVICES)
    climate = devices(db, h)["Hall climate"]
    with pytest.raises(conditions.ConditionError, match="no such input"):
        conditions.check(
            db, h, [{"kind": "input", "id": climate.id, "state": "triggered"}]
        )
