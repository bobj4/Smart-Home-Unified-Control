# ruff: noqa: F811 (the fixtures from test_ai_agents are arguments here)
"""AI agents and device groups: they see them (MCP list_groups, REST
/groups, and in get_home), and control them under the strictest rule among
the group's devices, as for scenes."""

import json

from app.models import Device, DeviceGroup
from tests.test_ai_agents import (  # noqa: F401 (shared fixtures)
    _fresh,
    admin,
    agent,
    bearer,
    make_key,
    rules,
    tool,
    url,
)


def group_of(db, owner, name, *device_ids):
    group = DeviceGroup(
        home_id=owner.home_id, name=name, device_ids=json.dumps(device_ids)
    )
    db.add(group)
    db.commit()
    return group.id


def on(db, device_id):
    db.expire_all()
    return json.loads(db.get(Device, device_id).state or "{}").get("on")


def test_agents_see_groups(admin, db, owner, csrf, agent, make_device):
    a = make_device(owner.home_id, name="Ceiling 1")
    b = make_device(owner.home_id, name="Ceiling 2")
    group = group_of(db, owner, "Ceiling lights", a, b)
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    error, listed = tool(c, token, "list_groups")
    assert not error
    [seen] = listed["groups"]
    assert seen["id"] == group and seen["name"] == "Ceiling lights"
    assert [d["name"] for d in seen["devices"]] == ["Ceiling 1", "Ceiling 2"]
    assert set(seen["commands"]) == {
        "turn_on",
        "turn_off",
        "set_brightness",
        "set_color_temp",
        "set_color",
    }
    assert seen["commands"]["turn_off"]["control"] == "allow"
    # Each command as for a device: in words, an example, and the call.
    assert seen["commands"]["set_brightness"] == {
        "payload": '{"brightness": 1-100}',
        "example": {"brightness": 50},
        "control": "allow",
        "call": {
            "group_id": group,
            "command": "set_brightness",
            "payload": {"brightness": 50},
        },
    }
    home = c.get("/api/v1/ai/home", headers=bearer(token)).json()
    assert [g["name"] for g in home["groups"]] == ["Ceiling lights"]
    assert c.get("/api/v1/ai/groups", headers=bearer(token)).json()[0]["id"] == group
    one = c.get(f"/api/v1/ai/groups/{group}", headers=bearer(token))
    assert one.status_code == 200 and one.json()["name"] == "Ceiling lights"
    tools = c.post(
        "/api/v1/ai/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers=bearer(token),
    ).json()["result"]["tools"]
    assert {"list_groups", "control_group"} <= {t["name"] for t in tools}


def test_agents_control_a_group(admin, db, owner, csrf, agent, make_device):
    a = make_device(owner.home_id, name="Ceiling 1")
    b = make_device(owner.home_id, name="Ceiling 2")
    kettle = make_device(owner.home_id, device_type="plug", name="Kettle")
    group = group_of(db, owner, "Kitchen", a, b, kettle)
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    error, done = tool(c, token, "control_group", group_id=group, command="turn_on")
    assert not error and done["status"] == "done", done
    assert on(db, a) and on(db, b) and on(db, kettle)
    # REST too; brightness goes only to the lights (a plug does not take it).
    r = c.post(
        f"/api/v1/ai/groups/{group}/command",
        json={"command": "set_brightness", "payload": {"brightness": 30}},
        headers=bearer(token),
    )
    assert r.status_code == 200 and r.json()["status"] == "done", r.text
    assert [x["device"] for x in r.json()["results"]] == ["Ceiling 1", "Ceiling 2"]
    db.expire_all()
    assert json.loads(db.get(Device, a).state)["brightness"] == 30
    # Not a group command; a bad payload is refused before anything runs.
    error, text = tool(c, token, "control_group", group_id=group, command="announce")
    assert error and "groups take" in text
    r = c.post(
        f"/api/v1/ai/groups/{group}/command",
        json={"command": "set_brightness", "payload": {"brightness": 500}},
        headers=bearer(token),
    )
    assert r.status_code == 422


def test_group_rules_are_the_strictest_of_its_devices(
    admin, db, owner, csrf, agent, make_device
):
    a = make_device(owner.home_id, name="Ceiling 1")
    b = make_device(owner.home_id, name="Ceiling 2")
    group = group_of(db, owner, "Ceiling lights", a, b)
    # A read-only key: no commands, and refused.
    reader = make_key(admin, owner, csrf)["token"]
    c = agent()
    error, listed = tool(c, reader, "list_groups")
    assert listed["groups"][0]["commands"] == {}
    error, text = tool(c, reader, "control_group", group_id=group, command="turn_on")
    assert error and "only read" in text
    # Lights wait for approval: so does the group, and approving runs it.
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    rules(admin, owner, csrf, lights="approve")
    error, asked = tool(c, token, "control_group", group_id=group, command="turn_on")
    assert asked["status"] == "waiting_for_approval"
    assert asked["summary"] == "turn on the group Ceiling lights"
    assert not on(db, a)
    r = admin.post(
        url(owner, f"/approvals/{asked['approval_id']}"),
        json={"approve": True},
        headers=csrf(admin),
    )
    assert r.status_code == 200 and r.json()["status"] == "done", r.text
    assert on(db, a) and on(db, b)
    # Operators decide them, as for one device.
    from app.ai_requests import may_decide

    assert may_decide("operator", "group") and not may_decide("member", "group")
    # Lights never: the group never.
    rules(admin, owner, csrf, lights="never")
    error, text = tool(c, token, "control_group", group_id=group, command="turn_off")
    assert error and "may not" in text


def test_a_key_for_some_devices(admin, db, owner, csrf, agent, make_device):
    a = make_device(owner.home_id, name="Ceiling 1")
    b = make_device(owner.home_id, name="Ceiling 2")
    other = make_device(owner.home_id, name="Porch")
    group = group_of(db, owner, "Ceiling lights", a, b)
    lone = group_of(db, owner, "Porch only", other)
    token = make_key(admin, owner, csrf, can_control=True, devices=[a])["token"]
    c = agent()
    error, listed = tool(c, token, "list_groups")
    # It sees the group with its one device in it, not the other group.
    [seen] = listed["groups"]
    assert seen["id"] == group and [d["name"] for d in seen["devices"]] == ["Ceiling 1"]
    # Controlling it would change a device the key may not: never.
    assert seen["commands"] == {}
    error, text = tool(c, token, "control_group", group_id=group, command="turn_on")
    assert error and "may not" in text
    assert not on(db, b)
    error, text = tool(c, token, "control_group", group_id=lone, command="turn_on")
    assert error and "no such group" in text


def test_every_example_works_as_sent(admin, db, owner, csrf, agent, make_device):
    """For agents that copy: each command's example, and each group call,
    sent as it is, is done (devices and groups alike, plugs too)."""
    lamp = make_device(owner.home_id, name="Lamp")
    plug = make_device(owner.home_id, device_type="plug", name="Fan")
    lights = group_of(db, owner, "Lights", lamp)
    plugs = group_of(db, owner, "Plugs", plug)
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    error, listed = tool(c, token, "list_devices")
    for device in listed["devices"]:
        for command, about in device["commands"].items():
            assert isinstance(about["payload"], str)  # in words, always
            assert isinstance(about["example"], dict)
            error, done = tool(
                c,
                token,
                "control_device",
                device_id=device["id"],
                command=command,
                payload=about["example"],
            )
            assert not error and done["status"] == "done", (command, done)
    error, listed = tool(c, token, "list_groups")
    by_name = {g["name"]: g for g in listed["groups"]}
    assert set(by_name["Plugs"]["commands"]) == {"turn_on", "turn_off"}
    assert by_name["Plugs"]["commands"]["turn_on"]["payload"] == "{}"  # as lights'
    assert by_name["Plugs"]["commands"]["turn_on"]["example"] == {}
    for group in listed["groups"]:
        for command, about in group["commands"].items():
            assert about["call"]["group_id"] in (lights, plugs)
            error, done = tool(c, token, "control_group", **about["call"])
            assert not error and done["status"] == "done", (command, done)


def test_examples_from_the_devices_own_state():
    from app.ai_commands import COMMANDS, example

    # A thermostat's set point and modes are its own (its unit, its modes).
    state = {"heat_setpoint": 21.5, "cool_setpoint": 24, "modes": ["heat", "off"]}
    assert example("thermostat", "set_temperature", state) == {"temperature": 21.5}
    assert example("thermostat", "set_cool_temperature", state) == {"temperature": 24}
    assert example("thermostat", "set_mode", state) == {"mode": "heat"}
    assert example("water_heater", "set_temperature", {"set_point": 120}) == {
        "temperature": 120
    }
    # Every command has one (a dict), even with nothing in the state.
    for device_type, commands in COMMANDS.items():
        for command in commands:
            assert isinstance(example(device_type, command, {}), dict)
    # Examples are copies: changing one changes nothing else.
    example("light", "set_brightness", {})["brightness"] = 1
    assert example("light", "set_brightness", {}) == {"brightness": 50}
