"""Conditions on scenes and schedules ("Only when"): the sun, Away Mode,
someone home, a person, an input, a time of day. A run whose conditions do
not hold is skipped and says why; a schedule meant for Away Mode runs while
Away Mode pauses the others."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

from app import automation, conditions, presence
from app.conditions import ConditionError
from app.models import Device, Person, Scene, Schedule
from tests import test_ui as _ui
from tests.test_schedules_scenes import base, state, step

NY = "America/New_York"


@pytest.fixture
def ny_home(db, owner):
    automation.save_settings(
        db, owner.home_id, {"time_zone": NY, "latitude": 40.7128, "longitude": -74.006}
    )
    return owner.home_id


def make_input_card(db, home_id, triggered):
    card = Device(
        home_id=home_id,
        integration="url_inputs",
        type="sensor",
        name="Alarm relay",
        capabilities="{}",
        state=json.dumps({"input": "Triggered" if triggered else "Clear"}),
        online=True,
    )
    db.add(card)
    db.commit()
    return card


def test_conditions_are_checked(db, owner):
    h = owner.home_id
    card = make_input_card(db, h, False)
    person = Person(home_id=h, name="Ann", mode="auto", home=False)
    db.add(person)
    db.commit()
    good = [
        {"kind": "sun", "state": "down"},
        {"kind": "away_mode", "state": "on"},
        {"kind": "someone_home", "state": "no"},
        {"kind": "person", "id": person.id, "state": "away"},
        {"kind": "input", "id": card.id, "state": "triggered"},
        {"kind": "time", "after": "22:00", "before": "06:00"},
    ]
    assert conditions.check(db, h, good) == good
    for bad, said in (
        ([{"kind": "sun", "state": "noon"}], "up or down"),
        ([{"kind": "person", "id": "x", "state": "home"}], "no such person"),
        ([{"kind": "input", "id": "x", "state": "clear"}], "no such input"),
        ([{"kind": "time", "after": "7:00", "before": "08:00"}], "24-hour"),
        ([{"kind": "time", "after": "08:00", "before": "08:00"}], "the same"),
        ([{"kind": "weather"}], "not a condition"),
        ([{"kind": "sun", "state": "up"}] * 11, "at most 10"),
    ):
        with pytest.raises(ConditionError, match=said):
            conditions.check(db, h, bad)


def test_each_condition_holds_or_says_why(db, owner, ny_home):
    h = ny_home
    card = make_input_card(db, h, True)
    person = Person(home_id=h, name="Ann", mode="home", home=True)
    db.add(person)
    db.commit()
    noon = datetime(2026, 6, 21, 16, 0, tzinfo=UTC)  # 12:00 in New York
    night = datetime(2026, 6, 22, 3, 30, tzinfo=UTC)  # 23:30 in New York

    def why(items, now):
        return conditions.unmet(db, h, items, now)

    assert why([{"kind": "sun", "state": "up"}], noon) is None
    assert why([{"kind": "sun", "state": "up"}], night) == "the sun is down"
    late = {"kind": "time", "after": "22:00", "before": "06:00"}
    assert why([late], night) is None  # over midnight
    assert why([late], noon) == "it is not between 22:00 and 06:00"
    assert why([{"kind": "away_mode", "state": "on"}], noon) == "Away Mode is off"
    assert why([{"kind": "someone_home", "state": "no"}], noon) == "someone is home"
    gone = {"kind": "person", "id": person.id, "state": "away"}
    assert why([gone], noon) == "Ann is home"
    clear = {"kind": "input", "id": card.id, "state": "clear"}
    assert why([clear], noon) == "Alarm relay is triggered"
    assert why([{**clear, "state": "triggered"}], noon) is None
    db.delete(card)
    db.commit()
    assert why([clear], noon) == "an input in its conditions was removed"


def test_a_scene_runs_only_when_its_conditions_hold(
    client, db, owner, login, csrf, make_device
):
    lamp = make_device(owner.home_id, name="Lamp")
    assert login(client, owner).status_code == 200
    h = owner.home_id
    body = {
        "name": "Away lights",
        "steps": [step(lamp, "turn_on")],
        "conditions": [{"kind": "away_mode", "state": "on"}],
    }
    r = client.post(base(h, "/scenes"), json=body, headers=csrf(client))
    assert r.status_code == 201, r.text
    made = r.json()
    assert made["conditions"] == [{"kind": "away_mode", "state": "on"}]
    bad = {**body, "conditions": [{"kind": "person", "id": "x", "state": "home"}]}
    r = client.post(base(h, "/scenes"), json=bad, headers=csrf(client))
    assert r.status_code == 422 and "no such person" in r.text
    run = base(h, f"/scenes/{made['id']}/run")
    r = client.post(run, headers=csrf(client))
    assert r.json() == {"done": 0, "failed": [], "skipped": "Away Mode is off"}
    assert state(db, lamp).get("on") is not True
    automation.save_settings(db, h, {"paused": True})
    assert client.post(run, headers=csrf(client)).json()["done"] == 1
    assert state(db, lamp)["on"] is True


def test_away_mode_schedules_run_while_the_rest_pause(
    client, db, owner, login, csrf, make_device
):
    lamp = make_device(owner.home_id, name="Lamp")
    porch = make_device(owner.home_id, name="Porch")
    assert login(client, owner).status_code == 200
    h = owner.home_id

    def schedule(name, device, only):
        r = client.post(
            base(h, "/schedules"),
            json={
                "name": name,
                "trigger": {"kind": "time", "at": "19:00"},
                "days": [0, 1, 2, 3, 4, 5, 6],
                "steps": [step(device, "turn_on")],
                "conditions": only,
            },
            headers=csrf(client),
        )
        assert r.status_code == 201, r.text
        return r.json()["id"]

    away = schedule("Fake being home", lamp, [{"kind": "away_mode", "state": "on"}])
    usual = schedule("Porch", porch, [])
    automation.save_settings(db, h, {"paused": True})
    now = datetime.now(UTC)
    for item in db.query(Schedule):
        item.next_run_at = now - timedelta(minutes=1)
    db.commit()
    assert automation.run_due(db, now) == 1
    db.expire_all()
    assert state(db, lamp)["on"] is True and state(db, porch).get("on") is not True
    assert db.get(Schedule, usual).last_result == "Skipped: schedules are paused"
    assert db.get(Schedule, away).last_result.startswith("Done")
    # Away Mode off: the away schedule is skipped and says why.
    automation.save_settings(db, h, {"paused": False})
    for item in db.query(Schedule):
        item.next_run_at = now - timedelta(minutes=1)
    db.commit()
    automation.run_due(db, now)
    db.expire_all()
    assert db.get(Schedule, away).last_result == "Skipped: Away Mode is off"


def test_a_schedules_scene_with_conditions_leaves_its_own_steps(db, owner, make_device):
    h = owner.home_id
    lamp = make_device(h, name="Lamp")
    porch = make_device(h, name="Porch")
    scene = Scene(
        home_id=h,
        name="Only with someone home",
        steps=json.dumps([step(lamp, "turn_on")]),
        conditions=json.dumps([{"kind": "someone_home", "state": "yes"}]),
    )
    db.add(scene)
    db.commit()
    schedule = Schedule(
        home_id=h,
        name="Evening",
        trigger=json.dumps({"kind": "time", "at": "19:00"}),
        scene_id=scene.id,
        steps=json.dumps([step(porch, "turn_on")]),
    )
    db.add(schedule)
    db.commit()
    assert presence.someone_home(db, h) is False
    result = automation.run_schedule(db, schedule, None, "test")
    assert result["done"] == 1
    assert state(db, porch)["on"] is True and state(db, lamp).get("on") is not True
    schedule.steps = "[]"
    db.commit()
    result = automation.run_schedule(db, schedule, None, "test")
    assert result["skipped"] == "its scene: no one is home"


def test_ui_only_when(open_page, db, owner, make_device):
    make_device(owner.home_id, name="Porch light")
    page = open_page()
    _ui.ui_login(page, owner)
    page.get_by_test_id("nav-schedules").click()
    page.get_by_test_id("scene-new").click()
    editor = page.get_by_test_id("scene-editor")
    editor.get_by_test_id("scene-name").fill("Away lights")
    editor.get_by_test_id("condition-add").select_option("away_mode")
    editor.get_by_test_id("condition-state").select_option("on")
    editor.get_by_test_id("condition-add").select_option("time")
    editor.get_by_test_id("condition-after").fill("18:00")
    editor.get_by_test_id("condition-before").fill("23:00")
    editor.get_by_test_id("scene-editor-save").click()
    card = page.get_by_test_id("scene-card")
    expect(card.get_by_test_id("only-when")).to_have_text(
        "Only when Away Mode is on, between 18:00 and 23:00"
    )
    db.expire_all()
    saved = json.loads(db.query(Scene).one().conditions)
    assert saved == [
        {"kind": "away_mode", "state": "on"},
        {"kind": "time", "after": "18:00", "before": "23:00"},
    ]
    card.get_by_test_id("scene-run").click()
    expect(page.get_by_test_id("status")).to_contain_text(
        "Away lights did not run: Away Mode is off"
    )
    # Changing it keeps the conditions; one removed is gone.
    card.get_by_test_id("scene-edit").click()
    editor = page.get_by_test_id("scene-editor")
    expect(editor.get_by_test_id("condition-row")).to_have_count(2)
    editor.get_by_test_id("condition-remove").first.click()
    editor.get_by_test_id("scene-editor-save").click()
    expect(page.get_by_test_id("only-when")).to_have_text(
        "Only when between 18:00 and 23:00"
    )
