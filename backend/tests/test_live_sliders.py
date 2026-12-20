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


def test_ui_light_color_shows_while_choosing(open_page, db, owner, make_device):
    """The swatch follows the color picker while it moves (input events),
    for a light that is off too (a color turns it on); the light is told
    when the picker is closed (change)."""
    lamp = make_device(owner.home_id, name="Reading lamp")
    page = open_page()
    _ui.ui_login(page, owner)
    card = page.locator('[data-testid="device-card"]', has_text="Reading lamp")
    card.get_by_test_id("light-settings-open").click()
    panel = page.get_by_test_id("light-panel")
    swatch = panel.get_by_test_id("light-swatch")
    picker = panel.get_by_test_id("light-color")
    for value in ("#ff0000", "#00ff88"):  # dragging in the picker
        picker.evaluate(
            "(c, v) => { c.value = v; c.dispatchEvent(new Event('input', { bubbles: true })); }",
            value,
        )
        assert swatch.evaluate("e => e.style.getPropertyValue('--light')") == value
    assert stored(db, lamp).get("color") != "#00ff88"  # not sent yet
    picker.evaluate("c => c.dispatchEvent(new Event('change', { bubbles: true }))")
    expect(page.get_by_test_id("status")).to_contain_text("saved")
    db.expire_all()
    state = stored(db, lamp)
    assert (state["on"], state["color_mode"], state["color"]) == (
        True,
        "rgb",
        "#00ff88",
    )


def test_ui_light_panel_goes_back_when_not_saved(open_page, owner, make_device):
    """A color the light did not take is not left in the swatch: a light that
    is off shows off again, and the picker shows the light's own color."""
    import json

    make_device(owner.home_id, name="Reading lamp")
    page = open_page()
    _ui.ui_login(page, owner)
    page.route(
        "**/devices/*/command",
        lambda route: route.fulfill(
            status=502,
            content_type="application/json",
            body=json.dumps({"detail": "Cync did not answer in time"}),
        ),
    )
    card = page.locator('[data-testid="device-card"]', has_text="Reading lamp")
    card.get_by_test_id("light-settings-open").click()
    panel = page.get_by_test_id("light-panel")
    picker = panel.get_by_test_id("light-color")
    before = picker.input_value()
    picker.evaluate(
        "c => { c.value = '#ff0000';"
        " c.dispatchEvent(new Event('input', { bubbles: true }));"
        " c.dispatchEvent(new Event('change', { bubbles: true })); }"
    )
    expect(page.get_by_test_id("command-popup")).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('[data-testid=light-swatch]')"
        ".style.getPropertyValue('--light') === ''"
    )
    expect(page.get_by_test_id("light-color")).to_have_value(before)
