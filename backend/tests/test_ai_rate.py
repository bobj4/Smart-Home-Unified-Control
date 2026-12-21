# ruff: noqa: F811 (the fixtures from test_ai_agents are arguments here)
"""AI keys' rate limit counts what agents do (REST calls, MCP tool calls),
not MCP's own messages; over it, an agent is told in words how long to wait
(an MCP tool answer, and Retry-After), not refused in a way that looks like
a broken connection."""

import json

from app import ai_access
from app.models import Device
from tests.test_ai_agents import (  # noqa: F401 (shared fixtures)
    _fresh,
    admin,
    agent,
    bearer,
    make_key,
    mcp,
    rules,
    tool,
    url,
)


def limit(admin, owner, csrf, per_minute):
    r = admin.put(
        url(owner, "/settings"),
        json={"rate_per_minute": per_minute},
        headers=csrf(admin),
    )
    assert r.status_code == 200, r.text


def test_mcp_setup_messages_do_not_use_up_actions(admin, owner, csrf, agent):
    limit(admin, owner, csrf, 2)
    token = make_key(admin, owner, csrf)["token"]
    c = agent()
    # An agent's setup, several times over: not actions.
    for _ in range(5):
        assert (
            mcp(c, token, "initialize", {"protocolVersion": "2025-03-26"}).status_code
            == 200
        )
        assert mcp(c, token, "notifications/initialized", id_=None).status_code == 202
        assert mcp(c, token, "tools/list").status_code == 200
    # Two actions fit.
    for _ in range(2):
        r = mcp(c, token, "tools/call", {"name": "list_scenes", "arguments": {}})
        assert r.status_code == 200 and not r.json()["result"]["isError"]
    # The third: a tool answer saying so, with how long to wait.
    r = mcp(c, token, "tools/call", {"name": "list_scenes", "arguments": {}}, id_=7)
    assert r.status_code == 200
    answer = r.json()
    assert answer["id"] == 7 and answer["result"]["isError"] is True
    text = answer["result"]["content"][0]["text"]
    assert text.startswith("rate limit: 2 actions a minute for this key")
    assert "nothing is wrong with the devices" in text
    assert "use their group" in text
    wait = int(r.headers["Retry-After"])
    assert 1 <= wait <= 61 and f"Try again in {wait} seconds" in text
    # Setup messages still go through.
    assert mcp(c, token, "tools/list").status_code == 200


def test_mcp_messages_have_a_limit_of_their_own(admin, owner, csrf, agent):
    limit(admin, owner, csrf, 1)
    token = make_key(admin, owner, csrf)["token"]
    c = agent()
    codes = [mcp(c, token, "tools/list").status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]  # 10 times the home's
    r = mcp(c, token, "tools/list")
    assert r.status_code == 429 and "Retry-After" in r.headers
    assert "10 messages a minute" in r.json()["detail"]
    # Not the actions': a tool call still fits.
    r = mcp(c, token, "tools/call", {"name": "list_scenes", "arguments": {}})
    assert r.status_code == 200 and not r.json()["result"]["isError"]


def test_rest_says_how_long_to_wait(admin, owner, csrf, agent):
    limit(admin, owner, csrf, 2)
    token = make_key(admin, owner, csrf)["token"]
    c = agent()
    codes = [
        c.get("/api/v1/ai/scenes", headers=bearer(token)).status_code for _ in range(2)
    ]
    assert codes == [200, 200]
    r = c.get("/api/v1/ai/scenes", headers=bearer(token))
    assert r.status_code == 429
    assert 1 <= int(r.headers["Retry-After"]) <= 61
    assert r.json()["detail"].startswith("rate limit: 2 actions a minute")


def test_waits_count_down():
    ai_access.reset()
    assert ai_access.rate_wait("k", 1) == 0
    wait = ai_access.rate_wait("k", 1)
    assert 1 <= wait <= 61
    assert ai_access.rate_ok("other", 1)  # each name its own
    ai_access.reset()


def on(db, device_id):
    db.expire_all()
    return json.loads(db.get(Device, device_id).state or "{}").get("on")


def test_several_devices_in_one_call(admin, db, owner, csrf, agent, make_device):
    """control_devices: one action for the rate limit, each device as
    control_device would do it, one refused not stopping the others."""
    limit(admin, owner, csrf, 1)
    lights = [make_device(owner.home_id, name=f"Kitchen {n}") for n in range(1, 6)]
    garage = make_device(owner.home_id, device_type="garage_door", name="Garage")
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    error, out = tool(
        c, token, "control_devices", device_ids=[*lights, garage], command="turn_on"
    )
    assert not error
    assert (out["done"], out["of"]) == (5, 6)
    assert all(on(db, d) for d in lights)
    [refused] = [r for r in out["results"] if r["status"] == "refused"]
    assert refused["device_id"] == garage  # a garage door takes no turn_on
    assert all("state" in r for r in out["results"] if r["status"] == "done")
    # That was one action: the limit (1) is used up now.
    error, text = tool(
        c, token, "control_devices", device_ids=lights, command="turn_off"
    )
    assert error and text.startswith("rate limit: 1 actions")


def test_several_devices_by_rest_and_their_rules(
    admin, db, owner, csrf, agent, make_device
):
    a = make_device(owner.home_id, name="Lamp A")
    b = make_device(owner.home_id, name="Lamp B")
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    rules(admin, owner, csrf, lights="approve")
    r = c.post(
        "/api/v1/ai/devices/command",
        json={"device_ids": [a, b, a], "command": "turn_on", "payload": {}},
        headers=bearer(token),
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["of"] == 2  # each once
    assert {x["status"] for x in out["results"]} == {"waiting_for_approval"}
    assert not on(db, a)
    # Too many, or none: refused before anything runs.
    for ids in ([], [a] * 51):
        r = c.post(
            "/api/v1/ai/devices/command",
            json={"device_ids": ids, "command": "turn_on"},
            headers=bearer(token),
        )
        assert r.status_code == 422
    error, text = tool(
        c, token, "control_devices", device_ids="not a list", command="turn_on"
    )
    assert error


def test_the_instructions_ask_for_few_calls(admin, owner, csrf, agent):
    token = make_key(admin, owner, csrf)["token"]
    c = agent()
    text = mcp(c, token, "initialize", {"protocolVersion": "2025-03-26"}).json()[
        "result"
    ]["instructions"]
    for words in (
        "Call get_home once",
        "control_devices for any list",
        "do not read it again",
        "try again in N seconds",
    ):
        assert words in text
