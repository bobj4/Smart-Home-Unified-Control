"""A scene's Reset checks its work: each light, plug and TV must report
being back as it was. One that reports otherwise (a bulb that missed the
command) is an error, and is kept for another Reset."""

import json

import pytest

from app import scene_reset
from app.models import Scene
from tests.test_scene_reset import put_state, scene
from tests.test_schedules_scenes import base, state, step


@pytest.fixture
def no_waiting(monkeypatch):
    waits = []
    monkeypatch.setattr(scene_reset, "_wait", lambda seconds: waits.append(seconds))
    return waits


def ran(client, csrf, home_id, made):
    r = client.post(base(home_id, f"/scenes/{made['id']}/run"), headers=csrf(client))
    assert r.status_code == 200, r.text


def test_a_light_that_does_not_go_back_is_an_error(
    client, db, owner, login, csrf, make_device, monkeypatch, no_waiting
):
    lamp = make_device(owner.home_id, name="Master Bedroom Downlight 1")
    kettle = make_device(owner.home_id, device_type="plug", name="Kettle")
    put_state(db, lamp, on=True, brightness=60, color_mode="temp", color_temp=2900)
    put_state(db, kettle, on=True)
    assert login(client, owner).status_code == 200
    made = scene(
        client,
        csrf,
        owner.home_id,
        [step(lamp, "set_color", color="#ff0000"), step(kettle, "turn_off")],
    )
    ran(client, csrf, owner.home_id, made)
    # The bulb reports on its own (as Cync bulbs do): after the Reset it
    # says it is still red. The kettle went back.
    monkeypatch.setattr(scene_reset, "REPORTING", ("simulated",))

    def late_report(seconds):
        no_waiting.append(seconds)
        put_state(db, lamp, on=True, color_mode="rgb", color="#ff0000")

    monkeypatch.setattr(scene_reset, "_wait", late_report)
    reset = base(owner.home_id, f"/scenes/{made['id']}/reset")
    r = client.post(reset, headers=csrf(client))
    assert r.status_code == 200, r.text
    assert r.json()["failed"] == [
        {
            "name": "Master Bedroom Downlight 1",
            "reason": "did not go back: it reports on, 60%, #ff0000",
        }
    ]
    assert no_waiting[0] == scene_reset.SETTLE_SECONDS  # given time to report
    assert sum(no_waiting) >= scene_reset.CHECK_SECONDS  # and kept trying
    assert state(db, kettle)["on"] is True
    # Kept for another try: only the lamp.
    db.expire_all()
    kept = json.loads(db.get(Scene, made["id"]).before)
    assert list(kept) == [lamp]
    # Another Reset, the bulb now taking it: done, nothing kept.
    monkeypatch.setattr(scene_reset, "_wait", lambda seconds: None)
    r = client.post(reset, headers=csrf(client))
    assert r.json() == {"done": 1, "failed": []}
    now = state(db, lamp)
    assert (now["color_mode"], now["color_temp"]) == ("temp", 2900)
    db.expire_all()
    assert db.get(Scene, made["id"]).before is None


def test_a_report_that_comes_a_little_late_is_waited_for(
    client, db, owner, login, csrf, make_device, monkeypatch, no_waiting
):
    """The bulb first says red, then (a moment later) the white: back."""
    lamp = make_device(owner.home_id)
    put_state(db, lamp, on=True, brightness=60, color_mode="temp", color_temp=2900)
    assert login(client, owner).status_code == 200
    made = scene(
        client, csrf, owner.home_id, [step(lamp, "set_color", color="#ff0000")]
    )
    ran(client, csrf, owner.home_id, made)
    monkeypatch.setattr(scene_reset, "REPORTING", ("simulated",))
    reports = iter([{"color_mode": "rgb", "color": "#ff0000"}])

    def reports_late(seconds):
        no_waiting.append(seconds)
        report = next(reports, None)
        if report is not None:
            put_state(db, lamp, **report)  # still the red, for now
        else:
            put_state(db, lamp, color_mode="temp", color_temp=2900)

    monkeypatch.setattr(scene_reset, "_wait", reports_late)
    r = client.post(
        base(owner.home_id, f"/scenes/{made['id']}/reset"), headers=csrf(client)
    )
    assert r.json() == {"done": 1, "failed": []}
    assert len(no_waiting) == 2  # settle, then once more


def test_devices_that_do_not_report_on_their_own_are_checked_at_once(
    client, db, owner, login, csrf, make_device, no_waiting
):
    lamp = make_device(owner.home_id)
    put_state(db, lamp, on=True, brightness=80)
    assert login(client, owner).status_code == 200
    made = scene(
        client, csrf, owner.home_id, [step(lamp, "set_brightness", brightness=20)]
    )
    ran(client, csrf, owner.home_id, made)
    r = client.post(
        base(owner.home_id, f"/scenes/{made['id']}/reset"), headers=csrf(client)
    )
    assert r.json() == {"done": 1, "failed": []}
    assert no_waiting == []  # no wait: what it was told is what it is
    assert state(db, lamp)["brightness"] == 80


def test_reports_in_brief():
    assert scene_reset._brief("light", {"on": False}) == "off"
    assert scene_reset._brief("plug", {"on": True}) == "on"
    light = {"on": True, "brightness": 40, "color_mode": "temp", "color_temp": 2700}
    assert scene_reset._brief("light", light) == "on, 40%, 2700 K"
