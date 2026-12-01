# Sonos speakers and announcements

Sonos speakers are controlled on the home network (UPnP, port 1400), with
no Sonos account. The server must be on that network (installed directly,
or Docker with host networking: deploy/docker-compose.host.yml), for both
finding the speakers and announcements.

## Adding them

Settings › Integrations: turn on **Sonos**, then **Find speakers on my
network** (an SSDP search), or **Add by address** with a speaker's IP. Each
speaker is named and put in a room after its Sonos room. Its card shows
what it plays, **Play** / **Pause**, its volume, and **Announce**.

## Announcements

An announcement plays a chime, then the words, and then what was playing
comes back (the same track and place in the queue, or the station, at the
volume it had). It can be:

- typed on the speaker's card (**Announce**);
- a scene step: the speaker, **Announce**, the words, **Chime first**;
  any way a scene runs: pressed, a schedule, an input (an alarm relay, a
  Zigbee sensor), someone arriving or leaving, or a doorbell (below);
- **Test announcement** in the Sonos panel.

### The words: Piper

[Piper](https://github.com/rhasspy/piper) turns the words into speech on
this server (nothing goes to the internet once its voice is downloaded).
It runs as its own small container beside the app:

    deploy/linux/smarthome piper-setup

Then in Settings › Integrations › Sonos (admins), **Piper server**:
`127.0.0.1` when the app uses host networking (the script says which), or
`piper` otherwise; port 10200. Without Piper, announcements play the chime
only. `smarthome piper-remove` takes it away again. The voice is
`en_US-lessac-medium` (change it in deploy/docker-compose.piper.yml:
[the voices](https://rhasspy.github.io/piper-samples/)).

By hand (not using the script):

    docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.piper.yml up -d

### How the speaker gets the sound

The app makes one WAV (the chime, then the words) and serves it over plain
HTTP on port **8010** of this server (`ANNOUNCE_PORT` in deploy/.env to
change it), at a random address that works for 5 minutes. Speakers do not
accept the app's own HTTPS certificate, hence the separate port; nothing
else is served there. A firewall on the server must let the speakers reach
that port (`sudo firewall-cmd --permanent --add-port=8010/tcp && sudo
firewall-cmd --reload` on Rocky Linux).

### The doorbell

Settings › Admin › Schedules and Scenes: **When a doorbell rings (Google
Nest), run** a scene, for example one that announces "Someone is at the
front door" on the kitchen speaker. (Its own "Only when" conditions still
apply, so it can stay quiet at night.)

## Notes

- A speaker that is grouped with others: announce on the group's main
  speaker (the one whose name the group shows), or the group splits for
  the announcement and comes back together after.
- Music from a TV (HDMI) or line-in comes back after too.

`backend/app/integrations/sonos.py`, `backend/app/sonos_home.py`,
`backend/app/announce.py`, `backend/app/speaker.py`,
`backend/app/routes/sonos.py`, `web/js/sonos.js`, `web/js/speaker.js`,
`deploy/docker-compose.piper.yml`.
