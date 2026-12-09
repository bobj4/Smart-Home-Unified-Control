"""Thermostat changes one at a time: the server sends a thermostat's
commands in turn, a temperature overtaken by a newer one is not sent, and
at most 10 wait. On its card, presses of - and + add up and go as one."""

import threading

import pytest
from playwright.sync_api import expect

from app import command_queue
from tests.test_thermostat_tile import card, report, setup, show


def test_commands_wait_their_turn_and_the_latest_temperature_wins():
    sent, first_started, release = [], threading.Event(), threading.Event()

    def slow(value):
        def go():
            if value == 70:
                first_started.set()
                release.wait(5)
            sent.append(value)

        return go

    results = {}

    def press(value):
        results[value] = command_queue.run(
            "t1", "thermostat", "set_temperature", slow(value)
        )

    first = threading.Thread(target=press, args=(70,))
    first.start()
    assert first_started.wait(5)
    later = [threading.Thread(target=press, args=(v,)) for v in (71, 72, 73)]
    for thread in later:
        thread.start()
    while command_queue._waiting.get("t1", 0) < 4:
        pass
    release.set()
    for thread in [first, *later]:
        thread.join(5)
    assert sent == [70, 73]  # 71 and 72 were overtaken while waiting
    assert results == {70: True, 71: False, 72: False, 73: True}
    # Lights do not queue.
    assert command_queue.run("l1", "light", "set_temperature", lambda: None) is True


def test_at_most_ten_wait(monkeypatch):
    monkeypatch.setitem(command_queue._waiting, "t2", command_queue.MAX_WAITING)
    with pytest.raises(command_queue.QueueFull):
        command_queue.run("t2", "thermostat", "set_mode", lambda: None)


def test_ui_presses_add_up_and_go_as_one(open_page, db, owner, make_device):
    page, hall = setup(open_page, db, owner, make_device)
    tile = show(page, db, hall, report(mode="heat", heat_setpoint=68.0))
    posts = []
    page.on(
        "request",
        lambda r: (
            posts.append(r.post_data_json)
            if r.method == "POST" and r.url.endswith("/command")
            else None
        ),
    )
    for _ in range(3):
        tile.get_by_test_id("thermo-heat-up").click()
    expect(tile.get_by_test_id("thermo-heat-value")).to_have_text(
        "Heat to 71 °F (sending…)"
    )
    expect(page.get_by_test_id("status")).to_have_attribute("data-kind", "success")
    expect(card(page, "Hallway").get_by_test_id("thermo-heat-value")).to_have_text(
        "Heat to 71 °F"
    )
    assert posts == [{"command": "set_temperature", "payload": {"temperature": 71}}]
    # At most ten presses wait.
    tile = card(page, "Hallway")
    for _ in range(11):
        tile.get_by_test_id("thermo-heat-down").click()
    expect(page.get_by_test_id("status")).to_contain_text(
        "At most 10 changes at a time"
    )
    expect(tile.get_by_test_id("thermo-heat-value")).to_contain_text("Heat to 61 °F")
