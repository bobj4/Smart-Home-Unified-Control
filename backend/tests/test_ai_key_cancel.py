"""Settings > AI Agents > Keys: Cancel puts the key's row back as it was
(editing), or the Edit and Delete buttons back (deleting). Before, Cancel
drew the whole page again under the old one, the form still open."""

from playwright.sync_api import expect

from app import features
from tests import test_ui as _ui


def test_ui_cancel_editing_and_deleting_a_key(open_page, db, owner):
    features.set_integration(db, owner.home_id, "home_ai", True, None, None)
    page = open_page()
    _ui.ui_login(page, owner)
    page.goto("/#/settings/ai")
    tab = page.get_by_test_id("settings-ai")
    form = tab.get_by_test_id("ai-key-form")
    form.get_by_test_id("ai-key-name").fill("Timmy")
    form.get_by_test_id("ai-key-create").click()
    tab.get_by_test_id("ai-key-done").click()
    key = tab.get_by_test_id("ai-key")
    expect(key).to_have_count(1)
    expect(key).to_contain_text("read only")

    # Editing, changed but not saved: Cancel shows the row as it was.
    key.get_by_test_id("ai-key-edit").click()
    edit = tab.get_by_test_id("ai-key-edit-form")
    edit.get_by_test_id("ai-key-name").fill("Something else")
    edit.get_by_test_id("ai-key-access").select_option("control")
    edit.get_by_test_id("ai-key-edit-cancel").click()
    expect(tab.get_by_test_id("ai-key-edit-form")).to_have_count(0)
    expect(page.get_by_test_id("ai-keys")).to_have_count(1)  # one page, not two
    expect(tab.get_by_test_id("ai-key")).to_have_count(1)
    expect(tab.get_by_test_id("ai-key")).to_contain_text("Timmy")
    expect(tab.get_by_test_id("ai-key-summary")).to_contain_text("read only")
    # The row still works: Edit opens the form again.
    tab.get_by_test_id("ai-key-edit").click()
    expect(tab.get_by_test_id("ai-key-edit-form")).to_be_visible()
    tab.get_by_test_id("ai-key-edit-cancel").click()

    # Deleting: Cancel keeps the key.
    tab.get_by_test_id("ai-key-delete").click()
    expect(tab.get_by_test_id("ai-key-delete-confirm")).to_be_visible()
    tab.get_by_test_id("ai-key-delete-cancel").click()
    expect(tab.get_by_test_id("ai-key-delete-confirm")).to_have_count(0)
    expect(tab.get_by_test_id("ai-key-edit")).to_be_visible()
    expect(tab.get_by_test_id("ai-key-delete")).to_be_visible()
    page.reload()
    expect(page.get_by_test_id("settings-ai").get_by_test_id("ai-key")).to_contain_text(
        "Timmy"
    )
