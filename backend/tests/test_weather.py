"""Weather stations: Ecowitt and Ambient Weather uploads (HTTP), Tempest
broadcasts (UDP), read into sensor cards once an admin adds the station;
leak sensors alert and work as condition inputs; stations not heard go
offline."""

import json
import socket
import time
import urllib.error
import urllib.request
from datetime import timedelta

import pytest
from playwright.sync_api import expect

from app import alerts, conditions, features, weather_home, weather_watch
from app.models import Device, utcnow
from app.weather_stations import (
    AMBIENT,
    ECOWITT,
    TEMPEST,
    format_part,
    parse_push,
    parse_tempest,
)
from tests import test_ui as _ui

ECOWITT_FIELDS = {
    "PASSKEY": "6C777E402A6306CF5C6DB52A47C37DAA",
    "stationtype": "GW2000A_V3.2.4",
    "model": "GW2000A",
    "dateutc": "2026-12-16 05:00:00",
    "tempinf": "70.9",
    "humidityin": "30",
    "baromrelin": "30.316",
    "baromabsin": "30.523",
    "tempf": "50.0",
    "humidity": "86",
    "winddir": "261",
    "windspeedmph": "5.0",
    "windgustmph": "8.1",
    "maxdailygust": "12.3",
    "rainratein": "0.10",
    "dailyrainin": "0.50",
    "solarradiation": "58.48",
    "uv": "1",
    "temp1f": "68.0",
    "humidity1": "45",
    "soilmoisture1": "54",
    "tf_ch1": "47.84",
    "leak_ch1": "0",
    "pm25_ch1": "12.0",
    "pm25_avg_24h_ch1": "9.5",
    "lightning_num": "0",
}
TEMPEST_OBS = {
    "serial_number": "ST-00000512",
    "type": "obs_st",
    "hub_sn": "HB-00013030",
    "obs": [
        [1588948614, 0.18, 2.0, 3.0, 144, 6, 1017.57, 22.37, 50.26, 328, 0.03, 3]
        + [0.5, 1, 8, 2, 2.41, 1]
    ],
    "firmware_revision": 129,
}


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def listening(monkeypatch):
    """The listeners on free ports of 127.0.0.1, no pacing."""
    monkeypatch.setenv("WEATHER_PORT", str(free_port()))
    monkeypatch.setenv("TEMPEST_PORT", str(free_port(socket.SOCK_DGRAM)))
    monkeypatch.setenv("WEATHER_BIND", "127.0.0.1")
    monkeypatch.setattr(weather_watch, "MIN_SECONDS", 0.0)
    weather_home.clear_heard()
    weather_watch.ensure(True, True)
    yield
    weather_watch.stop_all()
    weather_home.clear_heard()


def push(fields, method="POST", path=weather_watch.PUSH_PATH):
    url = f"http://127.0.0.1:{weather_watch.push_port()}"
    text = "&".join(f"{k}={v}" for k, v in fields.items()).replace(" ", "+")
    if method == "POST":
        request = urllib.request.Request(url + path, data=text.encode(), method="POST")
    else:
        request = urllib.request.Request(f"{url}{path}{text}", method="GET")
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:  # noqa: S310 (a test, to 127.0.0.1)
            return answer.status
    except urllib.error.HTTPError as error:
        return error.code


def broadcast(message):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
        out.sendto(
            json.dumps(message).encode(), ("127.0.0.1", weather_watch.tempest_port())
        )


def wait_for(check, seconds=10):
    until = time.time() + seconds
    while time.time() < until:
        if check():
            return True
        time.sleep(0.05)
    return False


def cards(db, integration):
    db.expire_all()
    found = db.query(Device).filter_by(integration=integration).all()
    return {d.external_id.partition(":")[2] or "main": d for d in found}


def state(device):
    return json.loads(device.state)


# ------------------------------------------------------------ reading


def test_ecowitt_upload_read():
    report = parse_push(ECOWITT_FIELDS)
    assert (report.integration, report.key, report.model) == (
        ECOWITT,
        "6C777E402A6306CF5C6DB52A47C37DAA",
        "GW2000A",
    )
    assert sorted(report.parts) == [
        "aq1",
        "ch1",
        "indoor",
        "leak1",
        "main",
        "probe1",
        "soil1",
    ]
    outdoor = format_part(report.parts["main"], "imperial")
    assert outdoor == {
        "temperature": "50.0 °F",
        "humidity": "86%",
        "dew_point": "46.0 °F",
        "wind": "5.0 mph",
        "wind_from": "W (261°)",
        "gust": "8.1 mph",
        "gust_today": "12.3 mph",
        "rain_rate": "0.10 in/h",
        "rain_today": "0.50 in",
        "pressure": "30.32 inHg",
        "uv": "1",
        "solar": "58 W/m²",
        "lightning_today": "0",
    }
    metric = format_part(report.parts["main"], "metric")
    assert metric["temperature"] == "10.0 °C"
    assert metric["wind"] == "8.0 km/h"
    assert metric["rain_today"] == "12.7 mm"
    assert metric["pressure"] == "1026.6 hPa"
    assert format_part(report.parts["leak1"], "imperial") == {
        "input": "Clear",
        "label": "Dry",
    }
    assert format_part(report.parts["soil1"], "metric") == {"moisture": "54%"}
    assert format_part(report.parts["probe1"], "metric") == {"temperature": "8.8 °C"}
    assert format_part(report.parts["aq1"], "metric") == {
        "pm2_5": "12 µg/m³",
        "pm2_5_24h": "10 µg/m³",
    }
    # Not a station: nothing.
    assert parse_push({"tempf": "50"}) is None
    broken = parse_push({**ECOWITT_FIELDS, "tempf": "nan", "humidity": "x"})
    assert "temperature" not in format_part(broken.parts["main"], "metric")


def test_ambient_and_wunderground_uploads_read():
    ambient = parse_push(
        {
            "PASSKEY": "AA:BB",
            "stationtype": "AMBWeatherV4.3.4",
            "tempf": "32.0",
            "hourlyrainin": "0.2",
            "leak2": "1",
            "soilhum3": "40",
            "soiltemp3f": "41.0",
            "pm25_in": "7",
        }
    )
    assert ambient.integration == AMBIENT
    assert format_part(ambient.parts["main"], "metric")["rain_rate"] == "5.1 mm/h"
    assert format_part(ambient.parts["leak2"], "metric") == {
        "input": "Triggered",
        "label": "Leak",
    }
    assert format_part(ambient.parts["soil3"], "metric") == {
        "moisture": "40%",
        "temperature": "5.0 °C",
    }
    assert "aq_in" in ambient.parts
    # The Weather Underground way: ID and PASSWORD.
    wu = parse_push({"ID": "KXX123", "PASSWORD": "x", "tempf": "60"})
    assert (wu.integration, wu.key) == (ECOWITT, "KXX123")
    assert (
        weather_watch.query_of("/data/report&PASSKEY=1&tempf=2") == "PASSKEY=1&tempf=2"
    )
    assert weather_watch.query_of("/data/report/?PASSKEY=1") == "PASSKEY=1"
    assert weather_watch.query_of("/") == ""
    with pytest.raises(ValueError):
        weather_watch.fields_of("&".join(f"f{n}=1" for n in range(400)))


def test_tempest_read():
    report = parse_tempest(TEMPEST_OBS)
    assert (report.integration, report.key) == (TEMPEST, "ST-00000512")
    assert (report.rain_mm, report.strikes) == (0.5, 2)
    shown = format_part(report.parts["main"], "metric")
    assert shown["temperature"] == "22.4 °C"
    assert shown["wind"] == "7.2 km/h" and shown["gust"] == "10.8 km/h"
    assert shown["station_pressure"] == "1017.6 hPa"
    assert shown["precipitation"] == "Rain"
    assert shown["lightning_distance"] == "8 km"
    assert shown["battery"] == "2.41 V"
    assert parse_tempest({**TEMPEST_OBS, "type": "rapid_wind"}) is None
    assert parse_tempest({"type": "obs_st", "obs": [[1]]}) is None
    assert parse_tempest(["not", "a", "message"]) is None


def test_only_the_home_network():
    assert weather_watch.at_home("192.168.1.20")
    assert weather_watch.at_home("10.0.0.5")
    assert weather_watch.at_home("127.0.0.1")
    assert weather_watch.at_home("::ffff:192.168.1.20")
    assert not weather_watch.at_home("8.8.8.8")
    assert not weather_watch.at_home("testclient")


# ------------------------------------------------------------ end to end


def test_ecowitt_station_heard_added_and_shown(
    client, new_client, db, owner, make_user, login, csrf, listening, monkeypatch
):
    h = owner.home_id
    url = f"/api/v1/homes/{h}/integrations/weather/ecowitt"
    assert push(ECOWITT_FIELDS) == 200  # nobody added it: only heard
    assert cards(db, ECOWITT) == {}
    assert login(client, owner).status_code == 200
    key = ECOWITT_FIELDS["PASSKEY"]
    body = {"key": key, "name": "Back yard", "units": "imperial"}
    r = client.post(f"{url}/stations", json=body, headers=csrf(client))
    assert r.status_code == 409  # the integration is off
    features.set_integration(db, h, ECOWITT, True, None, None)
    info = client.get(url).json()
    assert info["port"] == weather_watch.push_port()
    assert info["listening"] == {"on": True, "problem": None}
    assert [x["model"] for x in info["heard"]] == ["GW2000A"]
    assert info["heard"][0]["address"] == "127.0.0.1"
    r = client.post(
        f"{url}/stations", json={**body, "key": "nope"}, headers=csrf(client)
    )
    assert r.status_code == 404
    r = client.post(f"{url}/stations", json=body, headers=csrf(client))
    assert r.status_code == 200, r.text
    assert r.json()["heard"] == [] and r.json()["stations"][0]["name"] == "Back yard"
    # A member may not.
    member = make_user(h, role="member")
    other = new_client()
    assert login(other, member).status_code == 200
    assert other.get(url).status_code == 403
    # Its next report: the cards.
    sent = []
    real = alerts.deliver

    def noting(db_, home, kind, title, text, tag, keep=True):
        sent.append((kind, title))
        return real(db_, home, kind, title, text, tag, keep)

    monkeypatch.setattr(alerts, "deliver", noting)
    assert push(ECOWITT_FIELDS) == 200
    found = cards(db, ECOWITT)
    assert sorted(found) == ["aq1", "ch1", "indoor", "leak1", "main", "probe1", "soil1"]
    assert found["main"].name == "Back yard"
    assert found["ch1"].name == "Back yard Channel 1"
    assert state(found["main"])["temperature"] == "50.0 °F"
    assert state(found["indoor"]) == {"temperature": "70.9 °F", "humidity": "30%"}
    assert state(found["leak1"])["label"] == "Dry" and sent == []
    # Water: an alert, once; and the leak card is a condition input.
    assert push({**ECOWITT_FIELDS, "leak_ch1": "1"}) == 200
    assert push({**ECOWITT_FIELDS, "leak_ch1": "1"}) == 200
    assert sent == [("leak", "Water: Back yard Leak 1")]
    leak = cards(db, ECOWITT)["leak1"]
    assert state(leak)["input"] == "Triggered"
    assert conditions._input_card(db, h, leak.id) is not None
    assert conditions._input_card(db, h, found["main"].id) is None
    # Metric, from its next report.
    station = found["main"]
    r = client.put(
        f"{url}/stations/{station.id}", json={"units": "metric"}, headers=csrf(client)
    )
    assert r.status_code == 200, r.text
    assert push(ECOWITT_FIELDS) == 200
    assert state(cards(db, ECOWITT)["main"])["temperature"] == "10.0 °C"
    # Added once only (here or in another home).
    weather_home._note_heard(parse_push(ECOWITT_FIELDS), "127.0.0.1")
    with pytest.raises(weather_home.WeatherError) as again:
        weather_home.add(db, h, ECOWITT, key, "Again", "metric")
    assert again.value.status_code == 409
    # Removed: all its cards.
    r = client.delete(f"{url}/stations/{station.id}", headers=csrf(client))
    assert r.status_code == 200 and r.json()["stations"] == []
    assert cards(db, ECOWITT) == {}


def test_ambient_get_upload_and_pacing(db, owner, listening, monkeypatch):
    fields = {"PASSKEY": "ABC123", "stationtype": "AMBWeatherV4.3.4", "tempf": "41"}
    assert push(fields, method="GET", path="/data/report&") == 200
    assert [h["key"] for h in weather_home.heard(AMBIENT)] == ["ABC123"]
    assert weather_home.heard(ECOWITT) == []
    assert push({"hello": "there"}) == 400
    monkeypatch.setattr(weather_watch, "MIN_SECONDS", 60.0)
    weather_watch._last.clear()
    assert push(fields, method="GET", path="/?") == 200
    assert push(fields, method="GET", path="/?") == 429


def test_tempest_broadcasts_add_up_the_day(client, db, owner, login, csrf, listening):
    h = owner.home_id
    features.set_integration(db, h, TEMPEST, True, None, None)
    broadcast({"type": "hub_status", "serial_number": "HB-00013030"})
    broadcast(TEMPEST_OBS)
    assert wait_for(lambda: weather_home.heard(TEMPEST))
    assert login(client, owner).status_code == 200
    url = f"/api/v1/homes/{h}/integrations/weather/tempest"
    r = client.post(
        f"{url}/stations",
        json={"key": "ST-00000512", "name": "Tempest", "units": "metric"},
        headers=csrf(client),
    )
    assert r.status_code == 200, r.text
    broadcast(TEMPEST_OBS)
    assert wait_for(lambda: "rain_today" in state(cards(db, TEMPEST)["main"]))
    broadcast(TEMPEST_OBS)
    assert wait_for(
        lambda: state(cards(db, TEMPEST)["main"]).get("rain_today") == "1.0 mm"
    )
    shown = state(cards(db, TEMPEST)["main"])
    assert shown["lightning_today"] == "4" and shown["temperature"] == "22.4 °C"
    # Not heard for ten minutes: offline.
    station = cards(db, TEMPEST)["main"]
    station.last_updated = utcnow() - timedelta(minutes=11)
    db.commit()
    weather_watch._since = utcnow() - timedelta(minutes=30)
    assert weather_home.refresh(db, h) == 1
    db.refresh(station)
    assert station.online is False


def test_listeners_follow_the_integrations(db, owner, monkeypatch):
    monkeypatch.setenv("WEATHER_PORT", str(free_port()))
    monkeypatch.setenv("TEMPEST_PORT", str(free_port(socket.SOCK_DGRAM)))
    monkeypatch.setenv("WEATHER_BIND", "127.0.0.1")
    assert weather_watch.wanted() == (False, False)
    features.set_integration(db, owner.home_id, AMBIENT, True, None, None)
    assert weather_watch.wanted() == (True, False)
    try:
        weather_watch.ensure(*weather_watch.wanted())
        assert weather_watch.listening(AMBIENT)["on"]
        assert not weather_watch.listening(TEMPEST)["on"]
    finally:
        weather_watch.stop_all()
    assert not weather_watch.listening(AMBIENT)["on"]
    assert weather_watch.started_at() is None


def test_ui_weather_station_added_and_card(open_page, db, owner, listening):
    features.set_integration(db, owner.home_id, ECOWITT, True, None, None)
    assert push(ECOWITT_FIELDS) == 200
    page = open_page()
    _ui.ui_login(page, owner)
    panel = _ui.go_settings(page, "integrations").get_by_test_id("weather-ecowitt")
    expect(panel.get_by_test_id("weather-setup")).to_contain_text("Port ")
    heard = panel.get_by_test_id("weather-heard")
    expect(heard).to_contain_text("GW2000A at 127.0.0.1")
    heard.get_by_test_id("weather-heard-name").fill("Back yard")
    heard.get_by_test_id("weather-heard-add").click()
    expect(page.get_by_test_id("status")).to_contain_text("Back yard added")
    expect(panel.get_by_test_id("weather-station")).to_contain_text("Back yard")
    expect(panel.get_by_test_id("weather-none-heard")).to_be_visible()
    assert push(ECOWITT_FIELDS) == 200
    page.get_by_test_id("nav-devices").click()
    card = page.locator('[data-testid="device-card"]', has_text="Back yard Channel 1")
    expect(card).to_contain_text("68.0 °F")
    leak = page.locator('[data-testid="device-card"]', has_text="Back yard Leak 1")
    expect(leak).to_contain_text("Dry")
