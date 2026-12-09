"""A scene's Cync lights and plugs change together: each device's commands
as one change (power, brightness and colour in one Cync "combo" command),
all over one connection; a device that fails keeps its state and the others
go ahead. Reset goes the same way, and allows for a bulb's rounding."""

import asyncio
import concurrent.futures
import json

import pytest
from pycync.devices.capabilities import CyncCapability

from app import cync_batch, cync_home, features, scene_reset
from app.models import Device, Scene
from tests.test_schedules_scenes import base, state, step


@pytest.fixture
def cync_lights(db, owner):
    features.set_integration(db, owner.home_id, "cync", True, None, None)

    def make(external, name, kind="light", **caps):
        device = Device(
            home_id=owner.home_id,
            integration="cync",
            external_id=external,
            type=kind,
            name=name,
            capabilities=json.dumps(caps),
            state=json.dumps(
                {
                    "on": False,
                    "brightness": 100,
                    "color_mode": "temp",
                    "color_temp": 2700,
                }
            ),
            online=True,
        )
        db.add(device)
        db.commit()
        return device.id

    return {
        "lamp": make("77-1", "Lamp", dimming=True, white=True, color=True),
        "strip": make("77-2", "Strip", dimming=True, white=True, color=True),
        "plug": make("77-3", "Heater", "plug"),
    }


@pytest.fixture
def sent(monkeypatch):
    """What reached Cync: one list of changes per connection used."""
    calls = {"batches": [], "fail": set()}

    def send(db, home_id, changes):
        calls["batches"].append(changes)
        return {
            d: ("Cync did not answer in time" if d in calls["fail"] else None)
            for d in changes
        }

    monkeypatch.setattr(cync_batch, "send", send)
    return calls


def run(client, csrf, home_id, steps):
    r = client.post(
        base(home_id, "/scenes"),
        json={"name": "Evening", "steps": steps},
        headers=csrf(client),
    )
    assert r.status_code == 201, r.text
    scene_id = r.json()["id"]
    out = client.post(
        base(home_id, f"/scenes/{scene_id}/run"), headers=csrf(client)
    ).json()
    return scene_id, out


def test_a_scene_sends_each_cync_device_once(
    client, db, owner, login, csrf, cync_lights, sent
):
    lamp, strip, plug = cync_lights["lamp"], cync_lights["strip"], cync_lights["plug"]
    db.get(Device, plug).state = json.dumps({"on": True})
    db.commit()
    assert login(client, owner).status_code == 200
    _, out = run(
        client,
        csrf,
        owner.home_id,
        [
            step(lamp, "turn_on"),
            step(lamp, "set_brightness", brightness=40),
            step(lamp, "set_color_temp", kelvin=6500),
            step(strip, "set_color", color="#ff0000"),
            step(plug, "turn_off"),
        ],
    )
    assert out == {"done": 5, "failed": []}
    assert sent["batches"] == [
        {
            "77-1": {"on": True, "brightness": 40, "color_temp": 100},  # 100: coolest
            "77-2": {"on": True, "brightness": 100, "rgb": (255, 0, 0)},
            "77-3": {"on": False},
        }
    ]
    assert (
        state(db, lamp)["color_temp"] == 6500 and state(db, strip)["color"] == "#ff0000"
    )


def test_one_failing_light_leaves_the_rest(
    client, db, owner, login, csrf, cync_lights, sent
):
    lamp, strip = cync_lights["lamp"], cync_lights["strip"]
    sent["fail"].add("77-2")
    assert login(client, owner).status_code == 200
    _, out = run(
        client, csrf, owner.home_id, [step(lamp, "turn_on"), step(strip, "turn_on")]
    )
    assert out == {
        "done": 1,
        "failed": [{"name": "Strip", "reason": "Cync did not answer in time"}],
    }
    assert state(db, lamp)["on"] is True and state(db, strip)["on"] is False


def test_reset_puts_cync_colours_back(
    client, db, owner, login, csrf, cync_lights, sent
):
    lamp = cync_lights["lamp"]
    assert login(client, owner).status_code == 200
    db.get(Device, lamp).state = json.dumps(
        {"on": True, "brightness": 80, "color_mode": "temp", "color_temp": 2700}
    )
    db.commit()
    scene_id, _ = run(
        client,
        csrf,
        owner.home_id,
        [
            step(lamp, "set_brightness", brightness=30),
            step(lamp, "set_color", color="#0000ff"),
        ],
    )
    # The bulb reports back a little differently than it was told.
    device = db.get(Device, lamp)
    device.state = json.dumps(
        {"on": True, "brightness": 29, "color_mode": "rgb", "color": "#0204fe"}
    )
    db.commit()
    r = client.post(
        base(owner.home_id, f"/scenes/{scene_id}/reset"), headers=csrf(client)
    )
    assert r.json() == {"done": 2, "failed": []}
    assert sent["batches"][-1] == {
        "77-1": {
            "on": True,
            "brightness": 80,
            "color_temp": cync_home.kelvin_to_cync(2700),
        }
    }
    db.expire_all()
    assert db.get(Scene, scene_id).before is None


def test_rounding_counts_as_the_same():
    a = {"brightness": 30, "color_mode": "temp", "color_temp": 2700}
    assert scene_reset.same("brightness", a, {"brightness": 32})
    assert not scene_reset.same("brightness", a, {"brightness": 40})
    assert scene_reset.same("color", a, {"color_mode": "temp", "color_temp": 2800})
    assert not scene_reset.same("color", a, {"color_mode": "temp", "color_temp": 3200})
    assert not scene_reset.same("color", a, {"color_mode": "rgb", "color": "#ffffff"})
    red = {"color_mode": "rgb", "color": "#ff0000"}
    assert scene_reset.same("color", red, {"color_mode": "rgb", "color": "#f80a04"})
    assert not scene_reset.same("color", red, {"color_mode": "rgb", "color": "#00ff00"})


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(cync_batch, "PACE_SECONDS", 0)
    monkeypatch.setattr(cync_batch, "CHECK_SECONDS", 0)


def in_thread(coro):
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class FakeLight:
    def __init__(self, unique_id, *caps):
        self.unique_id = unique_id
        self.capabilities = set(caps)


class FakeClient:
    def __init__(self):
        self.calls = []

    async def set_combo(self, device, on, brightness, color_temp, rgb):
        if device.unique_id == "bad":
            raise RuntimeError("no")
        self.calls.append(("combo", device.unique_id, on, brightness, color_temp, rgb))

    async def set_power_state(self, device, on):
        self.calls.append(("power", device.unique_id, on))

    async def set_rgb(self, device, rgb):
        self.calls.append(("rgb", device.unique_id, rgb))

    async def set_color_temp(self, device, value):
        self.calls.append(("temp", device.unique_id, value))


def test_changes_over_one_connection(monkeypatch):
    async def no_hub_wait(api):
        return None

    monkeypatch.setattr(cync_batch.cync, "ensure_hub", no_hub_wait)
    client = FakeClient()
    api = type("Api", (), {})()
    api._command_client = client
    lights = [
        FakeLight("1", CyncCapability.DIMMING, CyncCapability.CCT_COLOR),
        FakeLight("2", CyncCapability.RGB_COLOR),
        FakeLight("3"),
        FakeLight("bad", CyncCapability.DIMMING),
    ]
    api.get_devices = lambda: lights
    # In a thread of its own: another test may leave an event loop running here.
    out = in_thread(
        cync_batch._all(
            api,
            {
                "1": {"on": True, "brightness": 50, "color_temp": 10},
                "2": {"on": True, "rgb": (0, 0, 255)},  # no dimming: power, then colour
                "3": {"on": False},
                "bad": {"on": True, "brightness": 20},
                "gone": {"on": True},
            },
        )
    )
    assert out == {
        "1": None,
        "2": None,
        "3": None,
        "bad": "Cync refused: RuntimeError",
        "gone": "this device is no longer on the Cync account",
    }
    assert client.calls == [
        ("combo", "1", True, 50, None, None),
        ("temp", "1", 10),  # white: its own command after
        ("power", "2", True),
        ("rgb", "2", (0, 0, 255)),
        ("power", "3", False),
    ]


class Reporting(FakeLight):
    """A light whose report is what it last took (or nothing, when it drops it)."""

    def __init__(self, unique_id, drops=0):
        super().__init__(unique_id, CyncCapability.DIMMING, CyncCapability.CCT_COLOR)
        self._is_on, self._brightness, self._color_temp = False, 100, 50
        self.drops = drops


class Mesh(FakeClient):
    """Commands to a room reach its lights; a light can drop a few."""

    def __init__(self, rooms):
        super().__init__()
        self.rooms = rooms

    def lights(self, target):
        for light in self.rooms.get(target.unique_id, [target]):
            if light.drops:
                light.drops -= 1
                continue
            yield light

    async def set_combo(self, target, on, brightness, color_temp, rgb):
        """Like the bulbs: a white in the combo does not leave a colour."""
        self.calls.append(("combo", target.unique_id, on, brightness, color_temp, rgb))
        for light in self.lights(target):
            light._is_on, light._brightness = on, brightness
            if rgb:
                light._color_temp, light._rgb = 254, rgb

    async def set_color_temp(self, target, value):
        self.calls.append(("temp", target.unique_id, value))
        for light in self.rooms.get(target.unique_id, [target]):
            light._color_temp = value


def test_a_whole_room_goes_as_one_and_missed_lights_are_sent_again(monkeypatch):
    async def no_hub_wait(api):
        return None

    monkeypatch.setattr(cync_batch.cync, "ensure_hub", no_hub_wait)
    lamp, ceiling, closet = Reporting("1"), Reporting("2", drops=1), Reporting("3")
    room = type(
        "Room", (), {"unique_id": "room-9", "devices": [lamp, ceiling], "groups": []}
    )()
    home = type("Home", (), {"rooms": [room]})()
    client = Mesh({"room-9": [lamp, ceiling]})
    api = type("Api", (), {})()
    api._command_client = client
    api.get_devices = lambda: [lamp, ceiling, closet]
    api.get_homes = lambda: [home]
    warm = {"on": True, "brightness": 40, "color_temp": 5}
    out = in_thread(
        cync_batch._all(
            api, {"1": warm, "2": warm, "3": {"on": True, "brightness": 80}}
        )
    )
    assert out == {"1": None, "2": None, "3": None}
    assert client.calls == [
        ("combo", "room-9", True, 40, None, None),  # the room, at once
        ("temp", "room-9", 5),
        ("combo", "3", True, 80, None, None),
        ("combo", "2", True, 40, None, None),  # it dropped the room's: sent again
        ("temp", "2", 5),
    ]
    assert (ceiling._brightness, ceiling._color_temp) == (40, 5)


def test_what_a_report_must_show():
    light = Reporting("1")
    light._is_on, light._brightness, light._color_temp = True, 41, 6
    assert cync_batch.reported(light, {"on": True, "brightness": 40, "color_temp": 5})
    assert not cync_batch.reported(light, {"on": True, "brightness": 60})
    assert not cync_batch.reported(
        light, {"on": True, "rgb": (255, 0, 0)}
    )  # still white
    light._color_temp, light._rgb = 254, (250, 4, 2)
    assert cync_batch.reported(light, {"on": True, "rgb": (255, 0, 0)})
    assert not cync_batch.reported(light, {"on": False})
    assert cync_batch.reported(FakeLight("quiet"), {"on": True})  # reports nothing


def test_red_lights_go_back_to_white(monkeypatch):
    """Reset after a red scene: back to 2900 K, not left red."""

    async def no_hub_wait(api):
        return None

    monkeypatch.setattr(cync_batch.cync, "ensure_hub", no_hub_wait)
    lamp = Reporting("1")
    lamp._is_on, lamp._brightness, lamp._color_temp, lamp._rgb = (
        True,
        80,
        254,
        (255, 0, 0),
    )
    client = Mesh({})
    api = type("Api", (), {})()
    api._command_client = client
    api.get_devices = lambda: [lamp]
    back = {"on": True, "brightness": 80, "color_temp": cync_home.kelvin_to_cync(2900)}
    assert in_thread(cync_batch._all(api, {"1": back})) == {"1": None}
    assert lamp._color_temp == back["color_temp"]
    assert client.calls[-1] == ("temp", "1", back["color_temp"])
