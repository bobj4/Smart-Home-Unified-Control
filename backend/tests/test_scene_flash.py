"""A scene step that flashes lights: how many times (0: until stopped),
how long a flash lasts and how long between, after the scene's other steps, in the
background; each light ends on or off as it was. (The flashing itself is
run here without waiting.)"""

import json

import pytest
from playwright.sync_api import expect

from app import flash
from app.models import Device
from tests import test_ui as _ui
from tests.test_scene_reset import put_state, scene
from tests.test_schedules_scenes import base, state

FLASH = {"times": 2, "on_seconds": 1.5, "off_seconds": 0.5}


@pytest.fixture
def flashes(monkeypatch):
    """Flashing runs at once, in the test (no thread, no waiting), with the
    switching it did and the pauses it took."""
    seen = {"pauses": [], "switches": [], "stop_after": None, "during": None}
    real_switch = flash._switch

    def switch(db, device, on):
        seen["switches"].append((device.name, on))
        return real_switch(db, device, on)

    class Inline:
        def __init__(self, target, args, daemon):
            self.args = args

        def start(self):
            run_id, run, ids, payload, user_id = self.args

            def wait(seconds):
                seen["pauses"].append(seconds)
                if seen["during"] and len(seen["pauses"]) == 3:
                    seen["during"](run)
                if seen["stop_after"] and len(seen["pauses"]) >= seen["stop_after"]:
                    run.stop.set()
                return run.stop.is_set()

            flash._flash(run_id, run, ids, payload, user_id, wait=wait)

    monkeypatch.setattr(flash, "_switch", switch)
    monkeypatch.setattr(flash.threading, "Thread", Inline)
    flash._runs.clear()
    return seen


def test_flash_step_checks():
    assert flash.check({"times": 3, "on_seconds": 1, "off_seconds": 2.25}) == {
        "times": 3,
        "on_seconds": 1.0,
        "off_seconds": 2.2,
    }
    unlimited = {"times": 0, "on_seconds": 10, "off_seconds": 10}
    assert flash.check(unlimited) == {
        **unlimited,
        "on_seconds": 10.0,
        "off_seconds": 10.0,
    }
    for bad in (
        {"times": -1, "on_seconds": 1, "off_seconds": 1},
        {"times": 21, "on_seconds": 1, "off_seconds": 1},
        {"times": 2, "on_seconds": 0.1, "off_seconds": 1},
        {"times": 2, "on_seconds": 1, "off_seconds": 11},
        {"times": True, "on_seconds": 1, "off_seconds": 1},
        {"times": 20, "on_seconds": 10, "off_seconds": 10},  # 400 s in all
        {"times": 2, "on_seconds": 1},
    ):
        with pytest.raises(flash.FlashError):
            flash.check(bad)


def test_scene_flashes_after_its_other_steps(
    client, db, owner, login, csrf, make_device, flashes
):
    lamp = make_device(owner.home_id, name="Lamp")
    porch = make_device(owner.home_id, name="Porch")
    kettle = make_device(owner.home_id, device_type="plug", name="Kettle")
    put_state(db, lamp, on=True, brightness=80)
    put_state(db, porch, on=False)
    assert login(client, owner).status_code == 200
    too_many = {"times": 99, "on_seconds": 1, "off_seconds": 1}
    r = client.post(
        base(owner.home_id, "/scenes"),
        json={
            "name": "Bad",
            "steps": [
                {"kind": "device", "id": lamp, "command": "flash", "payload": too_many}
            ],
        },
        headers=csrf(client),
    )
    assert r.status_code == 422 and "times must be" in r.text
    r = client.post(
        base(owner.home_id, "/scenes"),
        json={
            "name": "Plug flash",
            "steps": [
                {"kind": "device", "id": kettle, "command": "flash", "payload": FLASH}
            ],
        },
        headers=csrf(client),
    )
    assert r.status_code == 422 and "only lights flash" in r.text
    made = scene(
        client,
        csrf,
        owner.home_id,
        [
            {"kind": "device", "id": lamp, "command": "flash", "payload": FLASH},
            {"kind": "device", "id": porch, "command": "flash", "payload": FLASH},
            {
                "kind": "device",
                "id": lamp,
                "command": "set_brightness",
                "payload": {"brightness": 30},
            },
        ],
    )
    r = client.post(
        base(owner.home_id, f"/scenes/{made['id']}/run"), headers=csrf(client)
    )
    assert r.json()["failed"] == []
    # The brightness came first; the lamp (on) went off first, then two flashes.
    assert state(db, lamp)["brightness"] == 30
    lamp_switches = [on for name, on in flashes["switches"] if name == "Lamp"]
    assert lamp_switches == [False, True, False, True, False, True]
    porch_switches = [on for name, on in flashes["switches"] if name == "Porch"]
    assert porch_switches == [True, False, True, False]
    assert flashes["pauses"] == [0.5, 1.5, 0.5, 1.5]
    # Back as they were: the lamp on, the porch off.
    assert state(db, lamp)["on"] is True and state(db, porch)["on"] is False
    assert flash._runs == {}


def test_a_light_already_flashing_is_left_to_finish(monkeypatch):
    started = []

    class Noted:
        def __init__(self, target, args, daemon):
            self.args = args

        def start(self):
            started.append(self.args)

    flash._runs.clear()
    flash._runs["x"] = flash.Run("h", None, {"a"})
    monkeypatch.setattr(flash.threading, "Thread", Noted)
    assert flash.start("h", ["a", "b", "b"], FLASH, None) == ["b"]
    assert started[0][2] == ["b"]
    flash._runs.clear()


def test_until_stopped(client, db, owner, login, csrf, make_device, flashes):
    lamp = make_device(owner.home_id, name="Lamp")
    porch = make_device(owner.home_id, name="Porch")
    for device_id in (lamp, porch):
        put_state(db, device_id, on=False)
    assert login(client, owner).status_code == 200
    forever = {"times": 0, "on_seconds": 1, "off_seconds": 1}
    made = scene(
        client,
        csrf,
        owner.home_id,
        [
            {"kind": "device", "id": lamp, "command": "flash", "payload": forever},
            {"kind": "device", "id": porch, "command": "flash", "payload": forever},
        ],
    )

    def someone_turns_the_porch_on(run):
        assert flash.flashing_scenes(owner.home_id) == {made["id"]}
        listed = client.get(base(owner.home_id)).json()["scenes"][0]
        assert listed["flashing"] is True
        r = client.post(
            f"/api/v1/homes/{owner.home_id}/devices/{porch}/command",
            json={"command": "turn_on", "payload": {}},
            headers=csrf(client),
        )
        assert r.status_code == 200, r.text

    flashes["during"] = someone_turns_the_porch_on
    flashes["stop_after"] = 9  # Stop flashing, in effect
    run = base(owner.home_id, f"/scenes/{made['id']}/run")
    assert client.post(run, headers=csrf(client)).json()["done"] == 2
    assert len(flashes["pauses"]) == 9  # it kept going until stopped
    # The porch: on, off, on, then let go when someone switched it.
    assert [on for name, on in flashes["switches"] if name == "Porch"] == [
        True,
        False,
        True,
    ]
    assert state(db, porch)["on"] is True  # what it was told, not put back
    assert state(db, lamp)["on"] is False  # back as it was
    assert client.get(base(owner.home_id)).json()["scenes"][0]["flashing"] is False


def test_stop_flashing_button_route(client, db, owner, login, csrf, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    assert login(client, owner).status_code == 200
    made = scene(
        client,
        csrf,
        owner.home_id,
        [{"kind": "device", "id": lamp, "command": "turn_on", "payload": {}}],
    )
    flash._runs.clear()
    run = flash.Run(owner.home_id, made["id"], {lamp})
    flash._runs["r"] = run
    stop = base(owner.home_id, f"/scenes/{made['id']}/stop-flashing")
    assert client.post(stop, headers=csrf(client)).json() == {"stopped": 1}
    assert run.stop.is_set()
    flash._runs.clear()


def test_group_flash(client, db, owner, login, csrf, make_device, flashes):
    a = make_device(owner.home_id, name="A")
    b = make_device(owner.home_id, name="B")
    assert login(client, owner).status_code == 200
    group = client.post(
        f"/api/v1/homes/{owner.home_id}/groups",
        json={"name": "Den", "device_ids": [a, b]},
        headers=csrf(client),
    ).json()
    made = scene(
        client,
        csrf,
        owner.home_id,
        [{"kind": "group", "id": group["id"], "command": "flash", "payload": FLASH}],
    )
    r = client.post(
        base(owner.home_id, f"/scenes/{made['id']}/run"), headers=csrf(client)
    )
    assert (r.json()["done"], r.json()["failed"]) == (2, [])
    assert sorted({name for name, _ in flashes["switches"]}) == ["A", "B"]


def test_ui_flash_step(open_page, db, owner, make_device):
    make_device(owner.home_id, name="Porch light")
    page = open_page()
    _ui.ui_login(page, owner)
    page.get_by_test_id("nav-schedules").click()
    page.get_by_test_id("scene-new").click()
    editor = page.get_by_test_id("scene-editor")
    editor.get_by_test_id("scene-name").fill("Alarm")
    editor.get_by_test_id("step-command").select_option("flash")
    expect(editor.get_by_test_id("step-flash-times")).to_have_value("3")
    editor.get_by_test_id("step-flash-times").fill("5")
    editor.get_by_test_id("step-flash-on_seconds").fill("2")
    editor.get_by_test_id("step-flash-off_seconds").fill("0.5")
    editor.get_by_test_id("scene-editor-save").click()
    expect(page.get_by_test_id("scene-card")).to_contain_text("Alarm")
    db.expire_all()
    from app.models import Scene

    saved = json.loads(db.query(Scene).one().steps)
    assert saved[0]["command"] == "flash"
    assert saved[0]["payload"] == {"times": 5, "on_seconds": 2.0, "off_seconds": 0.5}
    assert db.query(Device).count() == 1
