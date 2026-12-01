# Zigbee2MQTT

[Zigbee2MQTT](https://www.zigbee2mqtt.io/) runs a Zigbee USB adapter and
talks MQTT. This app connects to the same MQTT broker and takes its devices
from there; it needs nothing from Zigbee2MQTT but the broker.

## Setup

1. Settings › Integrations: turn on **Zigbee2MQTT**.
2. In its panel (admins): the **MQTT broker** (host or IP), port (1883, or
   8883 with **TLS**), the broker's username and password if it has one,
   and the **Base topic** (Zigbee2MQTT's `mqtt.base_topic`, `zigbee2mqtt`
   unless you changed it). **Save and connect**. The password is kept
   encrypted (SECRETS_KEY), like the other integrations' logins.
3. The panel says **connected** and how many devices it has. Lights, plugs
   and sensors appear on the Devices page by themselves.

**Allow new devices to join (4 minutes)** opens pairing in Zigbee2MQTT
(version 2): put the new device in pairing mode; it appears once paired.
Rename and remove devices in Zigbee2MQTT: the app follows.

## What comes across

| Zigbee2MQTT | Here |
| --- | --- |
| Light (state, brightness, color_temp, color) | A light: on/off, brightness, white, color |
| Switch (state) | A plug: on/off |
| contact, occupancy, presence, water_leak, smoke, vibration, tamper | A sensor: Open / Closed, Motion / No motion, Leak / Dry..., and since when. Usable as "Only when" conditions (as "triggered" / "clear": a contact sensor is triggered when open) |
| temperature, humidity, pressure, illuminance, battery | A sensor's readings |
| availability | Online or offline |

Remotes and buttons (only "action") are not added. Devices with several
lights in one (endpoints l1, l2...) come across as their first.

Commands go to `<base>/<name>/set`; the device's own report (on
`<base>/<name>`) then updates its card.

## For developers

`backend/app/zigbee2mqtt.py` (the connection, devices, state, commands),
`backend/app/routes/zigbee.py`, `web/js/zigbee2mqtt.js`.
