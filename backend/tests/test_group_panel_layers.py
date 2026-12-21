"""A light's settings opened from its group's window (the group's ⋯) show
on top of that window, not under it."""

import json

from playwright.sync_api import expect

from app.models import DeviceGroup
from tests import test_ui as _ui


def test_ui_light_settings_over_the_group_window(open_page, db, owner, make_device):
    a = make_device(owner.home_id, name="Ceiling 1")
    b = make_device(owner.home_id, name="Ceiling 2")
    db.add(
        DeviceGroup(
            home_id=owner.home_id, name="Ceiling lights", device_ids=json.dumps([a, b])
        )
    )
    db.commit()
    page = open_page()
    _ui.ui_login(page, owner)
    page.get_by_test_id("group-card").get_by_test_id("group-menu").click()
    group = page.get_by_test_id("group-panel")
    group.locator('[data-testid="device-card"]').filter(
        has_text="Ceiling 2"
    ).get_by_test_id("light-settings-open").click()
    panel = page.get_by_test_id("light-panel")
    expect(panel).to_be_visible()
    # What is drawn at the middle of the light's window is that window.
    on_top = page.evaluate(
        """() => {
          const box = document.querySelector('[data-testid=light-panel]').getBoundingClientRect();
          const hit = document.elementFromPoint(box.left + box.width / 2, box.top + 20);
          return Boolean(hit && hit.closest('[data-testid=light-panel]'));
        }"""
    )
    assert on_top
    expect(panel).to_contain_text("Ceiling 2")
    # It works there: a click reaches it, and closing it leaves the group's.
    panel.get_by_test_id("light-close").click()
    expect(page.get_by_test_id("light-panel")).to_have_count(0)
    expect(page.get_by_test_id("group-panel")).to_be_visible()
