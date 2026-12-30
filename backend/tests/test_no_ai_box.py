"""Home AI has no box on the Integrations tab: its keys, rules and requests
are their own tab, Settings > AI Agents (in the menu while it is on)."""

from playwright.sync_api import expect

from app import features
from tests import test_ui as _ui


def test_ui_home_ai_is_its_own_tab_only(open_page, db, owner):
    features.set_integration(db, owner.home_id, "home_ai", True, None, None)
    page = open_page()
    _ui.ui_login(page, owner)
    tab = _ui.go_settings(page, "integrations")
    row = tab.locator('[data-testid="integration-row"][data-integration="home_ai"]')
    expect(row).to_be_visible()  # it is still turned on and off here
    expect(page.get_by_test_id("home-ai")).to_have_count(0)
    expect(page.get_by_test_id("home-ai-link")).to_have_count(0)
    menu = page.get_by_test_id("settings-menu")
    expect(menu).to_contain_text("AI Agents")
