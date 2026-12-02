"""Sonos speakers: found or added by address, read each pass, play, pause
and volume, and announcements: a chime, then the words from Piper (the
Wyoming protocol), served to the speaker over plain HTTP, after which what
was playing comes back. A doorbell can run a scene (an announcement)."""

import io
import json
import re
import socket
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests
from cryptography.fernet import Fernet
from playwright.sync_api import expect

from app import announce, automation, features, nest_home, sonos_home
from app.integrations import sonos
from app.models import Device, Scene
from app.speaker import SpeakerError, speaker_state
from tests import test_ui as _ui
from tests.test_nest import event


class FakeSonos:
    """A speaker on 127.0.0.1:1400 that notes each SOAP action."""

    def __init__(self):
        self.actions = []
        self.transport = "PLAYING"
        self.volume = 22
        self.current = ""
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = (
                    "<root><device><roomName>Kitchen</roomName><modelName>Sonos One</modelName>"
                    "<UDN>uuid:RINCON_000E58AABBCC01400</UDN></device></root>"
                ).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                action = self.headers["SOAPACTION"].split("#")[1].strip('"')
                args = dict(re.findall(r"<(\w+)>([^<]*)</\1>", body))
                fake.actions.append((action, args))
                reply = {
                    "GetTransportInfo": f"<CurrentTransportState>{fake.transport}</CurrentTransportState>",
                    "GetVolume": f"<CurrentVolume>{fake.volume}</CurrentVolume>",
                    "GetMediaInfo": "<CurrentURI>x-rincon-queue:RINCON_1#0</CurrentURI><CurrentURIMetaData></CurrentURIMetaData>",
                    "GetPositionInfo": "<Track>3</Track><RelTime>0:01:10</RelTime><TrackMetaData>&lt;dc:title&gt;Song&lt;/dc:title&gt;</TrackMetaData>",
                }.get(action, "")
                if action == "SetAVTransportURI":
                    fake.current = args.get("CurrentURI", "")
                    if "announce" in fake.current:
                        fake.clip = requests.get(fake.current, timeout=5).content
                if action == "Play":  # the clip is short: over at once
                    fake.transport = (
                        "STOPPED" if "announce" in fake.current else "PLAYING"
                    )
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    f"<s:Envelope><s:Body>{reply}</s:Body></s:Envelope>".encode()
                )

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)  # a free port
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def names(self):
        return [a for a, _ in self.actions]

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class FakePiper:
    """A Wyoming server: audio-start, two chunks (data_length style), audio-stop."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        self.asked = []
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                self.asked.append(json.loads(conn.makefile("rb").readline()))

                def send(kind, data, payload=b"", conn=conn):
                    body = json.dumps(data).encode()
                    head = {
                        "type": kind,
                        "data_length": len(body),
                        "payload_length": len(payload),
                    }
                    conn.sendall(json.dumps(head).encode() + b"\n" + body + payload)

                send("audio-start", {"rate": 16000, "width": 2, "channels": 1})
                send("audio-chunk", {"rate": 16000}, b"\x01\x00" * 800)
                send("audio-chunk", {"rate": 16000}, b"\x02\x00" * 800)
                send("audio-stop", {})

    def stop(self):
        self.sock.close()


@pytest.fixture
def speaker(monkeypatch):
    fake = FakeSonos()
    monkeypatch.setattr(sonos, "PORT", fake.port)
    yield fake
    fake.stop()


@pytest.fixture
def clip_port(monkeypatch):
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    monkeypatch.setenv("ANNOUNCE_PORT", str(port))
    monkeypatch.setenv("ANNOUNCE_BIND", "127.0.0.1")
    monkeypatch.setattr(announce, "_server", None)
    yield port
    if announce._server is not None:
        announce._server.shutdown()
        announce._server.server_close()


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv("SECRETS_KEY", Fernet.generate_key().decode())


def test_speaker_commands_are_checked():
    assert speaker_state({}, "play", {}) == {"playing": True}
    assert (
        speaker_state({"playing": True}, "set_volume", {"volume": 30})["volume"] == 30
    )
    assert speaker_state({"volume": 5}, "announce", {"text": "Hi"}) == {"volume": 5}
    for command, payload in (
        ("set_volume", {"volume": 101}),
        ("announce", {"text": "x" * 301}),
        ("announce", {"text": "", "chime": False}),
        ("announce", {"text": "Hi", "volume": 2}),
        ("announce", {"words": "Hi"}),
        ("shuffle", {}),
    ):
        with pytest.raises(SpeakerError):
            speaker_state({}, command, payload)


def test_the_clip_is_a_chime_then_the_words():
    piper = FakePiper()
    try:
        body = announce.clip("Someone is at the door", True, ("127.0.0.1", piper.port))
    finally:
        piper.stop()
    assert piper.asked == [
        {"type": "synthesize", "data": {"text": "Someone is at the door"}}
    ]
    with wave.open(io.BytesIO(body)) as read:
        assert (read.getframerate(), read.getnchannels(), read.getsampwidth()) == (
            16000,
            1,
            2,
        )
        frames = read.readframes(read.getnframes())
    assert frames.endswith(b"\x02\x00" * 800)
    chime_and_pause = len(announce.chime(16000)) + len(announce.silence(0.25, 16000))
    assert len(frames) == chime_and_pause + 3200
    # No Piper: the chime alone.
    assert announce.seconds_of(announce.clip("Hello", True, None)) == pytest.approx(
        1.08, abs=0.01
    )
    with pytest.raises(announce.AnnounceError):
        announce.clip("Hello", False, ("127.0.0.1", 1))  # nothing there


def test_sonos_added_read_commanded_and_announcing(
    client, db, owner, login, csrf, speaker, clip_port, key
):
    h = owner.home_id
    features.set_integration(db, h, "sonos", True, None, None)
    assert login(client, owner).status_code == 200
    base = f"/api/v1/homes/{h}/integrations/sonos"
    r = client.post(base + "/devices", json={"host": "127.0.0.1"}, headers=csrf(client))
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "Kitchen"
    device = db.query(Device).filter_by(integration="sonos").one()
    assert (device.type, device.external_id, device.room) == (
        "speaker",
        "RINCON_000E58AABBCC01400",
        "Kitchen",
    )
    assert sonos_home.refresh(db, h) == 1
    db.refresh(device)
    assert json.loads(device.state) == {"playing": True, "volume": 22, "title": "Song"}

    def command(name, **payload):
        return client.post(
            f"/api/v1/homes/{h}/devices/{device.id}/command",
            json={"command": name, "payload": payload},
            headers=csrf(client),
        )

    assert command("pause").status_code == 200
    assert command("set_volume", volume=35).status_code == 200
    assert speaker.actions[-2:] == [
        ("Pause", {"InstanceID": "0"}),
        ("SetVolume", {"InstanceID": "0", "Channel": "Master", "DesiredVolume": "35"}),
    ]
    speaker.actions.clear()
    r = client.put(base + "/settings", json={"volume": 50}, headers=csrf(client))
    assert r.json() == {"piper_host": None, "piper_port": 10200, "volume": 50}
    assert command("announce", text="Dinner is ready").status_code == 200
    for _ in range(50):  # it plays in the background
        if speaker.names()[-1:] == ["Play"] and "Seek" in speaker.names():
            break
        time.sleep(0.1)
    names = speaker.names()
    assert names[:4] == [
        "GetMediaInfo",
        "GetPositionInfo",
        "GetTransportInfo",
        "GetVolume",
    ]
    assert speaker.actions[4] == (
        "SetVolume",
        {"InstanceID": "0", "Channel": "Master", "DesiredVolume": "50"},
    )
    assert names[5:7] == ["SetAVTransportURI", "Play"]
    clip_url = speaker.actions[5][1]["CurrentURI"]
    assert clip_url.startswith(f"http://127.0.0.1:{clip_port}/announce/")
    assert speaker.clip[:4] == b"RIFF"  # the chime (no Piper set)
    # Then back as it was: the volume, the queue at track 3, 1:10, playing.
    tail = speaker.actions[names.index("SetAVTransportURI", 6) - 1 :]
    assert tail[0] == (
        "SetVolume",
        {"InstanceID": "0", "Channel": "Master", "DesiredVolume": "22"},
    )
    assert tail[1][1]["CurrentURI"] == "x-rincon-queue:RINCON_1#0"
    assert [a[1].get("Target") for a in tail[2:4]] == ["3", "0:01:10"]
    assert tail[-1][0] == "Play"
    # The clip is gone for anyone without its address.
    assert (
        requests.get(
            f"http://127.0.0.1:{clip_port}/announce/nope.wav", timeout=5
        ).status_code
        == 404
    )


def test_a_doorbell_runs_its_scene(
    client, db, owner, login, csrf, make_device, monkeypatch
):
    h = owner.home_id
    lamp = make_device(h, name="Porch")
    bell = Device(
        home_id=h,
        integration="google_nest",
        external_id="BELL9",
        type="camera",
        name="Front door",
        capabilities="{}",
        state="{}",
        online=True,
    )
    db.add(bell)
    scene = Scene(
        home_id=h,
        name="Doorbell",
        steps=json.dumps(
            [{"kind": "device", "id": lamp, "command": "turn_on", "payload": {}}]
        ),
    )
    db.add(scene)
    db.commit()
    assert login(client, owner).status_code == 200
    r = client.put(
        f"/api/v1/homes/{h}/automation/settings",
        json={"doorbell_scene_id": "nope"},
        headers=csrf(client),
    )
    assert r.status_code == 422
    r = client.put(
        f"/api/v1/homes/{h}/automation/settings",
        json={"doorbell_scene_id": scene.id},
        headers=csrf(client),
    )
    assert r.json()["doorbell_scene_id"] == scene.id
    monkeypatch.setattr(nest_home, "_seen_events", {})
    nest_home.handle(db, h, event("BELL9", "DoorbellChime.Chime", "ring-1")["event"])
    db.expire_all()
    assert json.loads(db.get(Device, lamp).state)["on"] is True
    assert automation.settings_for(db, h).doorbell_scene_id == scene.id


def test_ui_sonos_card_panel_and_announce_step(open_page, db, owner, speaker, key):
    h = owner.home_id
    features.set_integration(db, h, "sonos", True, None, None)
    db.add(
        Device(
            home_id=h,
            integration="sonos",
            external_id="RINCON_1",
            type="speaker",
            name="Kitchen",
            capabilities=json.dumps({"host": "127.0.0.1"}),
            state=json.dumps({"playing": False, "volume": 20, "title": "Song"}),
            online=True,
        )
    )
    db.commit()
    page = open_page()
    _ui.ui_login(page, owner)
    card = page.locator('[data-testid="device-card"][data-device-type="speaker"]')
    expect(card.get_by_test_id("speaker-title")).to_have_text("Song")
    card.get_by_test_id("speaker-play").click()
    expect(page.get_by_test_id("status")).not_to_have_attribute("data-kind", "error")
    for _ in range(30):
        if "Play" in speaker.names():
            break
        time.sleep(0.1)
    assert "Play" in speaker.names()
    panel = _ui.go_settings(page, "integrations").get_by_test_id("sonos")
    expect(panel.get_by_test_id("sonos-devices")).to_contain_text("Kitchen · 127.0.0.1")
    panel.get_by_test_id("sonos-piper-host").fill("127.0.0.1")
    panel.get_by_test_id("sonos-settings-save").click()
    expect(page.get_by_test_id("status")).to_contain_text("Sonos settings saved")
    # A scene step: announce, with the chime.
    page.get_by_test_id("nav-schedules").click()
    page.get_by_test_id("scene-new").click()
    editor = page.get_by_test_id("scene-editor")
    editor.get_by_test_id("scene-name").fill("Doorbell")
    editor.get_by_test_id("step-command").select_option("announce")
    editor.get_by_test_id("step-announce-text").fill("Someone is at the door")
    editor.get_by_test_id("scene-editor-save").click()
    expect(page.get_by_test_id("scene-card")).to_contain_text("Doorbell")
    db.expire_all()
    steps = json.loads(db.query(Scene).one().steps)
    assert steps[0]["command"] == "announce"
    assert steps[0]["payload"] == {"text": "Someone is at the door", "chime": True}


def test_the_same_announcement_is_made_once(monkeypatch):
    """A scene announcing on several speakers asks Piper once."""
    asked = []

    def speak(host, port, text):
        asked.append(text)
        return b"\x00\x00" * 100, 16000

    monkeypatch.setattr(announce, "speak", speak)
    monkeypatch.setattr(announce, "_made", {})
    piper = ("127.0.0.1", 10200)
    first = announce.clip("Dinner", True, piper)
    assert announce.clip("Dinner", True, piper) == first
    announce.clip("Dinner", False, piper)
    assert asked == ["Dinner", "Dinner"]
