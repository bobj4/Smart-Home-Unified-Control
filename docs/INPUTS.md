# Inputs

An input is a contact that tells the app something happened: an alarm
panel's relay output, a door contact, a doorbell button, a leak sensor's dry
contact. Each input:

- shows as a sensor card ("Triggered" or "Clear", and since when);
- can run a scene when it triggers and another when it clears (say, flash
  every light until stopped, then turn them off);
- can alert (bell, email, phone): people choose "An input triggers" in My
  Account › Alerts;
- is noted in the Activity Log each time it changes.

Each kind is its own integration: **URL Inputs**, **MQTT Inputs** and
**Wired Inputs** (Settings › Integrations › Add integration). Its panel
there (admins) holds its settings and its inputs; **Test: trigger / Test:
clear** acts as if the input changed. Turning the integration off stops its
inputs (a URL input's address answers "not found"). Code: `backend/app/inputs.py`, `backend/app/input_watch.py`,
`backend/app/routes/inputs.py`, `web/js/inputs.js`.

## URL Inputs (network modules)

For anything that can call a web address when its input changes: Shelly
i4, Shelly Plus 1 / Plus Uni (input actions), ESPHome (`http_request`),
Node-RED, an alarm panel with an IP module.

Adding a URL input shows two secret addresses, **once**:

```
https://<your server>/api/v1/hooks/input/<secret>/on    (triggered)
https://<your server>/api/v1/hooks/input/<secret>/off   (clear)
```

GET or POST both work; no login is needed (the secret is the key), so keep
them private. **New address** makes new ones (the old stop working). Each
input takes at most 30 calls a minute. Example, Shelly i4 (web UI ›
Actions): "Input 1 switched ON" → `.../on`, "switched OFF" → `.../off`.

## MQTT Inputs

For modules that publish to an MQTT broker you run (Mosquitto, the one in
Home Assistant, Tasmota and ESPHome modules, Zigbee2MQTT contacts).

In the MQTT Inputs panel, enter the broker's address, port (1883, or
8883 with TLS), and a username and password if it needs them (the password
is kept encrypted). Each MQTT input has a topic (no `#` or `+`) and the
messages meaning triggered and clear (default `ON` and `OFF`; case and
spaces do not matter). The panel shows whether the server is connected.

## Wired Inputs (GPIO)

For a relay wired straight to the server's GPIO pins (a Raspberry Pi, or a
USB GPIO board with a Linux GPIO driver). The server reads the lines ten
times a second through libgpiod; a line must read the same twice before it
counts. **Triggered when pulled to ground** (the default) suits a relay
that closes to ground: the line is pulled up and reads low when the relay
closes.

Docker: the container must see the GPIO chip. Add to `deploy/docker-compose.yml`
(on the server; it is a protected file in the repository):

```yaml
    devices:
      - /dev/gpiochip0:/dev/gpiochip0
```

Then `deploy/linux/smarthome update`. Without it the panel says "not
available: ...". Keep relay contacts dry (no voltage of their own) or use an
optocoupler: the pins take 3.3 V at most.

## Packages

Inputs added two packages to `backend/requirements.in` (approved by the
owner, 2026-11-30): `paho-mqtt` (MQTT; it was already installed through
pyeconet, now listed on its own) and `gpiod` (libgpiod, wired inputs; Linux
only, so Windows development skips it).
