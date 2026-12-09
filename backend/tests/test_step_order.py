"""Putting a scene's steps in order: drag a step by its handle, the arrow
keys on the handle, or ▲ / ▼; steps are numbered and saved in that order."""

import json

from playwright.sync_api import expect

from app.models import Scene
from tests import test_ui as _ui


def test_ui_reorder_steps(open_page, db, owner, make_device):
    ids = {n: make_device(owner.home_id, name=n) for n in ("Alpha", "Bravo", "Charlie")}
    page = open_page()
    _ui.ui_login(page, owner)
    page.get_by_test_id("nav-schedules").click()
    page.get_by_test_id("scene-new").click()
    editor = page.get_by_test_id("scene-editor")
    editor.get_by_test_id("scene-name").fill("Order")
    for _ in range(2):
        editor.get_by_test_id("step-add").click()
    rows = editor.get_by_test_id("step-row")
    expect(rows).to_have_count(3)
    for i, name in enumerate(("Alpha", "Bravo", "Charlie")):
        rows.nth(i).get_by_test_id("step-target").select_option(f"device:{ids[name]}")

    def order():
        return [
            rows.nth(i)
            .get_by_test_id("step-target")
            .evaluate("s => s.selectedOptions[0].text")
            .split(" (")[0]
            for i in range(rows.count())
        ]

    # Drag Charlie (by its handle) above Alpha.
    handle = rows.nth(2).get_by_test_id("step-drag").bounding_box()
    top = rows.nth(0).bounding_box()
    page.mouse.move(
        handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    )
    page.mouse.down()
    page.mouse.move(handle["x"] + 5, top["y"] + 4, steps=8)
    page.mouse.up()
    assert order() == ["Charlie", "Alpha", "Bravo"]
    # ▼ on the first, then the arrow keys on a handle.
    rows.nth(0).get_by_test_id("step-down").click()
    assert order() == ["Alpha", "Charlie", "Bravo"]
    rows.nth(2).get_by_test_id("step-drag").press("ArrowUp")
    assert order() == ["Alpha", "Bravo", "Charlie"]
    rows.nth(0).get_by_test_id("step-up").click()  # already first: stays
    rows.nth(1).get_by_test_id("step-drag").press("ArrowDown")
    assert order() == ["Alpha", "Charlie", "Bravo"]
    editor.get_by_test_id("scene-editor-save").click()
    expect(page.get_by_test_id("scene-card")).to_contain_text("Order")
    db.expire_all()
    ids = [step["id"] for step in json.loads(db.query(Scene).one().steps)]
    names = {d.id: d.name for d in owner_devices(db, owner)}
    assert [names[i] for i in ids] == ["Alpha", "Charlie", "Bravo"]


def owner_devices(db, owner):
    from app.models import Device

    return db.query(Device).filter_by(home_id=owner.home_id).all()
