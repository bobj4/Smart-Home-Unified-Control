"""The open TV remote keeps what a command just showed: a device list read
before the command (a page refresh still on its way) must not turn the
remote back off, but its other news (input names) still shows."""

import json
import re

from playwright.sync_api import expect

from app.models import Device
from tests import test_ui as _ui

DEVICE_LIST = re.compile(r"/homes/[^/]+/devices(\?.*)?$")


def test_ui_remote_ignores_list_read_before_command(open_page, db, owner, make_device):
    tv = make_device(owner.home_id, device_type="tv", name="Living room TV")
    page = open_page()
    _ui.ui_login(page, owner)
    expect(_ui.card(page, "Living room TV")).to_be_visible()
    device = db.get(Device, tv)  # named after the page drew the card
    caps = json.loads(device.capabilities or "{}")
    device.capabilities = json.dumps({**caps, "input_names": {"hdmi2": "PlayStation"}})
    db.commit()
    held = []

    def hold(route):
        if route.request.method != "GET":
            route.continue_()
            return
        held.append((route, route.fetch()))  # read now (TV off), answered later

    page.route(DEVICE_LIST, hold)
    for _ in range(150):  # the page's own refresh comes every 5 seconds
        if held:
            break
        page.wait_for_timeout(100)
    assert held, "the page did not refresh its devices"
    remote = _ui.open_remote(page, "Living room TV")
    remote.get_by_test_id("remote-power").click()
    choice = remote.get_by_test_id("remote-input")
    expect(choice).to_be_enabled()
    for route, response in list(held):
        route.fulfill(response=response)  # the list from before: TV off
    page.unroute(DEVICE_LIST)
    expect(choice.locator('option[value="hdmi2"]')).to_have_text("PlayStation (HDMI 2)")
    expect(choice).to_be_enabled()
    choice.select_option("hdmi2")
    expect(remote.get_by_test_id("remote-screen")).to_contain_text(
        "PlayStation (HDMI 2)"
    )
