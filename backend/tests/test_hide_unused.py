"""Alerts and admin settings only for what the home has: alert kinds whose
devices or integration it has (one chosen before stays chosen), the
doorbell scene with Google Nest, the own-page switches with those devices,
and guests' ticks for the devices they are about."""

import json

from playwright.sync_api import expect

from app import alerts, features
from app.models import AlertPrefs
from tests import test_ui as _ui


def offered(client, owner):
    data = client.get(f"/api/v1/homes/{owner.home_id}/alerts").json()
    return [k["id"] for k in data["kinds"]]


def test_alert_kinds_follow_the_home(client, db, owner, login, make_device):
    assert login(client, owner).status_code == 200
    assert offered(client, owner) == []  # nothing yet
    make_device(owner.home_id, device_type="garage_door", name="Garage")
    assert offered(client, owner) == [
        "garage_open",
        "auto_close",
        "obstruction",
        "offline",
    ]
    make_device(owner.home_id, device_type="thermostat", name="Hall")
    features.set_integration(db, owner.home_id, "ups", True, None, None)
    features.set_integration(db, owner.home_id, "google_nest", True, None, None)
    got = offered(client, owner)
    for kind in ("temperature", "filter", "ups", "doorbell", "nest", "integration"):
        assert kind in got
    for kind in ("camera", "smartthings", "leak", "ai", "water_heater", "input"):
        assert kind not in got
    assert got == [k for k in alerts.KINDS if k in got]  # in the usual order


def test_every_kind_says_what_it_needs():
    assert set(alerts.KIND_NEEDS) | {"offline", "integration"} == set(alerts.KINDS)


def test_ui_a_hidden_choice_is_kept(open_page, db, owner, make_device):
    make_device(owner.home_id, device_type="garage_door", name="Garage")
    db.add(
        AlertPrefs(
            user_id=owner.id,
            home_id=owner.home_id,
            email=False,
            push=False,
            kinds=json.dumps(["ups"]),  # chosen when the UPS was on
        )
    )
    db.commit()
    page = open_page()
    _ui.ui_login(page, owner)
    mine = _ui.go_settings(page, "account").get_by_test_id("my-alerts")
    expect(mine.get_by_test_id("alert-kind-ups")).to_have_count(0)
    mine.get_by_test_id("alert-kind-garage_open").check()
    expect(page.get_by_test_id("status")).to_contain_text("Alerts saved")
    db.expire_all()
    kinds = json.loads(db.get(AlertPrefs, (owner.id, owner.home_id)).kinds)
    assert sorted(kinds) == ["garage_open", "ups"]


def test_ui_nothing_to_alert_about_yet(open_page, owner):
    page = open_page()
    _ui.ui_login(page, owner)
    mine = _ui.go_settings(page, "account").get_by_test_id("my-alerts")
    expect(mine.get_by_test_id("alert-kinds-none")).to_be_visible()


def test_ui_admin_shows_what_the_home_has(open_page, db, owner, make_device):
    make_device(owner.home_id, device_type="light", name="Lamp")
    page = open_page()
    _ui.ui_login(page, owner)
    admin = _ui.go_settings(page, "admin")
    expect(admin.get_by_test_id("schedule-zone")).to_be_visible()
    expect(admin.get_by_test_id("schedule-doorbell-scene")).to_have_count(0)  # no Nest
    expect(admin.get_by_test_id("pages-thermostats-apart")).to_have_count(0)
    expect(admin.get_by_test_id("pages-doors-apart")).to_have_count(0)
    # With them, they are there.
    features.set_integration(db, owner.home_id, "google_nest", True, None, None)
    make_device(owner.home_id, device_type="thermostat", name="Hall")
    make_device(owner.home_id, device_type="garage_door", name="Garage")
    page.reload()
    admin = page.get_by_test_id("settings-admin")
    expect(admin.get_by_test_id("schedule-doorbell-scene")).to_be_visible()
    expect(admin.get_by_test_id("pages-thermostats-apart")).to_have_count(1)
    expect(admin.get_by_test_id("pages-doors-apart")).to_have_count(1)


def test_ui_guest_ticks_for_what_the_home_has(
    open_page, db, owner, make_user, make_device
):
    guest = make_user(owner.home_id, role="guest")
    make_device(owner.home_id, device_type="plug", name="Kettle")
    page = open_page()
    _ui.ui_login(page, owner)
    _ui.go_settings(page, "members")
    page.get_by_test_id("member-row").filter(has_text=guest.email).get_by_test_id(
        "guest-access-open"
    ).click()
    dialog = page.get_by_test_id("guest-access")
    expect(dialog.get_by_test_id("guest-light_power")).to_be_visible()  # a plug
    expect(dialog.get_by_test_id("guest-scenes")).to_be_visible()
    for flag in (
        "light_settings",
        "cameras",
        "water_heater",
        "thermostat_settings",
        "thermostat_installer",
    ):
        expect(dialog.get_by_test_id(f"guest-{flag}")).to_have_count(0)
