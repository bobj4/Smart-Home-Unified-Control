"""Home AI: API keys for AI agents (MCP and REST), each request checked
(the key, where from, signed requests, rate), what the key and the home's
rules allow, requests that wait for an admin's approval, and Settings > AI
Agents (shown only while the integration is on)."""

import base64
import hashlib
import json
import secrets
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from app import ai_access, alerts, features
from app.models import AiKey, AuditEvent, Device, Scene
from tests import test_ui as _ui
from tests.conftest import BASE_URL

HOME = "192.168.1.20"


@pytest.fixture(autouse=True)
def _fresh():
    ai_access.reset()
    yield
    ai_access.reset()


@pytest.fixture
def agent(app):
    """An agent's client (no cookies) at an address."""
    made = []

    def _make(address=HOME):
        c = TestClient(app, base_url=BASE_URL, client=(address, 5000))
        made.append(c)
        return c

    yield _make
    for c in made:
        c.close()


@pytest.fixture
def admin(client, db, owner, login):
    features.set_integration(db, owner.home_id, "home_ai", True, None, None)
    assert login(client, owner).status_code == 200
    return client


def url(owner, suffix=""):
    return f"/api/v1/homes/{owner.home_id}/ai{suffix}"


def make_key(admin, owner, csrf, **body):
    r = admin.post(
        url(owner, "/keys"), json={"name": "Agent", **body}, headers=csrf(admin)
    )
    assert r.status_code == 201, r.text
    return r.json()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def rules(admin, owner, csrf, **changes):
    r = admin.put(url(owner, "/settings"), json={"rules": changes}, headers=csrf(admin))
    assert r.status_code == 200, r.text


def mcp(c, token, method, params=None, id_=1, headers=None):
    message = {"jsonrpc": "2.0", "method": method}
    if id_ is not None:
        message["id"] = id_
    if params is not None:
        message["params"] = params
    return c.post(
        "/api/v1/ai/mcp", json=message, headers={**bearer(token), **(headers or {})}
    )


def tool(c, token, name, **arguments):
    r = mcp(c, token, "tools/call", {"name": name, "arguments": arguments})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    text = result["content"][0]["text"]
    return result["isError"], (text if result["isError"] else json.loads(text))


# ------------------------------------------------------------ keys


def test_keys_made_shown_once_and_kept_hashed(
    admin, db, owner, csrf, make_user, new_client, login
):
    h = owner.home_id
    features.set_integration(db, h, "home_ai", False, None, None)
    r = admin.post(url(owner, "/keys"), json={"name": "x"}, headers=csrf(admin))
    assert r.status_code == 409  # the integration is off
    features.set_integration(db, h, "home_ai", True, None, None)
    made = make_key(admin, owner, csrf, name="  Claude   at home ")
    token = made["token"]
    assert ai_access.TOKEN.match(token)
    assert made["private_key"] is None
    key = made["key"]
    assert key["name"] == "Claude at home" and key["shown"].endswith("_…")
    assert key["networks"] == ["home"] and key["can_control"] is False
    row = db.get(AiKey, key["id"])
    assert (
        row.secret_hash == hashlib.sha256(token.split("_", 2)[2].encode()).hexdigest()
    )
    assert token not in json.dumps(admin.get(url(owner)).json())
    # Operators see the requests only; members nothing.
    operator = make_user(h, role="operator")
    other = new_client()
    assert login(other, operator).status_code == 200
    seen = other.get(url(owner)).json()
    assert seen["admin"] is False and "keys" not in seen and "settings" not in seen
    assert (
        other.post(
            url(owner, "/keys"), json={"name": "x"}, headers=csrf(other)
        ).status_code
        == 403
    )
    member = make_user(h, role="member")
    third = new_client()
    assert login(third, member).status_code == 200
    assert third.get(url(owner)).status_code == 403
    # Bad addresses and keys are refused.
    for bad in (
        {"networks": ["nowhere"]},
        {"networks": []},
        {"signed": True, "public_key": "abc"},
    ):
        r = admin.post(
            url(owner, "/keys"), json={"name": "x", **bad}, headers=csrf(admin)
        )
        assert r.status_code == 422, bad
    assert db.query(AuditEvent).filter_by(event_type="ai_key_created").count() == 1


def test_requests_need_a_good_key(admin, owner, csrf, agent, make_device, monkeypatch):
    make_device(owner.home_id, name="Lamp")
    token = make_key(admin, owner, csrf)["token"]
    c = agent()
    assert c.get("/api/v1/ai/home").status_code == 401
    assert c.get("/api/v1/ai/home", headers=bearer("shk_abc")).status_code == 401
    wrong = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    r = c.get("/api/v1/ai/home", headers=bearer(wrong))
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    r = c.get("/api/v1/ai/home", headers={"X-API-Key": token})
    assert r.status_code == 200, r.text
    home = r.json()
    assert [d["name"] for d in home["devices"]] == ["Lamp"]
    assert home["devices"][0]["control"] == "read only"
    assert home["devices"][0]["commands"] == {}
    # A login cookie is no key.
    assert admin.get("/api/v1/ai/home").status_code == 401
    # Guessing: refused for a while.
    monkeypatch.setattr(ai_access, "MAX_FAILURES", 3)
    for _ in range(3):
        c.get("/api/v1/ai/home", headers=bearer(wrong))
    assert c.get("/api/v1/ai/home", headers=bearer(token)).status_code == 429


def test_where_from_expiry_and_integration(admin, db, owner, csrf, agent):
    h = owner.home_id
    home_only = make_key(admin, owner, csrf)["token"]
    listed = make_key(admin, owner, csrf, networks=["203.0.113.0/24"])["token"]
    anywhere = make_key(admin, owner, csrf, networks=["any"])["token"]
    outside = agent("8.8.8.8")
    assert outside.get("/api/v1/ai/home", headers=bearer(home_only)).status_code == 403
    assert outside.get("/api/v1/ai/home", headers=bearer(anywhere)).status_code == 200
    assert (
        agent("203.0.113.9").get("/api/v1/ai/home", headers=bearer(listed)).status_code
        == 200
    )
    assert agent(HOME).get("/api/v1/ai/home", headers=bearer(listed)).status_code == 403
    assert db.query(AuditEvent).filter_by(event_type="ai_denied").count() == 2
    # Expired.
    made = make_key(admin, owner, csrf, expires_days=1)
    row = db.get(AiKey, made["key"]["id"])
    row.expires_at = row.created_at.replace(year=2000)
    db.commit()
    assert (
        agent().get("/api/v1/ai/home", headers=bearer(made["token"])).status_code == 401
    )
    # Changed to anywhere: works from outside.
    r = admin.put(
        url(owner, f"/keys/{made['key']['id']}"),
        json={"networks": ["any"], "expires_days": 0},
        headers=csrf(admin),
    )
    assert r.status_code == 200 and r.json()["expires_at"] is None
    assert (
        outside.get("/api/v1/ai/home", headers=bearer(made["token"])).status_code == 200
    )
    # REST closed, MCP closed, the integration off.
    admin.put(url(owner, "/settings"), json={"rest": False}, headers=csrf(admin))
    assert agent().get("/api/v1/ai/home", headers=bearer(home_only)).status_code == 403
    assert mcp(agent(), home_only, "ping").status_code == 200
    admin.put(
        url(owner, "/settings"), json={"mcp": False, "rest": True}, headers=csrf(admin)
    )
    assert mcp(agent(), home_only, "ping").status_code == 403
    features.set_integration(db, h, "home_ai", False, None, None)
    assert agent().get("/api/v1/ai/home", headers=bearer(home_only)).status_code == 403
    # Deleted: gone at once.
    features.set_integration(db, h, "home_ai", True, None, None)
    r = admin.delete(url(owner, f"/keys/{made['key']['id']}"), headers=csrf(admin))
    assert r.status_code == 200
    assert (
        outside.get("/api/v1/ai/home", headers=bearer(made["token"])).status_code == 401
    )


def test_rate_limit(admin, owner, csrf, agent):
    admin.put(url(owner, "/settings"), json={"rate_per_minute": 2}, headers=csrf(admin))
    token = make_key(admin, owner, csrf)["token"]
    c = agent()
    assert [
        c.get("/api/v1/ai/scenes", headers=bearer(token)).status_code for _ in range(3)
    ] == [200, 200, 429]


def _sign(private_pem, method, path, body=b"", timestamp=None, nonce=None):
    key = serialization.load_pem_private_key(private_pem.encode(), password=None)
    timestamp = str(timestamp or int(time.time()))
    nonce = nonce or secrets.token_hex(16)
    text = ai_access.signed_text(method, path, timestamp, nonce, body)
    return {
        "X-Signature-Timestamp": timestamp,
        "X-Signature-Nonce": nonce,
        "X-Signature": base64.b64encode(key.sign(text)).decode(),
    }


def test_signed_requests(admin, owner, csrf, agent, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    made = make_key(admin, owner, csrf, signed=True, can_control=True)
    token, private = made["token"], made["private_key"]
    assert private.startswith("-----BEGIN PRIVATE KEY-----") and made["key"]["signed"]
    c = agent()
    assert (
        c.get("/api/v1/ai/home", headers=bearer(token)).status_code == 401
    )  # unsigned
    signed = _sign(private, "GET", "/api/v1/ai/home")
    assert (
        c.get("/api/v1/ai/home", headers={**bearer(token), **signed}).status_code == 200
    )
    # The same nonce again: refused (a replay).
    assert (
        c.get("/api/v1/ai/home", headers={**bearer(token), **signed}).status_code == 401
    )
    old = _sign(private, "GET", "/api/v1/ai/home", timestamp=int(time.time()) - 3600)
    assert c.get("/api/v1/ai/home", headers={**bearer(token), **old}).status_code == 401
    # The body is signed: changing it breaks the signature.
    path = f"/api/v1/ai/devices/{lamp}/command"
    body = json.dumps({"command": "turn_on"}).encode()
    headers = {
        **bearer(token),
        **_sign(private, "POST", path, body),
        "Content-Type": "application/json",
    }
    r = c.post(
        path, content=json.dumps({"command": "turn_off"}).encode(), headers=headers
    )
    assert r.status_code == 401
    headers = {
        **bearer(token),
        **_sign(private, "POST", path, body),
        "Content-Type": "application/json",
    }
    r = c.post(path, content=body, headers=headers)
    assert r.status_code == 200, r.text
    # Their own public key (PEM): the private key never comes here.
    own = Ed25519PrivateKey.generate()
    pem = (
        own.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    made = make_key(admin, owner, csrf, signed=True, public_key=pem)
    assert made["private_key"] is None and made["key"]["signed"]
    own_pem = own.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    r = c.get(
        "/api/v1/ai/home",
        headers={**bearer(made["token"]), **_sign(own_pem, "GET", "/api/v1/ai/home")},
    )
    assert r.status_code == 200


# ------------------------------------------------------------ what it may do


def test_control_rules_and_device_lists(admin, db, owner, csrf, agent, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    tv = make_device(owner.home_id, device_type="tv", name="TV")
    make_device(owner.home_id, device_type="camera", name="Porch camera")
    c = agent()
    reader = make_key(admin, owner, csrf)["token"]
    r = c.post(
        f"/api/v1/ai/devices/{lamp}/command",
        json={"command": "turn_on"},
        headers=bearer(reader),
    )
    assert r.status_code == 403 and "only read" in r.text
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    shown = c.get("/api/v1/ai/devices", headers=bearer(token)).json()
    assert [d["name"] for d in shown] == ["Lamp", "TV"]  # never cameras
    assert shown[0]["control"] == "allow" and "set_brightness" in shown[0]["commands"]
    r = c.post(
        f"/api/v1/ai/devices/{lamp}/command",
        json={"command": "set_brightness", "payload": {"brightness": 40}},
        headers=bearer(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "done" and r.json()["state"]["brightness"] == 40
    db.expire_all()
    assert json.loads(db.get(Device, lamp).state)["brightness"] == 40
    event = db.query(AuditEvent).filter_by(event_type="device_command").one()
    assert json.loads(event.details)["via"] == "AI agent: Agent"
    # A bad command is refused before anything.
    r = c.post(
        f"/api/v1/ai/devices/{lamp}/command",
        json={"command": "set_brightness", "payload": {"brightness": 400}},
        headers=bearer(token),
    )
    assert r.status_code == 422
    # Never.
    rules(admin, owner, csrf, media="never")
    r = c.post(
        f"/api/v1/ai/devices/{tv}/command",
        json={"command": "turn_on"},
        headers=bearer(token),
    )
    assert r.status_code == 403 and "may not turn on (tvs and speakers)" in r.text
    # A key for some devices sees only those.
    only = make_key(admin, owner, csrf, can_control=True, devices=[lamp])["token"]
    assert [
        d["name"] for d in c.get("/api/v1/ai/devices", headers=bearer(only)).json()
    ] == ["Lamp"]
    assert c.get(f"/api/v1/ai/devices/{tv}", headers=bearer(only)).status_code == 404
    r = admin.post(
        url(owner, "/keys"),
        json={"name": "x", "devices": ["nope"]},
        headers=csrf(admin),
    )
    assert r.status_code == 422


def test_approval_asked_approved_and_denied(
    admin, db, owner, csrf, agent, make_device, monkeypatch
):
    garage = make_device(owner.home_id, device_type="garage_door", name="Garage")
    sent = []
    real = alerts.deliver

    def noting(db_, home, kind, title, text, tag, keep=True):
        sent.append((kind, title))
        return real(db_, home, kind, title, text, tag, keep)

    monkeypatch.setattr(alerts, "deliver", noting)
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    r = c.post(
        f"/api/v1/ai/devices/{garage}/command",
        json={"command": "open"},
        headers=bearer(token),
    )
    assert r.status_code == 200, r.text
    asked = r.json()
    assert (
        asked["status"] == "waiting_for_approval" and asked["summary"] == "open Garage"
    )
    assert sent == [("ai", "AI agent asks: open Garage")]
    db.expire_all()
    assert (
        json.loads(db.get(Device, garage).state or "{}").get("door") != "open"
    )  # not yet
    waiting = admin.get(url(owner)).json()["requests"]["pending"]
    assert [(a["status"], a["can_decide"]) for a in waiting] == [
        ("waiting_for_approval", True)
    ]
    r = admin.post(
        url(owner, f"/approvals/{asked['approval_id']}"),
        json={"approve": True},
        headers=csrf(admin),
    )
    assert r.status_code == 200 and r.json()["status"] == "done"
    db.expire_all()
    assert json.loads(db.get(Device, garage).state)["door"] == "open"
    checked = c.get(
        f"/api/v1/ai/approvals/{asked['approval_id']}", headers=bearer(token)
    ).json()
    assert checked["status"] == "done" and checked["result"]["state"]["door"] == "open"
    r = admin.post(
        url(owner, f"/approvals/{asked['approval_id']}"),
        json={"approve": True},
        headers=csrf(admin),
    )
    assert r.status_code == 409  # done already
    # Denied; and one that expires.
    second = c.post(
        f"/api/v1/ai/devices/{garage}/command",
        json={"command": "close"},
        headers=bearer(token),
    ).json()
    admin.post(
        url(owner, f"/approvals/{second['approval_id']}"),
        json={"approve": False},
        headers=csrf(admin),
    )
    assert (
        c.get(
            f"/api/v1/ai/approvals/{second['approval_id']}", headers=bearer(token)
        ).json()["status"]
        == "denied"
    )
    third = c.put("/api/v1/ai/away", json={"on": True}, headers=bearer(token)).json()
    assert third["status"] == "waiting_for_approval"
    from app.models import AiApproval

    row = db.get(AiApproval, third["approval_id"])
    row.expires_at = row.created_at.replace(year=2000)
    db.commit()
    assert (
        c.get(
            f"/api/v1/ai/approvals/{third['approval_id']}", headers=bearer(token)
        ).json()["status"]
        == "expired"
    )
    # Another key cannot look at it.
    other = make_key(admin, owner, csrf)["token"]
    assert (
        c.get(
            f"/api/v1/ai/approvals/{third['approval_id']}", headers=bearer(other)
        ).status_code
        == 404
    )


def test_scenes_ask_as_strictly_as_their_devices(
    admin, db, owner, csrf, agent, make_device
):
    lamp = make_device(owner.home_id, name="Lamp")
    garage = make_device(owner.home_id, device_type="garage_door", name="Garage")
    lights = Scene(
        home_id=owner.home_id,
        name="Lights",
        steps=json.dumps(
            [{"kind": "device", "id": lamp, "command": "turn_on", "payload": {}}]
        ),
    )
    doors = Scene(
        home_id=owner.home_id,
        name="Doors",
        steps=json.dumps(
            [{"kind": "device", "id": garage, "command": "open", "payload": {}}]
        ),
    )
    db.add_all([lights, doors])
    db.commit()
    rules(admin, owner, csrf, scenes="allow")
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    listed = {
        s["name"]: s["control"]
        for s in c.get("/api/v1/ai/scenes", headers=bearer(token)).json()
    }
    assert listed == {"Doors": "approve", "Lights": "allow"}
    r = c.post(f"/api/v1/ai/scenes/{lights.id}/run", headers=bearer(token))
    assert r.status_code == 200 and r.json()["status"] == "done"
    r = c.post(f"/api/v1/ai/scenes/{doors.id}/run", headers=bearer(token))
    assert r.json()["status"] == "waiting_for_approval"
    rules(admin, owner, csrf, garage="never")
    assert (
        c.post(f"/api/v1/ai/scenes/{doors.id}/run", headers=bearer(token)).status_code
        == 403
    )
    only_lamp = make_key(admin, owner, csrf, can_control=True, devices=[lamp])["token"]
    rules(admin, owner, csrf, garage="allow")
    assert (
        c.post(
            f"/api/v1/ai/scenes/{doors.id}/run", headers=bearer(only_lamp)
        ).status_code
        == 403
    )


# ------------------------------------------------------------ MCP


def test_mcp(admin, db, owner, csrf, agent, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    garage = make_device(owner.home_id, device_type="garage_door", name="Garage")
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    r = mcp(
        c,
        token,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    )
    assert r.status_code == 200
    result = r.json()["result"]
    assert (
        result["protocolVersion"] == "2025-06-18" and "tools" in result["capabilities"]
    )
    assert mcp(c, token, "notifications/initialized", id_=None).status_code == 202
    names = [t["name"] for t in mcp(c, token, "tools/list").json()["result"]["tools"]]
    assert names == [
        "get_home",
        "list_devices",
        "get_device",
        "control_device",
        "control_devices",
        "list_groups",
        "control_group",
        "list_scenes",
        "run_scene",
        "set_away_mode",
        "list_cameras",
        "list_camera_events",
        "get_event_snapshot",
        "invite_guest",
        "check_approval",
    ]
    error, home = tool(c, token, "get_home")
    assert not error and {d["name"] for d in home["devices"]} == {"Lamp", "Garage"}
    error, done = tool(c, token, "control_device", device_id=lamp, command="turn_on")
    assert not error and done["status"] == "done"
    error, asked = tool(c, token, "control_device", device_id=garage, command="open")
    assert asked["status"] == "waiting_for_approval"
    error, checked = tool(c, token, "check_approval", approval_id=asked["approval_id"])
    assert checked["status"] == "waiting_for_approval"
    error, text = tool(c, token, "control_device", device_id=lamp, command="fly")
    assert error and "Refused (422)" in text
    error, text = tool(c, token, "get_device", device_id=lamp, extra="x")
    assert error and "unknown ['extra']" in text
    assert mcp(c, token, "resources/list").json()["error"]["code"] == -32601
    assert c.get("/api/v1/ai/mcp", headers=bearer(token)).status_code == 405
    batch = c.post(
        "/api/v1/ai/mcp",
        json=[
            {"jsonrpc": "2.0", "id": 1, "method": "ping"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        ],
        headers=bearer(token),
    )
    assert [a["id"] for a in batch.json()] == [1, 2]
    # A web page elsewhere: refused.
    assert (
        mcp(c, token, "ping", headers={"Origin": "https://evil.example"}).status_code
        == 403
    )
    assert mcp(c, "nope", "ping").status_code == 401


# ------------------------------------------------------------ the page


def test_ui_ai_agents_tab(open_page, app, db, owner, make_device):
    garage = make_device(owner.home_id, device_type="garage_door", name="Garage")
    page = open_page()
    _ui.ui_login(page, owner)
    page.get_by_test_id("nav-settings").click()
    menu = page.get_by_test_id("settings-menu")
    expect(menu.get_by_test_id("settings-nav-account")).to_be_visible()
    expect(menu.get_by_test_id("settings-nav-ai")).to_have_count(0)  # integration off
    features.set_integration(db, owner.home_id, "home_ai", True, None, None)
    page.reload()
    page.goto("/#/settings/ai")
    tab = page.get_by_test_id("settings-ai")
    expect(tab.get_by_test_id("ai-mcp-url")).to_contain_text("/api/v1/ai/mcp")
    # Rules.
    tab.get_by_test_id("ai-rule-lights").select_option("approve")
    tab.get_by_test_id("ai-rules-save").click()
    expect(page.get_by_test_id("status")).to_contain_text("AI rules saved")
    # A key: shown once.
    form = tab.get_by_test_id("ai-key-form")
    form.get_by_test_id("ai-key-name").fill("Claude")
    form.get_by_test_id("ai-key-access").select_option("control")
    form.get_by_test_id("ai-key-create").click()
    token = tab.get_by_test_id("ai-key-token").inner_text().strip()
    assert ai_access.TOKEN.match(token)
    tab.get_by_test_id("ai-key-done").click()
    expect(tab.get_by_test_id("ai-key")).to_contain_text("read and control")
    # An agent asks to open the garage: approved here.
    with TestClient(app, base_url=BASE_URL, client=(HOME, 5000)) as c:
        r = c.post(
            f"/api/v1/ai/devices/{garage}/command",
            json={"command": "open"},
            headers=bearer(token),
        )
        assert r.json()["status"] == "waiting_for_approval"
    page.reload()
    approval = page.get_by_test_id("ai-approval")
    expect(approval).to_contain_text("Claude asks to open Garage")
    approval.get_by_test_id("ai-approve").click()
    expect(page.get_by_test_id("status")).to_contain_text("Approved: open Garage")
    expect(page.get_by_test_id("ai-none-waiting")).to_be_visible()
    expect(page.get_by_test_id("ai-activity")).to_contain_text("Decided")
    db.expire_all()
    assert json.loads(db.get(Device, garage).state)["door"] == "open"
