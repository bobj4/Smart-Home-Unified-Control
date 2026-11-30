"""Filters on the Devices page (search, a drop-down of type check boxes
with on only and off only, remembered) and the
admin search in Settings > Devices (name, room, brand, IP or MAC)."""

import json

from playwright.sync_api import expect

from app.models import Device
from tests import test_ui as _ui


def _devices(db, owner, make_device):
    made = {}
    for name, kind, room, on in (
        ("Lamp", "light", "Kitchen", True),
        ("Desk light", "light", "Office", False),
        ("Coffee plug", "plug", "Kitchen", False),
    ):
        made[name] = make_device(owner.home_id, device_type=kind, name=name)
        device = db.get(Device, made[name])
        device.room = room
        device.state = json.dumps({"on": on})
    db.commit()
    return made


def test_ui_filters(open_page, db, owner, make_device):
    _devices(db, owner, make_device)
    page = open_page()
    _ui.ui_login(page, owner)
    filters = page.get_by_test_id("device-filters")
    filters.get_by_test_id("filter-search").fill("kitchen")
    expect(_ui.card(page, "Lamp")).to_be_visible()
    expect(_ui.card(page, "Coffee plug")).to_be_visible()
    expect(_ui.card(page, "Desk light")).to_have_count(0)
    menu = filters.get_by_test_id("filter-type")
    menu.locator("summary").click()
    option = menu.locator('[data-testid="filter-type-option"][value="plug"]')
    option.check()
    expect(menu.get_by_test_id("filter-type-summary")).to_have_text("Plug")
    expect(_ui.card(page, "Lamp")).to_have_count(0)
    expect(_ui.card(page, "Coffee plug")).to_be_visible()
    filters.get_by_test_id("filter-off").check()  # the plug is off
    expect(_ui.card(page, "Coffee plug")).to_be_visible()
    filters.get_by_test_id("filter-on").check()  # on only: off only goes
    expect(filters.get_by_test_id("filter-off")).not_to_be_checked()
    expect(page.get_by_test_id("filter-empty")).to_be_visible()
    # Two types: both show.
    menu.locator('[data-testid="filter-type-option"][value="light"]').check()
    expect(menu.get_by_test_id("filter-type-summary")).to_have_text("2 types · on")
    expect(_ui.card(page, "Lamp")).to_be_visible()
    expect(_ui.card(page, "Desk light")).to_have_count(0)  # off
    menu.locator('[data-testid="filter-type-option"][value="light"]').uncheck()
    page.get_by_test_id("filter-search").click()  # closes the drop-down
    expect(menu).not_to_have_attribute("open", "")
    # Typing is not interrupted by the page refreshing.
    search = filters.get_by_test_id("filter-search")
    search.click()
    page.wait_for_timeout(5500)
    expect(search).to_be_focused()
    # Remembered after a reload.
    page.wait_for_timeout(800)  # the save
    page.reload()
    expect(page.get_by_test_id("app-shell")).to_be_visible()
    expect(page.get_by_test_id("filter-type-summary")).to_have_text("Plug · on")
    expect(page.get_by_test_id("filter-empty")).to_be_visible()
    page.get_by_test_id("filter-clear").click()
    for name in ("Lamp", "Desk light", "Coffee plug"):
        expect(_ui.card(page, name)).to_be_visible()


def test_ui_admin_device_search(open_page, db, owner, make_device):
    made = _devices(db, owner, make_device)
    device = db.get(Device, made["Desk light"])
    device.capabilities = json.dumps({"ip": "192.168.1.77", "mac": "AA:BB:CC:00:11:22"})
    db.commit()
    page = open_page()
    _ui.ui_login(page, owner)
    _ui.go_settings(page, "devices")
    rows = page.get_by_test_id("device-row")
    search = page.get_by_test_id("device-search")
    for text, visible in (
        ("192.168.1.77", ["Desk light"]),
        ("aa:bb", ["Desk light"]),
        ("kitchen", ["Lamp", "Coffee plug"]),
        ("kitchen plug", ["Coffee plug"]),
        ("nothing", []),
    ):
        search.fill(text)
        expect(rows.filter(visible=True)).to_have_count(len(visible))
        for name in visible:
            expect(
                page.locator(
                    f'[data-device-id="{made[name]}"][data-testid="device-row"]'
                )
            ).to_be_visible()


def test_ui_on_only_hides_offline_devices_and_groups(open_page, db, owner, make_device):
    """An offline device whose last report said on shows as off, so On only
    hides it; a group of such devices too."""
    from app.models import DeviceGroup

    a = make_device(owner.home_id, name="Ceiling 1")
    b = make_device(owner.home_id, name="Ceiling 2")
    c = make_device(owner.home_id, name="Hallway Downlight")
    d = make_device(owner.home_id, name="Desk lamp")
    for device_id in (a, b, c):
        device = db.get(Device, device_id)
        device.online = False
        device.state = json.dumps({"on": True})
    db.get(Device, d).state = json.dumps({"on": True})
    db.add(
        DeviceGroup(
            home_id=owner.home_id, name="Down Lights", device_ids=json.dumps([a, b])
        )
    )
    db.commit()
    page = open_page()
    _ui.ui_login(page, owner)
    expect(page.get_by_test_id("group-card")).to_be_visible()
    page.get_by_test_id("filter-type").locator("summary").click()
    page.get_by_test_id("filter-on").check()
    expect(_ui.card(page, "Desk lamp")).to_be_visible()  # online and on
    expect(_ui.card(page, "Hallway Downlight")).to_have_count(0)
    expect(page.get_by_test_id("group-card")).to_have_count(0)


def test_off_only_and_old_saved_filters(client, db, owner, login, csrf):
    assert login(client, owner).status_code == 200
    url = f"/api/v1/homes/{owner.home_id}/layout"
    both = {"filters": {"text": "", "types": ["light"], "on": True, "off": True}}
    assert client.put(url, json=both, headers=csrf(client)).status_code == 422
    old = {"filters": {"text": "", "type": "plug", "on": True}}  # before the drop-down
    r = client.put(url, json=old, headers=csrf(client))
    assert r.json()["filters"] == {
        "text": "",
        "types": ["plug"],
        "on": True,
        "off": False,
    }
