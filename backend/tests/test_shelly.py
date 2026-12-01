"""Shelly relays, plugs and meters: added by address or found on the /24,
read each pass (power now, and use today from the device's own count),
switched, and shown on the Energy window (meters apart from plugs)."""

import ipaddress
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from app import features, neighbors, probes, shelly_home
from app.integrations import shelly
from app.models import Device
from tests import test_ui as _ui


class FakeShelly:
    """A Shelly at 127.0.0.N (on the free port the tests use): pages
    {path: body}; asked paths noted."""

    def __init__(self, address, pages):
        self.pages, self.asked = pages, []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                fake.asked.append(self.path)
                body = fake.pages.get(urlparse(self.path).path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(
                    json.dumps(body() if callable(body) else body).encode()
                )

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer((address, shelly.PORT), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def _free_port(monkeypatch):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    monkeypatch.setattr(shelly, "PORT", probe.getsockname()[1])
    probe.close()


@pytest.fixture(autouse=True)
def _fresh_probes():
    probes._misses.clear()
    yield
    probes._misses.clear()


@pytest.fixture
def plug():
    """A Plus Plug S (gen 2), named Kettle."""
    status = {
        "switch:0": {"output": True, "apower": 1200.54, "aenergy": {"total": 1500.0}},
        "sys": {},
    }
    fake = FakeShelly(
        "127.0.0.1",
        {
            "/shelly": {
                "mac": "AABBCCDDEEFF",
                "gen": 2,
                "model": "SNPL-00116US",
                "name": "Kettle",
            },
            "/rpc/Shelly.GetStatus": lambda: status,
            "/rpc/Switch.Set": {"was_on": True},
        },
    )
    fake.status = status
    yield fake
    fake.stop()


@pytest.fixture
def em():
    """A Shelly EM (gen 1): its contactor relay and two meters."""
    fake = FakeShelly(
        "127.0.0.2",
        {
            "/shelly": {"type": "SHEM", "mac": "112233445566"},
            "/status": {
                "relays": [{"ison": False}],
                "emeters": [
                    {"power": 350.0, "total": 20000.0},
                    {"power": 50.0, "total": 1000.0},
                ],
            },
        },
    )
    yield fake
    fake.stop()


def test_added_read_and_switched(client, db, owner, login, csrf, plug, em):
    h = owner.home_id
    assert login(client, owner).status_code == 200
    url = f"/api/v1/homes/{h}/integrations/shelly/devices"
    assert (
        client.post(url, json={"host": "127.0.0.1"}, headers=csrf(client)).status_code
        == 409
    )
    features.set_integration(db, h, "shelly", True, None, None)
    r = client.post(url, json={"host": "127.0.0.1"}, headers=csrf(client))
    assert r.status_code == 201, r.text
    assert [d["name"] for d in r.json()] == ["Kettle"]
    kettle = db.query(Device).filter_by(name="Kettle").one()
    assert kettle.type == "plug"
    state = json.loads(kettle.state)
    assert (state["on"], state["power_w"], state["today_kwh"]) == (True, 1200.5, 0.0)
    # Later: 1 kWh more today.
    plug.status["switch:0"]["aenergy"]["total"] = 2500.0
    shelly_home.refresh(db, h)
    db.refresh(kettle)
    assert json.loads(kettle.state)["today_kwh"] == 1.0
    r = client.post(
        f"/api/v1/homes/{h}/devices/{kettle.id}/command",
        json={"command": "turn_off", "payload": {}},
        headers=csrf(client),
    )
    assert r.status_code == 200, r.text
    assert plug.asked[-1] == "/rpc/Switch.Set?id=0&on=false"
    # A gen 1 Shelly EM: its relay and its two meters.
    r = client.post(url, json={"host": "127.0.0.2"}, headers=csrf(client))
    assert [d["name"] for d in r.json()] == [
        "Shelly SHEM Meter 1",
        "Shelly SHEM Meter 2",
        "Shelly SHEM Relay 1",
    ]
    meter = db.query(Device).filter_by(name="Shelly SHEM Meter 1").one()
    assert meter.type == "sensor" and json.loads(meter.state)["power_w"] == 350.0
    r = client.post(
        f"/api/v1/homes/{h}/devices/{meter.id}/command",
        json={"command": "turn_on", "payload": {}},
        headers=csrf(client),
    )
    assert r.status_code == 422  # a meter does not switch


def test_use_today_starts_again_each_day_and_after_a_reset():
    state = shelly_home.today({}, {"power_w": 10, "total_wh": 5000}, "2026-11-30")
    assert (state["day_start_wh"], state["today_kwh"]) == (5000, 0.0)
    state = shelly_home.today(state, {"power_w": 10, "total_wh": 7500}, "2026-11-30")
    assert state["today_kwh"] == 2.5
    state = shelly_home.today(state, {"power_w": 10, "total_wh": 8000}, "2026-12-01")
    assert state["today_kwh"] == 0.0  # a new day
    state = shelly_home.today(state, {"power_w": 10, "total_wh": 100}, "2026-12-01")
    assert (state["day_start_wh"], state["today_kwh"]) == (
        100,
        0.0,
    )  # its count was reset


def test_found_on_the_network(db, owner, plug, em, monkeypatch):
    h = owner.home_id
    features.set_integration(db, h, "shelly", True, None, None)
    monkeypatch.setattr(
        neighbors, "own_network", lambda: ipaddress.ip_network("127.0.0.0/30")
    )
    assert shelly_home.discover(db, h) == {"created": 4, "updated": 0}
    assert shelly_home.discover(db, h) == {"created": 0, "updated": 4}


def test_ui_energy_window_and_panel(open_page, db, owner, plug, em):
    h = owner.home_id
    features.set_integration(db, h, "shelly", True, None, None)
    shelly_home.add(db, h, "127.0.0.1")
    shelly_home.add(db, h, "127.0.0.2")
    page = open_page()
    _ui.ui_login(page, owner)
    meter = page.locator('[data-testid="device-card"]', has_text="Shelly SHEM Meter 1")
    expect(meter.get_by_test_id("meter-power")).to_have_text("350.0 W · 0.00 kWh today")
    page.get_by_test_id("energy-open").click()
    expect(page.get_by_test_id("energy-total")).to_contain_text(
        "1200.5 W"
    )  # plugs only
    expect(page.get_by_test_id("energy-meter")).to_have_count(2)
    expect(page.get_by_test_id("energy-plug").first).to_contain_text("Kettle")
    page.get_by_test_id("energy-close").click()
    panel = _ui.go_settings(page, "integrations").get_by_test_id("lan-shelly")
    expect(panel.get_by_test_id("lan-devices")).to_contain_text("Kettle · 127.0.0.1")
    expect(panel.get_by_test_id("lan-discover")).to_have_text(
        "Find Shelly devices on my network"
    )
