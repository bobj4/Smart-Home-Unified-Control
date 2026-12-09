"""Sliders show their value while they move; the device is told only when
the slider is let go."""

from playwright.sync_api import expect

from tests import test_ui as _ui
from tests.test_lights import stored


def slide(locator, value):
    """Hold a slider and move it, without letting go (input, no change)."""
    locator.evaluate(
        "(s, v) => { s.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true }));"
        " s.value = v; s.dispatchEvent(new Event('input', { bubbles: true })); }",
        str(value),
    )


def test_ui_light_sliders_show_their_value_while_moving(
    open_page, db, owner, make_device
):
    lamp = make_device(owner.home_id, name="Reading lamp")
    page = open_page()
    _ui.ui_login(page, owner)
    card = page.locator('[data-testid="device-card"]', has_text="Reading lamp")
    card.get_by_test_id("light-settings-open").click()
    panel = page.get_by_test_id("light-panel")
    slide(panel.get_by_test_id("light-brightness"), 42)
    expect(panel).to_contain_text("Brightness 42%")
    slide(panel.get_by_test_id("light-temp"), 5000)
    expect(panel).to_contain_text("White 5000 K")
    assert stored(db, lamp).get("brightness") != 42  # not sent yet
    panel.get_by_test_id("light-brightness").fill("42")  # let go
    expect(page.get_by_test_id("status")).to_contain_text("saved")
    db.expire_all()
    assert stored(db, lamp)["brightness"] == 42
