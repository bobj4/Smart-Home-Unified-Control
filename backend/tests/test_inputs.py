"""Inputs (an alarm relay's output, say): by URL, over MQTT, or wired to the
server, each its own integration (URL, MQTT and Wired Inputs). Each shows
as a sensor, runs a scene when it triggers and another when it clears, and
alerts. Nothing reaches a real broker or GPIO chip here."""

import json
from types import SimpleNamespace

import pytest
from playwright.sync_api import expect

from app import input_watch, inputs
from app.models import Device, InputTrigger
from tests import test_alerts as _alerts
from tests import test_package1 as _package1
from tests import test_ui as _ui
from tests.test_scene_reset import put_state, scene
from tests.test_schedules_scenes import state

secrets_key, outbox, pushed = _package1.secrets_key, _package1.outbox, _alerts.pushed


def url(home_id, end=""):
    return f"/api/v1/homes/{home_id}/inputs{end}"


def turn_on(client, csrf, home_id, *integrations, **settings):
    """Turn on these input integrations, and save these settings."""
    for integration in integrations:
        r = client.put(
            f"/api/v1/homes/{home_id}/integrations/{integration}",
            json={"enabled": True},
            headers=csrf(client),
        )
        assert r.status_code == 200, r.text
    r = client.put(url(home_id, "/settings"), json=settings, headers=csrf(client))
    assert r.status_code == 200, r.text
    return r.json()


def test_url_input_runs_scenes_alerts_and_shows(
    client,
    new_client,
    db,
    owner,
    make_user,
    login,
    csrf,
    make_device,
    secrets_key,
    outbox,
    pushed,
):
    lamp = make_device(owner.home_id, name="Lamp")
    put_state(db, lamp, on=False)
    _alerts.ready(client, db, owner, login, csrf, ["input"], push=False)
    on_scene = scene(
        client,
        csrf,
        owner.home_id,
        [{"kind": "device", "id": lamp, "command": "turn_on", "payload": {}}],
        name="Alarm on",
    )
    off_scene = scene(
        client,
        csrf,
        owner.home_id,
        [{"kind": "device", "id": lamp, "command": "turn_off", "payload": {}}],
        name="Alarm off",
    )
    body = {
        "name": "Alarm relay",
        "source": "webhook",
        "room": "Hall",
        "on_scene_id": on_scene["id"],
        "off_scene_id": off_scene["id"],
    }
    # URL inputs must be turned on first... the input can be made, but calls do nothing.
    r = client.post(url(owner.home_id), json=body, headers=csrf(client))
    assert r.status_code == 201, r.text
    made = r.json()
    token = made["token"]
    assert made["has_url"] and len(token) > 30
    hook = f"/api/v1/hooks/input/{token}"
    assert new_client().get(f"{hook}/on").status_code == 404  # URL inputs are off
    turn_on(client, csrf, owner.home_id, "url_inputs")
    module = new_client()  # no login: only the secret address
    r = module.get(f"{hook}/on")
    assert r.json() == {"input": "Triggered", "changed": True}
    assert state(db, lamp)["on"] is True
    assert any("Alarm relay triggered" in mail[1] for mail in outbox)
    card = db.get(Device, made["device_id"])
    db.refresh(card)
    assert (card.type, card.integration, card.room) == ("sensor", "url_inputs", "Hall")
    assert json.loads(card.state)["input"] == "Triggered"
    assert module.get(f"{hook}/on").json()["changed"] is False  # the same again
    assert module.post(f"{hook}/off").json() == {"input": "Clear", "changed": True}
    assert state(db, lamp)["on"] is False
    assert module.get(f"{hook[:-4]}xxxx/on").status_code == 404
    # A new address: the old one stops.
    new = client.post(
        url(owner.home_id, f"/{made['id']}/new-url"), headers=csrf(client)
    ).json()
    assert module.get(f"{hook}/on").status_code == 404
    assert module.get(f"/api/v1/hooks/input/{new['token']}/on").status_code == 200
    # Only admins see or change inputs.
    member = make_user(owner.home_id, role="operator")
    other = new_client()
    assert login(other, member).status_code == 200
    assert other.get(url(owner.home_id)).status_code == 403
    # Deleting it removes its card.
    client.delete(url(owner.home_id, f"/{made['id']}"), headers=csrf(client))
    assert db.get(Device, made["device_id"]) is None


def test_url_calls_are_limited(client, new_client, db, owner, login, csrf):
    assert login(client, owner).status_code == 200
    turn_on(client, csrf, owner.home_id, "url_inputs")
    made = client.post(
        url(owner.home_id),
        json={"name": "Door", "source": "webhook"},
        headers=csrf(client),
    ).json()
    module = new_client()
    hook = f"/api/v1/hooks/input/{made['token']}"
    codes = [
        module.get(f"{hook}/{'on' if n % 2 else 'off'}").status_code for n in range(35)
    ]
    assert codes.count(429) == 5


def test_checks(client, db, owner, login, csrf):
    assert login(client, owner).status_code == 200
    r = client.put(
        url(owner.home_id, "/settings"),
        json={"mqtt_host": ""},
        headers=csrf(client),
    )
    assert r.status_code == 422  # no broker
    bad = (
        {"name": "x", "source": "mqtt"},  # no topic
        {"name": "x", "source": "wired"},  # no line
        {"name": "x", "source": "mqtt", "topic": "alarm/#"},  # wildcard
        {"name": "x", "source": "webhook", "on_scene_id": "nope"},
        {"name": "x", "source": "serial"},
    )
    for body in bad:
        assert (
            client.post(url(owner.home_id), json=body, headers=csrf(client)).status_code
            == 422
        ), body


def test_test_button_and_mqtt_password_kept_secret(
    client, db, owner, login, csrf, secrets_key
):
    assert login(client, owner).status_code == 200
    shown = turn_on(
        client,
        csrf,
        owner.home_id,
        "mqtt_inputs",
        mqtt_host="192.168.1.10",
        mqtt_username="home",
        mqtt_password="s3cret",
    )
    assert shown["mqtt_password_set"] is True and "s3cret" not in json.dumps(shown)
    made = client.post(
        url(owner.home_id),
        json={"name": "Relay", "source": "mqtt", "topic": "alarm/relay1"},
        headers=csrf(client),
    ).json()
    r = client.post(
        url(owner.home_id, f"/{made['id']}/test"),
        json={"triggered": True},
        headers=csrf(client),
    )
    assert r.json()["triggered"] is True and r.json()["changed"] is True
    listed = client.get(url(owner.home_id)).json()
    assert listed["inputs"][0]["triggered"] is True
    assert listed["settings"]["mqtt_host"] == "192.168.1.10"


def test_mqtt_messages(db, owner, monkeypatch):
    """A watcher's message: its on and off payloads (case, spaces ignored)."""
    from app import features

    features.set_integration(db, owner.home_id, "mqtt_inputs", True, None, None)
    settings = inputs.settings_for(db, owner.home_id)
    settings.mqtt_host = "broker"
    db.add(settings)
    relay = InputTrigger(
        home_id=owner.home_id,
        name="Relay",
        source="mqtt",
        topic="alarm/1",
        on_payload="ALARM",
        off_payload="OK",
    )
    db.add(relay)
    db.commit()
    mqtt, wired = input_watch.wanted(db)
    assert mqtt[owner.home_id][1] == (("alarm/1", ((relay.id, "ALARM", "OK"),)),)
    assert wired == {}
    seen = []
    monkeypatch.setattr(
        input_watch,
        "_apply",
        lambda home, trigger, on, how: seen.append((trigger, on, how)),
    )
    watch = object.__new__(input_watch.MqttWatch)
    watch.home_id, watch.topics = (
        owner.home_id,
        {"alarm/1": [(relay.id, "ALARM", "OK")]},
    )
    for payload in (b" alarm\n", b"ok", b"other"):
        watch._message(None, None, SimpleNamespace(topic="alarm/1", payload=payload))
    assert seen == [(relay.id, True, "mqtt"), (relay.id, False, "mqtt")]


def test_wired_lines_debounced(db, owner, monkeypatch):
    seen = []
    monkeypatch.setattr(
        input_watch, "_apply", lambda home, trigger, on, how: seen.append((trigger, on))
    )
    # Line 4, active low: 1 (pulled up) is clear, 0 (pulled down by the relay) triggers.
    readings = iter([1, 1, 0, 1, 0, 0, 0, 1, 1])

    class Lines:
        def get_value(self, line):
            return next(readings)

        def release(self):
            pass

    holder = {}

    def sleep(seconds):
        if seen and len(seen) >= 3:
            holder["watch"].stopping.set()

    def opener(chip, lines):
        assert (chip, lines) == ("/dev/gpiochip0", {4: True})
        return Lines()

    class Inline:
        def __init__(self, target, daemon):
            self.target = target

        def start(self):
            pass

    monkeypatch.setattr(input_watch.threading, "Thread", Inline)
    watch = input_watch.WiredWatch(
        owner.home_id,
        ("/dev/gpiochip0", ((4, "relay", True),)),
        opener=opener,
        sleep=sleep,
    )
    holder["watch"] = watch
    try:
        watch._run()
    except StopIteration:
        pass
    assert seen == [("relay", False), ("relay", True), ("relay", False)]
    assert "watching 1 line" in input_watch.status(owner.home_id)["wired"]


def test_wired_without_gpio_says_why(owner, monkeypatch):
    class Inline:
        def __init__(self, target, daemon):
            self.target = target

        def start(self):
            self.target()

    def missing(chip, lines):
        raise FileNotFoundError(chip)

    monkeypatch.setattr(input_watch.threading, "Thread", Inline)
    input_watch.WiredWatch(
        owner.home_id, ("/dev/gpiochip0", ((4, "relay", True),)), opener=missing
    )
    assert input_watch.status(owner.home_id)["wired"].startswith(
        "not available: FileNotFoundError"
    )


def test_ui_inputs_panel_and_card(open_page, db, owner, make_device):
    from app import features

    features.set_integration(db, owner.home_id, "url_inputs", True, None, None)
    page = open_page()
    _ui.ui_login(page, owner)
    section = _ui.go_settings(page, "integrations")
    expect(section.get_by_test_id("inputs-mqtt")).to_have_count(0)  # not turned on
    panel = section.get_by_test_id("inputs-webhook")
    expect(panel.get_by_test_id("inputs-empty")).to_be_visible()
    expect(panel.get_by_test_id("inputs-settings")).to_have_count(0)  # nothing to set
    panel.get_by_test_id("input-add").click()
    editor = panel.get_by_test_id("input-editor")
    editor.get_by_test_id("input-name").fill("Alarm relay")
    editor.get_by_test_id("input-room").fill("Hall")
    editor.get_by_test_id("input-save").click()
    expect(panel.get_by_test_id("input-url-on")).to_contain_text("/api/v1/hooks/input/")
    on_url = panel.get_by_test_id("input-url-on").inner_text()
    assert on_url.endswith("/on")
    row = panel.get_by_test_id("input-row")
    expect(row.get_by_test_id("input-row-state")).to_contain_text("Clear · By URL")
    row.get_by_test_id("input-test").click()
    expect(page.get_by_test_id("status")).to_contain_text(
        "Alarm relay: triggered (test)"
    )
    page.goto(page.url.split("#")[0] + "#/devices")
    card = _ui.card(page, "Alarm relay")
    expect(card.get_by_test_id("input-status")).to_contain_text("Triggered")
    expect(card.get_by_test_id("integration-off")).to_have_count(0)


@pytest.fixture(autouse=True)
def _clean_status():
    yield
    input_watch._status.clear()
