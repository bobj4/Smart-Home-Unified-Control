"""The server's UPS through NUT: upsd found and checked when saved, read
each pass as a sensor card, and "ups" alerts when the power goes out, the
battery runs low, and the power comes back. Also: a person can pick more
than six alert kinds."""

import json
import socket
import threading

import pytest
from cryptography.fernet import Fernet
from playwright.sync_api import expect

from app import alerts, features, ups_home
from app.integrations import nut
from app.models import AlertItem, Device
from tests import test_ui as _ui


class FakeUpsd:
    """upsd on 127.0.0.1 (a free port): one UPS, "myups"; logins noted."""

    def __init__(self):
        self.variables = {
            "ups.status": "OL CHRG",
            "battery.charge": "100",
            "battery.runtime": "1800",
            "ups.load": "23",
        }
        self.heard = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn, conn.makefile("rwb") as stream:
                for raw in stream:
                    line = raw.decode().strip()
                    self.heard.append(line)
                    if line == "LIST UPS":
                        reply = (
                            'BEGIN LIST UPS\nUPS myups "Back-UPS 700"\nEND LIST UPS\n'
                        )
                    elif line == "LIST VAR myups":
                        body = "".join(
                            f'VAR myups {k} "{v}"\n' for k, v in self.variables.items()
                        )
                        reply = f"BEGIN LIST VAR myups\n{body}END LIST VAR myups\n"
                    elif line.startswith("LIST VAR"):
                        reply = "ERR UNKNOWN-UPS\n"
                    elif line == "LOGOUT":
                        break
                    else:
                        reply = "OK\n"
                    stream.write(reply.encode())
                    stream.flush()

    def stop(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # wakes accept()
        except OSError:
            pass  # already stopped
        self.sock.close()


@pytest.fixture
def upsd():
    fake = FakeUpsd()
    yield fake
    fake.stop()


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())


def test_nut_readings():
    assert nut.summary(
        {"ups.status": "OB LB", "battery.charge": "9.6", "battery.runtime": "130"}
    ) == {
        "status": "Low battery",
        "battery": "10%",
        "runtime": "2 min",
    }
    assert nut.summary({"ups.status": "OL"})["status"] == "On mains"


def test_ups_saved_read_and_alerting(
    client, db, owner, login, csrf, upsd, key, monkeypatch
):
    h = owner.home_id
    assert login(client, owner).status_code == 200
    url = f"/api/v1/homes/{h}/integrations/ups/nut"
    body = {"host": "127.0.0.1", "port": upsd.port}
    assert client.put(url, json=body, headers=csrf(client)).status_code == 409
    features.set_integration(db, h, "ups", True, None, None)
    r = client.put(url, json={**body, "ups": "other"}, headers=csrf(client))
    assert r.status_code == 422 and "no UPS called other (myups)" in r.text
    r = client.put(
        url,
        json={**body, "username": "monuser", "password": "s3cret"},
        headers=csrf(client),
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert (
        out["ups"] == "myups"
        and out["password_saved"] is True
        and "password" not in out
    )
    assert out["state"] == {
        "status": "On mains",
        "battery": "100%",
        "runtime": "30 min",
        "load": "23%",
    }
    assert "USERNAME monuser" in upsd.heard and "PASSWORD s3cret" in upsd.heard
    card = db.query(Device).filter_by(integration="ups").one()
    assert (card.type, card.name) == ("sensor", "UPS")
    # The power goes out, the battery runs low, the power comes back.
    sent = []
    real = alerts.deliver

    def noting(db_, home, kind, title, text, tag, keep=True):
        sent.append((kind, title))
        return real(db_, home, kind, title, text, tag, keep)

    monkeypatch.setattr(alerts, "deliver", noting)
    for status in ("OB DISCHRG", "OB DISCHRG", "OB LB", "OB DISCHRG", "OL CHRG"):
        upsd.variables["ups.status"] = status
        ups_home.refresh(db, h)
    assert sent == [
        ("ups", "Power out: the UPS is on battery"),
        ("ups", "The UPS battery is low"),
        ("ups", "Power back"),
    ]
    assert db.query(AlertItem).count() == 3
    # upsd stops answering: the card goes offline.
    upsd.stop()
    assert ups_home.refresh(db, h) == 1
    db.refresh(card)
    assert card.online is False


def test_more_than_six_alert_kinds(client, owner, login, csrf):
    assert login(client, owner).status_code == 200
    kinds = list(alerts.KINDS)
    r = client.put(
        f"/api/v1/homes/{owner.home_id}/alerts/mine",
        json={"kinds": kinds},
        headers=csrf(client),
    )
    assert r.status_code == 200, r.text
    assert r.json()["kinds"] == kinds and "ups" in kinds


def test_ui_ups_panel_and_card(open_page, db, owner, upsd, key):
    features.set_integration(db, owner.home_id, "ups", True, None, None)
    page = open_page()
    _ui.ui_login(page, owner)
    panel = _ui.go_settings(page, "integrations").get_by_test_id("ups")
    panel.get_by_test_id("ups-port").fill(str(upsd.port))
    panel.get_by_test_id("ups-save").click()
    expect(page.get_by_test_id("status")).to_contain_text("UPS myups: On mains")
    expect(panel.get_by_test_id("ups-state")).to_have_text(
        "On mains · 100% · 30 min left"
    )
    page.get_by_test_id("nav-devices").click()
    card = page.locator('[data-testid="device-card"]', has_text="UPS")
    expect(card).to_contain_text("On mains")
    assert (
        json.loads(db.query(Device).filter_by(integration="ups").one().state)["load"]
        == "23%"
    )
