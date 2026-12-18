# ruff: noqa: F811 (fixtures shared with test_ai_agents and test_frigate)
"""AI agents' requests: rules for each command (Permissions), deciding from
the bell or Settings > AI Agents > Requests (operators and admins, each
only what they could do), everything checked again on approval and taken
once only, at most 10 waiting per key, camera events and snapshots, and
guest invites whose code only the approving admin sees."""

import json

import pytest
from playwright.sync_api import expect

from app import ai_access, ai_requests, features
from app.models import AiApproval, AiKey, AuditEvent, Device, Enrollment, Scene
from tests import test_ui as _ui
from tests.test_ai_agents import HOME, admin, agent, bearer, make_key, rules, url  # noqa: F401
from tests.test_frigate import EVENTS, PNG, frigate_fake, save, secrets_key, turn_on  # noqa: F401


@pytest.fixture(autouse=True)
def _fresh():
    ai_access.reset()
    yield
    ai_access.reset()


def settings(admin, owner, csrf, **body):
    r = admin.put(url(owner, "/settings"), json=body, headers=csrf(admin))
    assert r.status_code == 200, r.text
    return r.json()


def command(c, token, device, name, **payload):
    return c.post(
        f"/api/v1/ai/devices/{device}/command",
        json={"command": name, "payload": payload},
        headers=bearer(token),
    )


def decide(client, owner, csrf, approval_id, approve=True):
    return client.post(
        url(owner, f"/approvals/{approval_id}"),
        json={"approve": approve},
        headers=csrf(client),
    )


def state(db, device_id):
    db.expire_all()
    return json.loads(db.get(Device, device_id).state or "{}")


# ------------------------------------------------------------ Permissions


def test_each_command_its_own_rule(admin, db, owner, csrf, agent, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    settings(
        admin,
        owner,
        csrf,
        command_rules={"light.set_brightness": "approve", "light.set_color": "never"},
    )
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    shown = c.get(f"/api/v1/ai/devices/{lamp}", headers=bearer(token)).json()
    assert shown["commands"]["turn_on"]["control"] == "allow"
    assert shown["commands"]["set_brightness"]["control"] == "approve"
    assert "set_color" not in shown["commands"]
    assert command(c, token, lamp, "turn_on").json()["status"] == "done"
    asked = command(c, token, lamp, "set_brightness", brightness=30).json()
    assert asked["status"] == "waiting_for_approval"
    assert asked["summary"] == "set brightness Lamp (brightness 30)"  # built here
    assert state(db, lamp)["brightness"] != 30
    r = command(c, token, lamp, "set_color", color="#ff0000")
    assert r.status_code == 403 and "set color" in r.text
    for bad in ({"light.fly": "allow"}, {"light.turn_on": "maybe"}, {"x": "allow"}):
        r = admin.put(
            url(owner, "/settings"), json={"command_rules": bad}, headers=csrf(admin)
        )
        assert r.status_code == 422, bad
    # Cameras: seen or not; invites: asked first or never.
    r = admin.put(
        url(owner, "/settings"),
        json={"rules": {"cameras": "approve"}},
        headers=csrf(admin),
    )
    assert r.status_code == 422
    r = admin.put(
        url(owner, "/settings"),
        json={"rules": {"guests": "allow"}},
        headers=csrf(admin),
    )
    assert r.status_code == 422


def test_scenes_follow_the_command_rules(admin, db, owner, csrf, agent, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    dim = Scene(
        home_id=owner.home_id,
        name="Dim",
        steps=json.dumps(
            [
                {
                    "kind": "device",
                    "id": lamp,
                    "command": "set_brightness",
                    "payload": {"brightness": 10},
                }
            ]
        ),
    )
    db.add(dim)
    db.commit()
    settings(
        admin,
        owner,
        csrf,
        rules={"scenes": "allow"},
        command_rules={"light.set_brightness": "approve"},
    )
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    listed = agent().get("/api/v1/ai/scenes", headers=bearer(token)).json()
    assert listed == [{"id": dim.id, "name": "Dim", "control": "approve"}]


# ------------------------------------------------------------ deciding


def test_approving_checks_again_and_runs_once(
    admin, db, owner, csrf, agent, make_device
):
    lamp = make_device(owner.home_id, name="Lamp")
    tv = make_device(owner.home_id, device_type="tv", name="TV")
    settings(admin, owner, csrf, rules={"lights": "approve", "media": "approve"})
    made = make_key(admin, owner, csrf, can_control=True)
    token = made["token"]
    c = agent()
    first = command(c, token, lamp, "turn_on").json()["approval_id"]
    assert decide(admin, owner, csrf, first).json()["status"] == "done"
    assert state(db, lamp)["on"] is True
    r = decide(admin, owner, csrf, first)
    assert r.status_code == 409 and "done already" in r.text
    assert db.query(AuditEvent).filter_by(event_type="ai_action").count() == 1
    # The rule turned to Never meanwhile: fails, nothing changes.
    second = command(c, token, lamp, "turn_off").json()["approval_id"]
    settings(admin, owner, csrf, rules={"lights": "never"})
    out = decide(admin, owner, csrf, second).json()
    assert out["status"] == "failed" and "rules no longer" in out["result"]["reason"]
    assert state(db, lamp)["on"] is True
    # The key lost the device meanwhile.
    third = command(c, token, tv, "turn_on").json()["approval_id"]
    r = admin.put(
        url(owner, f"/keys/{made['key']['id']}"),
        json={"devices": [lamp]},
        headers=csrf(admin),
    )
    assert r.status_code == 200
    out = decide(admin, owner, csrf, third).json()
    assert (
        out["status"] == "failed"
        and "no longer use this device" in out["result"]["reason"]
    )
    # The key was deleted meanwhile.
    r = admin.put(
        url(owner, f"/keys/{made['key']['id']}"),
        json={"all_devices": True},
        headers=csrf(admin),
    )
    fourth = command(c, token, tv, "turn_on").json()["approval_id"]
    admin.delete(url(owner, f"/keys/{made['key']['id']}"), headers=csrf(admin))
    out = decide(admin, owner, csrf, fourth).json()
    assert out["status"] == "failed" and "key was deleted" in out["result"]["reason"]
    assert json.loads(db.get(Device, tv).state or "{}").get("on") is not True
    # Denied: nothing changes.
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    fifth = command(c, token, tv, "turn_on").json()["approval_id"]
    assert decide(admin, owner, csrf, fifth, approve=False).json()["status"] == "denied"
    assert decide(admin, owner, csrf, fifth).status_code == 409


def test_expired_requests(admin, db, owner, csrf, agent, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    settings(admin, owner, csrf, rules={"lights": "approve"})
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    asked = command(agent(), token, lamp, "turn_on").json()["approval_id"]
    row = db.get(AiApproval, asked)
    row.expires_at = row.created_at.replace(year=2000)
    db.commit()
    r = decide(admin, owner, csrf, asked)
    assert r.status_code == 409 and "expired" in r.text
    assert decide(admin, owner, csrf, asked).status_code == 409
    assert db.query(AuditEvent).filter_by(event_type="ai_approval_expired").count() == 1


def test_at_most_ten_waiting_per_key(admin, owner, csrf, agent, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    settings(admin, owner, csrf, rules={"lights": "approve"})
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    codes = [
        command(c, token, lamp, "turn_on").status_code
        for _ in range(ai_requests.MAX_PENDING + 1)
    ]
    assert codes == [200] * ai_requests.MAX_PENDING + [429]
    other = make_key(admin, owner, csrf, can_control=True)["token"]
    assert command(c, other, lamp, "turn_on").status_code == 200  # per key


def test_who_decides_and_the_bell(
    admin, db, owner, csrf, agent, make_device, make_user, new_client, login
):
    lamp = make_device(owner.home_id, name="Lamp")
    settings(admin, owner, csrf, rules={"lights": "approve", "away_mode": "approve"})
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    light = command(c, token, lamp, "turn_on").json()["approval_id"]
    away = c.put("/api/v1/ai/away", json={"on": True}, headers=bearer(token)).json()[
        "approval_id"
    ]
    operator = make_user(owner.home_id, role="operator")
    op = new_client()
    assert login(op, operator).status_code == 200
    bell = op.get(f"/api/v1/homes/{owner.home_id}/alerts/feed").json()["items"]
    standing = [i for i in bell if i["kind"] == "ai"]
    assert [i["approval_id"] for i in standing] == [light]  # Away Mode: admins only
    assert (
        standing[0]["sticky"] and standing[0]["title"] == "Agent asks to turn on Lamp"
    )
    pending = op.get(url(owner)).json()["requests"]["pending"]
    assert {p["approval_id"]: p["can_decide"] for p in pending} == {
        light: True,
        away: False,
    }
    r = decide(op, owner, csrf, away)
    assert r.status_code == 403 and "only an admin" in r.text
    assert decide(op, owner, csrf, light).json()["status"] == "done"
    admin_bell = admin.get(f"/api/v1/homes/{owner.home_id}/alerts/feed").json()["items"]
    assert [i["approval_id"] for i in admin_bell if i["kind"] == "ai"] == [away]
    history = admin.get(url(owner)).json()["requests"]["history"]
    assert history[0]["status"] == "done" and history[0]["decided_by"]
    member = make_user(owner.home_id, role="member")
    m = new_client()
    assert login(m, member).status_code == 200
    assert decide(m, owner, csrf, away).status_code == 403
    assert [
        i
        for i in m.get(f"/api/v1/homes/{owner.home_id}/alerts/feed").json()["items"]
        if i["kind"] == "ai"
    ] == []
    # Home AI off: nothing in the bell, nothing decided.
    features.set_integration(db, owner.home_id, "home_ai", False, None, None)
    assert [
        i
        for i in admin.get(f"/api/v1/homes/{owner.home_id}/alerts/feed").json()["items"]
        if i["kind"] == "ai"
    ] == []
    assert decide(admin, owner, csrf, away).status_code == 409


# ------------------------------------------------------------ invites


def test_guest_invites(admin, db, owner, csrf, agent, make_user, new_client, login):
    token = make_key(admin, owner, csrf, can_control=True)["token"]
    c = agent()
    body = {"email": "Visitor@Example.com", "name": "Visitor"}
    r = c.post("/api/v1/ai/invites", json=body, headers=bearer(token))
    assert r.status_code == 403  # never, until allowed
    settings(admin, owner, csrf, rules={"guests": "approve"})
    r = c.post(
        "/api/v1/ai/invites", json={**body, "role": "admin"}, headers=bearer(token)
    )
    assert r.status_code == 422  # no role to send
    r = c.post("/api/v1/ai/invites", json={"email": owner.email}, headers=bearer(token))
    assert r.status_code == 409
    r = c.post("/api/v1/ai/invites", json=body, headers=bearer(token))
    assert r.status_code == 202, r.text
    asked = r.json()
    assert asked["summary"] == "invite Visitor (visitor@example.com) as a guest"
    operator = make_user(owner.home_id, role="operator")
    op = new_client()
    assert login(op, operator).status_code == 200
    assert decide(op, owner, csrf, asked["approval_id"]).status_code == 403
    out = decide(admin, owner, csrf, asked["approval_id"]).json()
    assert out["status"] == "done" and len(out["enrollment_code"]) >= 6
    code = out["enrollment_code"]
    enrollments = (
        db.query(Enrollment)
        .filter_by(home_id=owner.home_id, email="visitor@example.com")
        .all()
    )
    assert [e.role for e in enrollments] == ["guest"]
    seen = c.get(
        f"/api/v1/ai/approvals/{asked['approval_id']}", headers=bearer(token)
    ).text
    assert code not in seen and "enrollment_code" not in seen
    assert decide(admin, owner, csrf, asked["approval_id"]).status_code == 409
    assert db.query(Enrollment).filter_by(email="visitor@example.com").count() == 1
    for event in db.query(AuditEvent).all():
        assert code not in (event.details or "")
    assert code not in (db.get(AiApproval, asked["approval_id"]).result or "")


# ------------------------------------------------------------ cameras


def test_camera_events_and_snapshots(
    admin, db, owner, csrf, agent, frigate_fake, secrets_key
):
    turn_on(admin, csrf, owner.home_id)
    assert save(admin, csrf, owner.home_id).status_code == 200
    token = make_key(admin, owner, csrf)["token"]  # reading is enough
    c = agent()
    assert c.get("/api/v1/ai/camera-events", headers=bearer(token)).status_code == 403
    settings(admin, owner, csrf, rules={"cameras": "allow"}, cameras=["driveway"])
    assert admin.get(url(owner)).json()["frigate_cameras"] == ["driveway", "front_door"]
    assert c.get("/api/v1/ai/cameras", headers=bearer(token)).json() == ["driveway"]
    events = c.get("/api/v1/ai/camera-events", headers=bearer(token)).json()
    assert {e["camera"] for e in events} == {"driveway"}
    mine = next(e["id"] for e in EVENTS if e["camera"] == "driveway")
    other = next(e["id"] for e in EVENTS if e["camera"] == "front_door")
    r = c.get(f"/api/v1/ai/camera-events/{mine}/snapshot", headers=bearer(token))
    assert r.status_code == 200 and r.content == PNG
    assert (
        c.get(
            f"/api/v1/ai/camera-events/{other}/snapshot", headers=bearer(token)
        ).status_code
        == 404
    )
    assert (
        c.get(
            "/api/v1/ai/camera-events?camera=front_door", headers=bearer(token)
        ).status_code
        == 404
    )
    assert (
        c.get(
            f"/api/v1/ai/camera-events/{mine}/clip", headers=bearer(token)
        ).status_code
        == 404
    )
    # MCP: the snapshot as an image.
    r = c.post(
        "/api/v1/ai/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "get_event_snapshot", "arguments": {"event_id": mine}},
        },
        headers=bearer(token),
    )
    content = r.json()["result"]["content"][0]
    assert content["type"] == "image" and content["mimeType"] == "image/png"
    # All cameras again.
    settings(admin, owner, csrf, all_cameras=True)
    assert c.get("/api/v1/ai/cameras", headers=bearer(token)).json() == [
        "driveway",
        "front_door",
    ]
    assert db.get(AiKey, db.query(AiKey).first().id) is not None


# ------------------------------------------------------------ the page


def test_ui_menu_follows_home_ai_live(open_page, db, owner):
    page = open_page()
    _ui.ui_login(page, owner)
    _ui.go_settings(page, "integrations")
    menu = page.get_by_test_id("settings-menu")
    expect(menu.get_by_test_id("settings-nav-ai")).to_have_count(0)
    # Added here: the menu shows AI Agents at once.
    page.get_by_test_id("integration-add").select_option("home_ai")
    expect(page.get_by_test_id("status")).to_contain_text("turned on")
    expect(menu.get_by_test_id("settings-nav-ai")).to_be_visible()
    # Removed on another screen: gone here without reloading, and the page
    # that was open falls back.
    menu.get_by_test_id("settings-nav-ai").click()
    expect(page.get_by_test_id("ai-requests")).to_be_visible()
    page.evaluate("window.smartHomeApp.refreshMs = 300")
    features.set_integration(db, owner.home_id, "home_ai", False, None, None)
    expect(menu.get_by_test_id("settings-nav-ai")).to_have_count(0, timeout=15000)
    expect(page.get_by_test_id("ai-requests")).to_have_count(0)
    assert "#/settings/ai" not in page.url
    # And back, on another screen, while on another page.
    _ui.go_settings(page, "account")
    features.set_integration(db, owner.home_id, "home_ai", True, None, None)
    expect(menu.get_by_test_id("settings-nav-ai")).to_be_visible(timeout=15000)


def test_ui_requests_first_permissions_and_the_bell(
    open_page, app, db, owner, make_device, make_user
):
    lamp = make_device(owner.home_id, name="Lamp")
    features.set_integration(db, owner.home_id, "home_ai", True, None, None)
    page = open_page()
    _ui.ui_login(page, owner)
    page.goto("/#/settings/ai")
    tab = page.get_by_test_id("settings-ai")
    first = tab.locator(":scope > .subpanel").first  # straight after the intro
    expect(first).to_have_attribute("data-testid", "ai-requests")
    heading = first.locator(":scope > h3")
    expect(heading).to_have_text("Requests")
    expect(heading).to_have_class("section-toggle")  # folds like the others
    # Permissions: brightness asked first, on and off allowed.
    permissions = tab.get_by_test_id("ai-permissions")
    expect(permissions.locator(":scope > h3")).to_have_text("Permissions")
    permissions.get_by_test_id("ai-command-light-set_brightness").select_option(
        "approve"
    )
    permissions.get_by_test_id("ai-permissions-save").click()
    expect(page.get_by_test_id("status")).to_contain_text("AI permissions saved")
    form = tab.get_by_test_id("ai-key-form")
    form.get_by_test_id("ai-key-name").fill("Timmy")
    form.get_by_test_id("ai-key-access").select_option("control")
    form.get_by_test_id("ai-key-create").click()
    token = tab.get_by_test_id("ai-key-token").inner_text().strip()
    tab.get_by_test_id("ai-key-done").click()
    from fastapi.testclient import TestClient

    from tests.conftest import BASE_URL

    with TestClient(app, base_url=BASE_URL, client=(HOME, 5000)) as c:
        assert command(c, token, lamp, "turn_on").json()["status"] == "done"
        asked = command(c, token, lamp, "set_brightness", brightness=25).json()
        assert asked["status"] == "waiting_for_approval"
    # An operator decides it from the bell.
    operator = make_user(owner.home_id, role="operator")
    other = open_page()
    _ui.ui_login(other, operator)
    other.get_by_test_id("alert-bell").click()
    standing = other.get_by_test_id("alert-bell-standing")
    expect(standing).to_contain_text(
        "Timmy asks to set brightness Lamp (brightness 25)"
    )
    standing.get_by_test_id("alert-bell-ai-approve").click()
    expect(other.get_by_test_id("status")).to_contain_text(
        "Approved: set brightness Lamp"
    )
    expect(other.get_by_test_id("alert-bell-standing")).to_have_count(0)
    assert state(db, lamp)["brightness"] == 25
    # Operators see AI Agents with the requests only.
    other.goto("/#/settings/ai")
    expect(other.get_by_test_id("ai-history")).to_contain_text("Done by")
    expect(other.get_by_test_id("ai-keys")).to_have_count(0)
    expect(other.get_by_test_id("ai-permissions")).to_have_count(0)


def test_ui_the_last_page_asked_for_wins(open_page, owner):
    """Settings waits for the integrations list before drawing (after a
    reload, or on a background refresh). Two pages asked for one after the
    other, their waits ending the other way round: the page shown is the
    last one asked for (it used to be the one whose wait ended last:
    Windows, test_member_codes). The waits are held here, not the network;
    background refreshes are held off first (one already running finishes),
    and every wait is let go at the end."""
    page = open_page()
    _ui.ui_login(page, owner)
    _ui.go_settings(page, "account")
    page.evaluate(
        """() => {
          const app = window.smartHomeApp;
          app.working += 1; // no new background refresh (liveTick skips)
          app.refreshMs = 600000;
          app.scheduleLive();
        }"""
    )
    page.wait_for_timeout(1500)  # one already running finishes
    try:
        page.evaluate(
            """() => {
              const settings = window.smartHomeApp.settings;
              const real = settings.loadIntegrationsOn.bind(settings);
              window.realIntegrationsOn = real;
              window.heldWaits = [];
              settings.loadIntegrationsOn = (fresh) => new Promise((done) => {
                window.heldWaits.push(() => real(fresh).then(done));
              });
              settings.shown = null;
              settings.load('account'); // waits: heldWaits[0]
              settings.shown = null;
              settings.load('admin'); // waits: heldWaits[1]
            }"""
        )
        assert page.evaluate("window.heldWaits.length") == 2
        page.evaluate("window.heldWaits[1]()")  # Admin's wait ends first...
        expect(page.get_by_test_id("settings-admin")).to_be_visible()
        page.evaluate("window.heldWaits[0]()")  # ...My Account's last
        page.wait_for_timeout(800)
        expect(page.get_by_test_id("settings-admin")).to_be_visible()
        expect(page.get_by_test_id("settings-account")).to_have_count(0)
    finally:
        page.evaluate(
            """() => {
              const app = window.smartHomeApp;
              if (window.realIntegrationsOn) app.settings.loadIntegrationsOn = window.realIntegrationsOn;
              (window.heldWaits || []).forEach((go) => go());
              app.working = Math.max(0, app.working - 1);
            }"""
        )
