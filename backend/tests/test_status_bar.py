"""Installed as an app on a phone: no blank band under the status bar. The
page runs under it (viewport-fit=cover, iPhones' black-translucent) and the
top bar reaches up under it (its padding takes the safe area); the status
bar's color (theme-color: Android, browsers) is the top bar's in the app
and the page's on the login pages."""

import json
from pathlib import Path

from playwright.sync_api import expect

from tests import test_ui as _ui

WEB = Path(__file__).resolve().parents[2] / "web"


def bar_color(page):
    return page.evaluate("document.querySelector('meta[name=\"theme-color\"]').content")


def css_var(page, name):
    return page.evaluate(
        f"getComputedStyle(document.documentElement).getPropertyValue('{name}').trim()"
    )


def test_the_page_runs_under_the_status_bar():
    html = (WEB / "public" / "index.html").read_text(encoding="utf-8")
    assert "viewport-fit=cover" in html
    assert (
        'name="apple-mobile-web-app-status-bar-style" content="black-translucent"'
        in html
    )
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    assert "padding-top: calc(12px + env(safe-area-inset-top))" in css  # the top bar
    assert "top: calc(76px + env(safe-area-inset-top))" in css  # what sticks under it
    manifest = json.loads((WEB / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone"
    assert manifest["theme_color"] == "#1a1d23"  # the dark top bar, not another color


def test_ui_the_status_bar_is_the_top_bars_color(open_page, owner):
    page = open_page()
    page.goto("/")
    expect(page.get_by_test_id("login-page")).to_be_visible()
    assert bar_color(page) == css_var(page, "--bg")  # the login page
    _ui.ui_login(page, owner)
    expect(page.get_by_test_id("app-shell")).to_be_visible()
    assert bar_color(page) == css_var(page, "--surface")  # the top bar
    top = page.evaluate(
        "getComputedStyle(document.querySelector('.topbar')).backgroundColor"
    )
    surface = page.evaluate(
        """() => { const d = document.createElement('div');
        d.style.background = 'var(--surface)'; document.body.append(d);
        const c = getComputedStyle(d).backgroundColor; d.remove(); return c; }"""
    )
    assert top == surface


def test_ui_a_light_theme_keeps_the_clock_readable(open_page, owner):
    """iPhones draw the status bar's text white: on light themes the strip
    under it is dark."""
    page = open_page()
    _ui.ui_login(page, owner)
    select = _ui.go_settings(page, "account").get_by_test_id("theme-select")
    select.select_option("light")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    assert css_var(page, "--status-bar") == css_var(page, "--text")
    select.select_option("dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    assert css_var(page, "--status-bar") == ""
    assert bar_color(page) == css_var(page, "--surface")
