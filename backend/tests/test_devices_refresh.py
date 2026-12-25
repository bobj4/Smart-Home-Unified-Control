"""Refresh on the Devices page: every integration is asked for its devices'
state now (not at the next pass), and what could not be read is said. And
the integrations' search buttons are all called Find Devices."""

import json
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from app import features, integration_status, refresh
from app.models import Device
from app.routes import devices as devices_routes
from tests import test_ui as _ui

WEB = Path(__file__).resolve().parents[2] / "web" / "js"


@pytest.fixture
def passes(monkeypatch):
    """The home passes Refresh runs (none really reads an integration)."""
    seen = []
    monkeypatch.setattr(
        refresh,
        "refresh_home",
        lambda db, home_id, forced=False: seen.append((home_id, forced)),
    )
    devices_routes._refreshed_at.clear()
    integration_status.clear()
    yield seen
    devices_routes._refreshed_at.clear()
    integration_status.clear()


def test_refresh_reads_now_and_not_twice_in_a_row(
    client, db, owner, login, csrf, passes
):
    assert login(client, owner).status_code == 200
    url = f"/api/v1/homes/{owner.home_id}/devices/refresh"
    assert client.post(url).status_code == 403  # no CSRF token
    r = client.post(url, headers=csrf(client))
    assert r.status_code == 200 and r.json() == {"refreshed": True, "problems": []}
    assert passes == [(owner.home_id, True)]  # forced: Cync too
    r = client.post(url, headers=csrf(client))
    assert r.json()["refreshed"] is False and len(passes) == 1


def test_refresh_says_what_could_not_be_read(client, db, owner, login, csrf, passes):
    features.set_integration(db, owner.home_id, "cync", True, None, None)
    integration_status.failed(
        owner.home_id, "cync", "Cync refused the login: log in again"
    )
    integration_status.failed(owner.home_id, "hue", "the bridge did not answer")  # off
    assert login(client, owner).status_code == 200
    r = client.post(
        f"/api/v1/homes/{owner.home_id}/devices/refresh", headers=csrf(client)
    )
    [problem] = r.json()["problems"]
    assert problem["integration"] == "GE Cync"
    assert problem["reason"] == "Cync refused the login: log in again"


def test_only_people_logged_in(new_client, owner, passes):
    r = new_client().post(f"/api/v1/homes/{owner.home_id}/devices/refresh")
    assert r.status_code in (401, 403) and passes == []


def test_forced_reads_cync_sooner_but_not_on_every_press(db, owner, monkeypatch):
    from app import cync_home

    reads = []
    monkeypatch.setattr(cync_home, "sync", lambda db_, home_id: reads.append(home_id))
    features.set_integration(db, owner.home_id, "cync", True, None, None)
    refresh._cync_read_at.pop(owner.home_id, None)
    assert refresh.refresh_cync(db, owner.home_id, now=1000)
    assert not refresh.refresh_cync(db, owner.home_id, now=1060)  # the pass waits
    assert refresh.refresh_cync(db, owner.home_id, now=1060, forced=True)
    assert not refresh.refresh_cync(db, owner.home_id, now=1070, forced=True)
    assert len(reads) == 2
    refresh._cync_read_at.pop(owner.home_id, None)


def test_refresh_home_runs_every_integration(db, owner, monkeypatch):
    seen = []
    for name in ("refresh_tvs", "refresh_rheem"):
        monkeypatch.setattr(refresh, name, lambda db_, home_id, n=name: seen.append(n))
    monkeypatch.setattr(
        refresh, "refresh_cync", lambda db_, home_id, forced=False: seen.append(forced)
    )
    refresh.refresh_home(db, owner.home_id, forced=True)
    assert seen == ["refresh_tvs", "refresh_rheem", True]


def test_ui_refresh_button(open_page, db, owner, make_device, passes):
    lamp = make_device(owner.home_id, name="Porch")
    page = open_page()
    _ui.ui_login(page, owner)
    card = page.locator('[data-testid="device-card"]', has_text="Porch")
    expect(card).to_be_visible()
    # Something changes the light where the page cannot see it.
    toggle = card.get_by_test_id("power-toggle")
    expect(toggle).to_have_attribute("aria-pressed", "false")
    db.get(Device, lamp).state = json.dumps({"on": True, "brightness": 40})
    db.commit()
    button = page.get_by_test_id("devices-refresh")
    expect(button).to_have_text("Refresh")
    button.click()
    expect(page.get_by_test_id("status")).to_contain_text("Devices refreshed.")
    expect(toggle).to_have_attribute("aria-pressed", "true")
    assert passes == [(owner.home_id, True)]


def test_find_devices_everywhere():
    """Each integration's search button says Find Devices."""
    for name in ("cync", "rheem", "nest", "hue", "sonos", "tv-scan"):
        assert "text: 'Find Devices'" in (WEB / f"{name}.js").read_text(
            encoding="utf-8"
        ), name
    lan = (WEB / "lan-lights.js").read_text(encoding="utf-8")
    assert len(re.findall(r"'Find Devices'\]", lan)) == 3  # WiZ, Govee, Shelly
    everything = "".join(p.read_text(encoding="utf-8") for p in WEB.glob("*.js"))
    for old in (
        "Find lights and plugs",
        "Find water heaters",
        "Find lights again",
        "Find speakers on my network",
        "Find lights on my network",
        "Find Shelly devices",
    ):
        assert old not in everything
