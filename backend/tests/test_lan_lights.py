"""WiZ and Govee lights on the home network: added by address or found by a
search, read each refresh pass, and commanded, over their own UDP
protocols (here against fake lights on this machine)."""

import json
import socket
import threading

import pytest
from playwright.sync_api import expect

from app import features, lan_lights, probes
from app.integrations import govee, wiz
from app.models import Device
from tests import test_ui as _ui


class FakeLight:
    """A UDP light on 127.0.0.1: answer(message) -> (reply bytes, to port) or None."""

    def __init__(self, answer):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))  # a free port (the tests point there)
        self.port = self.sock.getsockname()[1]
        self.sock.settimeout(0.2)
        self.answer, self.got = answer, []
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stopping.is_set():
            try:
                data, sender = self.sock.recvfrom(4096)
            except TimeoutError:
                continue
            message = json.loads(data)
            self.got.append(message)
            reply = self.answer(message)
            if reply is not None:
                body, port = reply
                self.sock.sendto(
                    json.dumps(body).encode(), ("127.0.0.1", port or sender[1])
                )

    def stop(self):
        self.stopping.set()
        self.thread.join()
        self.sock.close()


@pytest.fixture(autouse=True)
def _fresh_probes():
    probes._misses.clear()
    yield
    probes._misses.clear()


def free_udp_port():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


@pytest.fixture
def wiz_light(monkeypatch):
    pilot = {"state": True, "dimming": 40, "temp": 3000}

    def answer(message):
        method = message["method"]
        if method == "getSystemConfig":
            return {
                "result": {"mac": "A8BB50AABBCC", "moduleName": "ESP01_SHRGB1C_31"}
            }, None
        if method == "getPilot":
            return {"result": pilot}, None
        if method == "setPilot":
            return {"result": {"success": True}}, None
        return {"error": {"message": "nope"}}, None

    light = FakeLight(answer)
    monkeypatch.setattr(wiz, "PORT", light.port)
    yield light
    light.stop()


@pytest.fixture
def govee_light(monkeypatch):
    status = {
        "onOff": 1,
        "brightness": 70,
        "color": {"r": 255, "g": 0, "b": 0},
        "colorTemInKelvin": 0,
    }

    def answer(message):
        if message["msg"]["cmd"] == "devStatus":
            return {
                "msg": {"cmd": "devStatus", "data": status}
            }, govee.LISTEN_PORT  # read now
        return None

    monkeypatch.setattr(govee, "LISTEN_PORT", free_udp_port())
    light = FakeLight(answer)
    monkeypatch.setattr(govee, "CONTROL_PORT", light.port)
    yield light
    light.stop()


def command(client, csrf, home_id, device_id, name, **payload):
    return client.post(
        f"/api/v1/homes/{home_id}/devices/{device_id}/command",
        json={"command": name, "payload": payload},
        headers=csrf(client),
    )


def test_wiz_added_by_address_and_commanded(client, db, owner, login, csrf, wiz_light):
    h = owner.home_id
    assert login(client, owner).status_code == 200
    url = f"/api/v1/homes/{h}/integrations/wiz/devices"
    r = client.post(url, json={"host": "127.0.0.1"}, headers=csrf(client))
    assert r.status_code == 409  # turned off
    features.set_integration(db, h, "wiz", True, None, None)
    r = client.post(url, json={"host": "8.8.8.8"}, headers=csrf(client))
    assert r.status_code == 422 and "home network" in r.text
    r = client.post(url, json={"host": "127.0.0.1"}, headers=csrf(client))
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "WiZ light 1" and r.json()["host"] == "127.0.0.1"
    device = db.query(Device).filter_by(integration="wiz").one()
    assert device.external_id == "a8bb50aabbcc"
    assert json.loads(device.capabilities)["color"] is True
    assert json.loads(device.state) == {
        "on": True,
        "brightness": 40,
        "color_mode": "temp",
        "color_temp": 3000,
    }
    assert (
        command(client, csrf, h, device.id, "set_color", color="#00ff80").status_code
        == 200
    )
    assert (
        command(client, csrf, h, device.id, "set_brightness", brightness=5).status_code
        == 200
    )
    sent = [m["params"] for m in wiz_light.got if m["method"] == "setPilot"]
    assert sent == [
        {"state": True, "r": 0, "g": 255, "b": 128},
        {"state": True, "dimming": 10},  # WiZ dims to 10% at least
    ]


def test_govee_added_read_and_commanded(client, db, owner, login, csrf, govee_light):
    h = owner.home_id
    features.set_integration(db, h, "govee", True, None, None)
    assert login(client, owner).status_code == 200
    r = client.post(
        f"/api/v1/homes/{h}/integrations/govee/devices",
        json={"host": "127.0.0.1"},
        headers=csrf(client),
    )
    assert r.status_code == 201, r.text
    device = db.query(Device).filter_by(integration="govee").one()
    assert device.external_id == "ip:127.0.0.1"
    assert json.loads(device.state) == {
        "on": True,
        "brightness": 70,
        "color_mode": "rgb",
        "color": "#ff0000",
    }
    assert (
        command(client, csrf, h, device.id, "set_color_temp", kelvin=4000).status_code
        == 200
    )
    assert command(client, csrf, h, device.id, "turn_off").status_code == 200
    sent = [m["msg"] for m in govee_light.got if m["msg"]["cmd"] != "devStatus"]
    assert sent == [
        {"cmd": "turn", "data": {"value": 1}},
        {
            "cmd": "colorwc",
            "data": {"color": {"r": 255, "g": 255, "b": 255}, "colorTemInKelvin": 4000},
        },
        {"cmd": "turn", "data": {"value": 0}},
    ]


def test_searching_and_refreshing(db, owner, monkeypatch):
    h = owner.home_id
    for brand in ("wiz", "govee"):
        features.set_integration(db, h, brand, True, None, None)
    monkeypatch.setattr(
        wiz, "discover", lambda broadcast: ["192.168.1.60", "192.168.1.61"]
    )

    def describe(host):
        if host == "192.168.1.61":
            raise wiz.WizError("not WiZ")
        return {
            "id": "aa",
            "host": host,
            "module": "ESP_SOCKET",
            **wiz.kind("ESP_SOCKET"),
        }

    monkeypatch.setattr(wiz, "describe", describe)
    assert lan_lights.discover(db, h, "wiz") == {"created": 1, "updated": 0}
    plug = db.query(Device).filter_by(integration="wiz").one()
    assert (plug.type, plug.name) == ("plug", "WiZ plug 1")
    # Govee: one added by address is matched by the search's id.
    db.add(
        Device(
            home_id=h,
            integration="govee",
            external_id="ip:192.168.1.70",
            type="light",
            name="Strip",
            capabilities=json.dumps({"host": "192.168.1.70"}),
            state="{}",
            online=True,
        )
    )
    db.commit()
    monkeypatch.setattr(
        govee,
        "scan",
        lambda: [
            {"id": "1f:80", "host": "192.168.1.70", "model": "H6159"},
            {"id": "2a:90", "host": "192.168.1.71", "model": "H6008"},
        ],
    )
    assert lan_lights.discover(db, h, "govee") == {"created": 1, "updated": 1}
    strip = db.query(Device).filter_by(name="Strip").one()
    assert strip.external_id == "1f:80"
    # Refresh: the WiZ plug answers; one Govee light does not.
    monkeypatch.setattr(wiz, "read", lambda host: {"on": False})
    monkeypatch.setattr(govee, "read_all", lambda hosts: {"192.168.1.70": {"on": True}})
    assert lan_lights.refresh(db, h) >= 2
    db.expire_all()
    offline = {
        d.name: d.online
        for d in db.query(Device).filter(Device.integration.in_(["wiz", "govee"]))
    }
    assert offline == {"WiZ plug 1": True, "Strip": True, "Govee light 2": False}
    assert json.loads(strip.state)["on"] is True


def test_ui_wiz_and_govee_panels(open_page, db, owner, monkeypatch):
    h = owner.home_id
    for brand in ("wiz", "govee"):
        features.set_integration(db, h, brand, True, None, None)
    monkeypatch.setattr(
        govee,
        "scan",
        lambda: [{"id": "1f:80", "host": "192.168.1.70", "model": "H6159"}],
    )
    page = open_page()
    _ui.ui_login(page, owner)
    section = _ui.go_settings(page, "integrations")
    expect(
        section.get_by_test_id("lan-wiz").get_by_test_id("lan-empty")
    ).to_be_visible()
    panel = section.get_by_test_id("lan-govee")
    panel.get_by_test_id("lan-discover").click()
    expect(page.get_by_test_id("status")).to_contain_text("Govee: 1 new")
    expect(panel.get_by_test_id("lan-devices")).to_contain_text(
        "Govee light 1 · 192.168.1.70"
    )
