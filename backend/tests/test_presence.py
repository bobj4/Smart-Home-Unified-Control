"""Presence: people followed by their phone on the home Wi-Fi, the app's
check-in and their own Home / Away switch; Away Mode on when everyone has
left (off when someone comes back, only if presence turned it on), and the
arrive and leave scenes."""

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from playwright.sync_api import expect

from app import automation, presence, presence_watch
from app.models import AuditEvent, Person, ScheduleSettings, utcnow
from tests import test_ui as _ui
from tests.test_schedules_scenes import state, step


@pytest.fixture(autouse=True)
def _not_watching(monkeypatch):
    """No Wi-Fi watcher started (another test's app may have started one)."""
    monkeypatch.setattr(presence, "watching_since", None)


def base(home_id, path=""):
    return f"/api/v1/homes/{home_id}/presence{path}"


def add(client, csrf, home_id, **body):
    r = client.post(base(home_id, "/people"), json=body, headers=csrf(client))
    assert r.status_code == 201, r.text
    return r.json()


def scene(client, csrf, home_id, name, steps):
    r = client.post(
        f"/api/v1/homes/{home_id}/automation/scenes",
        json={"name": name, "steps": steps},
        headers=csrf(client),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_who_is_home_from_the_latest_news():
    now = utcnow()
    person = SimpleNamespace(
        mode="auto", wifi_seen_at=None, checkin_at=None, checkin_home=None
    )
    assert presence.decide(person, 10, now) is False  # nothing heard: away
    person.wifi_seen_at = now - timedelta(minutes=9)
    assert presence.decide(person, 10, now) is True
    person.wifi_seen_at = now - timedelta(minutes=11)
    assert presence.decide(person, 10, now) is False  # unseen too long
    # A check-in at home after the phone went quiet (Wi-Fi asleep).
    person.checkin_at, person.checkin_home = now - timedelta(seconds=30), True
    assert presence.decide(person, 10, now) is True
    # Seen again on the Wi-Fi after checking in away.
    person.checkin_home = False
    person.wifi_seen_at = now
    assert presence.decide(person, 10, now) is True
    # The switch holds until Auto.
    person.mode = "away"
    assert presence.decide(person, 10, now) is False
    person.mode, person.wifi_seen_at = "home", None
    assert presence.decide(person, 10, now) is True


def test_people_are_added_checked_and_shown(
    client, new_client, db, owner, make_user, login, csrf
):
    member = make_user(owner.home_id, role="member")
    assert login(client, owner).status_code == 200
    h = owner.home_id
    for body, said in (
        ({"name": "Ann", "phone_ip": "8.8.8.8"}, "home network"),
        ({"name": "Ann", "phone_ip": "not-an-ip"}, "not valid"),
        ({"name": "Ann", "phone_mac": "12:34"}, "AA:BB"),
        ({"name": "Ann", "user_id": "nobody"}, "not in this home"),
    ):
        r = client.post(base(h, "/people"), json=body, headers=csrf(client))
        assert r.status_code == 422 and said in r.text, r.text
    ann = add(
        client,
        csrf,
        h,
        name="Ann",
        user_id=member.id,
        phone_ip="192.168.1.50",
        phone_mac="aa-bb-cc-dd-ee-ff",
    )
    assert ann["phone_mac"] == "AA:BB:CC:DD:EE:FF" and ann["home"] is False
    r = client.post(
        base(h, "/people"),
        json={"name": "Again", "user_id": member.id},
        headers=csrf(client),
    )
    assert r.status_code == 409 and "already Ann" in r.text
    bob = add(client, csrf, h, name="Bob")
    # A member sees who is home, not the phones; flips only their own switch.
    other = new_client()
    assert login(other, member).status_code == 200
    seen = other.get(base(h)).json()
    assert seen["me"] == ann["id"] and seen["can_admin"] is False
    assert "phone_ip" not in seen["people"][0]
    r = other.put(
        base(h, f"/people/{bob['id']}/mode"),
        json={"mode": "home"},
        headers=csrf(other),
    )
    assert r.status_code == 403
    r = other.put(
        base(h, f"/people/{ann['id']}/mode"),
        json={"mode": "home"},
        headers=csrf(other),
    )
    assert r.status_code == 200
    assert [p["home"] for p in r.json()["people"]] == [True, False]
    assert r.json()["someone_home"] is True
    # Admins can flip anyone's; and remove people.
    r = client.put(
        base(h, f"/people/{bob['id']}/mode"),
        json={"mode": "away"},
        headers=csrf(client),
    )
    assert r.status_code == 200
    assert client.delete(base(h, f"/people/{bob['id']}"), headers=csrf(client)).json()
    assert db.query(Person).count() == 1
    kinds = {e.event_type for e in db.query(AuditEvent)}
    assert {"person_added", "presence_changed", "person_removed"} <= kinds


def test_check_in_from_the_app(client, db, owner, login, csrf):
    assert login(client, owner).status_code == 200
    h = owner.home_id
    r = client.post(
        base(h, "/check-in"),
        json={"latitude": 40.0, "longitude": -74.0, "accuracy": 10},
        headers=csrf(client),
    )
    assert r.status_code == 404  # not one of the people yet
    me = add(client, csrf, h, name="Me", user_id=owner.id)
    other = add(client, csrf, h, name="Other")
    here = {"latitude": 40.0, "longitude": -74.0, "accuracy": 10}
    r = client.post(base(h, "/check-in"), json=here, headers=csrf(client))
    assert r.status_code == 409 and "check-in is off" in r.text
    # Only the person themself turns their check-in on (even admins cannot).
    switch = {"on": True}
    url = base(h, f"/people/{other['id']}/check-in")
    assert client.put(url, json=switch, headers=csrf(client)).status_code == 403
    url = base(h, f"/people/{me['id']}/check-in")
    r = client.put(url, json=switch, headers=csrf(client))
    assert r.status_code == 200 and r.json()["app_checkin"] is True
    r = client.post(base(h, "/check-in"), json=here, headers=csrf(client))
    assert r.status_code == 409 and "location" in r.text
    automation.save_settings(db, h, {"latitude": 40.0, "longitude": -74.0})

    def check_in(north_m, accuracy):
        r = client.post(
            base(h, "/check-in"),
            json={
                "latitude": 40.0 + north_m / 111_195,
                "longitude": -74.0,
                "accuracy": accuracy,
            },
            headers=csrf(client),
        )
        assert r.status_code == 200, r.text
        return r.json()

    assert check_in(100, 20) == {"home": True, "counted": True}  # within 150 m
    assert check_in(2000, 50) == {"home": False, "counted": False}
    assert check_in(200, 100) == {"home": None, "counted": False}  # unsure
    db.expire_all()
    person = db.query(Person).filter_by(name="Me").one()
    assert person.checkin_home is False  # the unsure one changed nothing


def test_away_mode_when_everyone_leaves(client, db, owner, login, csrf, make_device):
    lamp = make_device(owner.home_id, name="Lamp")
    assert login(client, owner).status_code == 200
    h = owner.home_id
    on = scene(client, csrf, h, "Welcome", [step(lamp, "turn_on")])
    off = scene(client, csrf, h, "Goodbye", [step(lamp, "turn_off")])
    r = client.put(
        base(h, "/settings"),
        json={"auto_away": True, "arrive_scene_id": on, "leave_scene_id": off},
        headers=csrf(client),
    )
    assert r.status_code == 200, r.text
    ann = add(client, csrf, h, name="Ann")
    bob = add(client, csrf, h, name="Bob")

    def switch(person, mode):
        r = client.put(
            base(h, f"/people/{person['id']}/mode"),
            json={"mode": mode},
            headers=csrf(client),
        )
        assert r.status_code == 200, r.text
        return r.json()

    assert switch(ann, "home")["away_mode"] is False  # the first one home
    assert state(db, lamp)["on"] is True
    switch(bob, "home")
    switch(ann, "away")
    assert switch(bob, "away")["away_mode"] is True  # the last one left
    assert state(db, lamp)["on"] is False
    out = switch(ann, "home")
    assert out["away_mode"] is False and state(db, lamp)["on"] is True
    # Away Mode turned on by hand is not turned off by an arrival.
    switch(ann, "away")
    assert (
        client.put(
            "/api/v1/homes/" + h + "/automation/settings",
            json={"paused": False},
            headers=csrf(client),
        ).json()["paused"]
        is False
    )
    client.put(
        "/api/v1/homes/" + h + "/automation/settings",
        json={"paused": True},
        headers=csrf(client),
    )
    assert switch(bob, "home")["away_mode"] is True
    kinds = [
        e.details for e in db.query(AuditEvent).filter_by(event_type="away_mode_auto")
    ]
    assert [json.loads(k)["on"] for k in kinds] == [True, False, True]


def test_phones_on_the_wifi(client, db, owner, login, csrf, monkeypatch):
    assert login(client, owner).status_code == 200
    h = owner.home_id
    add(client, csrf, h, name="Ann", phone_ip="192.168.1.50")
    add(client, csrf, h, name="Bob", phone_mac="AA:BB:CC:DD:EE:01")
    add(client, csrf, h, name="Cat")  # no phone: not looked for
    asked = []

    def seen(phones):
        asked.append(phones)
        return [ip is not None for ip, _ in phones]

    monkeypatch.setattr(presence_watch, "seen", seen)
    presence_watch.one_pass()
    assert asked == [[("192.168.1.50", None), (None, "AA:BB:CC:DD:EE:01")]]
    db.expire_all()
    homes = {p.name: p.home for p in db.query(Person)}
    assert homes == {"Ann": True, "Bob": False, "Cat": False}
    # Unseen for longer than the home's "away after" minutes: gone.
    later = utcnow() + timedelta(minutes=11)
    presence.update(db, h, later)
    db.expire_all()
    assert not any(p.home for p in db.query(Person))


def test_looking_for_a_phone(monkeypatch, tmp_path):
    table = tmp_path / "arp"
    table.write_text(
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.168.1.50     0x1         0x2         aa:bb:cc:dd:ee:ff     *        eth0\n"
        "192.168.1.51     0x1         0x0         00:00:00:00:00:00     *        eth0\n"
        "192.168.1.52     0x1         0x2         11:22:33:44:55:66     *        eth0\n"
    )
    monkeypatch.setattr(presence_watch.neighbors, "ARP", table)
    monkeypatch.setattr(presence_watch, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(presence_watch, "PING_PORT", 9)
    answered = []
    monkeypatch.setattr(
        presence_watch, "_tcp_answers", lambda ip: answered.append(ip) or False
    )
    found = presence_watch.seen(
        [
            ("192.168.1.50", "AA:BB:CC:DD:EE:FF"),  # in the table, its MAC
            ("192.168.1.51", None),  # looked up, no answer
            ("192.168.1.52", "AA:BB:CC:DD:EE:FF"),  # another device there now
        ]
    )
    assert found == [True, False, False]
    assert answered == ["192.168.1.51", "192.168.1.52"]


def test_ui_people_and_presence_admin(open_page, db, owner, make_device):
    page = open_page()
    _ui.ui_login(page, owner)
    panel = _ui.go_settings(page, "admin").get_by_test_id("presence-admin")
    expect(panel.get_by_test_id("presence-no-location")).to_be_visible()
    form = panel.get_by_test_id("person-form")
    form.get_by_test_id("person-name").fill("Ann")
    form.get_by_test_id("person-account").select_option(owner.id)
    form.get_by_test_id("person-ip").fill("192.168.1.77")
    form.get_by_test_id("person-add").click()
    expect(page.get_by_test_id("status")).to_contain_text("Ann saved")
    row = panel.get_by_test_id("person-admin-row")
    expect(row).to_contain_text("192.168.1.77, not seen yet")
    panel.get_by_test_id("presence-auto-away").check()
    panel.get_by_test_id("presence-away-minutes").fill("15")
    panel.get_by_test_id("presence-settings-save").click()
    expect(page.get_by_test_id("status")).to_contain_text("Presence settings saved")
    db.expire_all()
    row_settings = presence.settings_for(db, owner.home_id)
    assert (row_settings.auto_away, row_settings.away_minutes) == (True, 15)
    # The Schedules and Scenes tab: Ann (this account) flips her switch.
    page.get_by_test_id("nav-schedules").click()
    card = page.get_by_test_id("person-card")
    expect(card.get_by_test_id("person-state")).to_have_text("Away")
    expect(card.get_by_test_id("presence-checkin")).to_be_visible()
    card.get_by_test_id("person-mode").select_option("home")
    expect(page.get_by_test_id("person-state")).to_have_text("Home")
    expect(page.get_by_test_id("people-summary")).to_contain_text("Someone is home")
    # Everyone away: Away Mode on, shown on the tab.
    page.get_by_test_id("person-mode").select_option("away")
    expect(page.get_by_test_id("schedules-paused")).to_be_visible()
    db.expire_all()
    assert db.get(ScheduleSettings, owner.home_id).paused is True


def test_a_restart_gives_phones_time_to_be_seen(monkeypatch):
    """Phones are only gone for time the server was looking for them: after
    an update at night, sleeping phones do not set off Away Mode."""
    now = utcnow()
    person = SimpleNamespace(
        mode="auto",
        wifi_seen_at=now - timedelta(minutes=40),  # before the restart
        checkin_at=None,
        checkin_home=None,
    )
    monkeypatch.setattr(presence, "watching_since", now - timedelta(minutes=2))
    assert presence.decide(person, 10, now) is True
    assert presence.decide(person, 10, now + timedelta(minutes=9)) is False
    monkeypatch.setattr(presence, "watching_since", None)
    assert presence.decide(person, 10, now) is False
