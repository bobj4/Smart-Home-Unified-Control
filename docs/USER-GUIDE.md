# User Guide

## Logging in

Open the app and enter your email (or username, if the home allows it) and
password, then click **Log in**.

- **Two-factor login**: if you have it on (or the home requires it), enter
  the code from your authenticator app, or one of your recovery codes.
- **Remember this device**: tick it to skip the code on this device; it
  then shows, with a name you choose (suggested as your name and the
  device, such as "Vulture's Samsung S26"), in **My Account › Approved
  devices**.
- **Keep me logged in**: stay logged in on this device for as long as an
  admin allows.
- **Forgot your password?**: ask an admin for a reset code, then follow
  the link to set a new password.
- **Have an enrollment code?**: join a home with the code an admin gave you.

## Roles

- **Admin**: everything, including people, home settings and HTTPS.
- **Operator**: devices, rooms, groups, integrations and safety limits.
- **Member**: uses the devices.
- **Guest**: only what an admin ticks for them (lights, light settings, all
  or some cameras, the water heater, chosen thermostats, scenes).

## The top bar

- **Bell**: your alerts, with a red count of the ones you have not seen.
  Dismiss one with its **×** (on a computer) or by swiping it left or
  right (on a phone); **Dismiss All** at the bottom clears your list. Only
  your list: everyone else still sees them. With nothing in it, it says
  "No notifications".
- **Air filter due**: a thermostat's filter reminder stays at the top of the
  bell (it cannot be dismissed) until the filter is changed. Operators and
  admins press **Changed Filter** in it to start the count again (the
  thermostat's own count too).
- **Home**: switch between homes (when you have more than one).

## Devices

Every device, grouped by room. Rooms fold shut, can be arranged (**Edit
layout**, separately for phones and wide screens) and filtered: the search
box, and a drop-down of check boxes for the types to show (none ticked: all)
with **On only** or **Off only**. The page updates by itself.

- **Lights**: power, and **Light settings** for brightness, white
  temperature and color.
- **Plugs and switches**: power. A Cync wall switch shows as **Switch**; a
  dimmer switch has a brightness slider.
- **Groups**: lights and plugs switched together; the group's **⋯**
  reaches each device in it.
- **Thermostats and water heaters**: on a page of their own (and only
  there, for everyone, when an admin turns on **Thermostats and water
  heaters only on their own page** in Settings › Admin › Devices page;
  **Doors only on their own page** does the same for garage doors). Targets stay
  within the home's safety limits. Presses of − and + add up on the card
  ("sending…") and go as one change a moment after the last (at most 10
  presses at a time); the server sends a thermostat its changes one at a
  time, so quick presses no longer collide. A Cync thermostat's **Settings** has an
  **Air filter** reminder among its installer settings: the thermostat's
  own, the same one the Cync app shows (after 100 to 1500 run hours, or 1
  to 12 months). Its Info shows the time left.
- **Garage doors** (ratgdo): open, close and stop on the Doors page, with
  the opener light, remote lockout, obstruction warning and, on a ratgdo32
  disco, the parking-assist laser.
- **TVs**: **Remote** for power, volume, channels, the d-pad, media keys,
  apps and the input. Operators and admins have the TV's **⋯** menu:
  - **Name inputs**: say what is on each input (HDMI 2: PlayStation). The
    remote's Input list then shows "PlayStation (HDMI 2)", and choosing it
    switches the TV by remote key on the home network.
  - **Quick apps** (2016+ Samsung TVs): up to six of the TV's apps for the
    remote's buttons.
- **ⓘ** beside a device (Settings › Devices): its IP and MAC address,
  type and brand.
- **⚡ Energy**: power now and use today, from Kasa plugs that measure it
  and water heaters.

## Schedules and Scenes

- **Schedules** run on the server at a time of day, or at sunrise or sunset
  (minutes before or after), on the days you choose.
- **Scenes** switch devices, groups (and Hue scenes) together with one press.
  A color step has color samples to pick from (or any color with its
  picker). **Flash** (a light or a group): how many times (0: until
  stopped), how long each flash lasts and how long between them (seconds).
  Flashing starts after the scene's other steps, lights with the same
  timing flash together, and each light ends on or off as it was. To stop
  it: the scene's **Stop flashing** (or **Reset**), or switch the light
  from the app (that light stops; a server restart stops them all).
- **Reset** (on a scene that has run): puts back what the scene changed,
  only that (a brightness step: the brightness; a Hue scene: its own
  lights), and only where it is still as the scene left it (a lamp dimmed
  by hand since stays as it is). Running the scene again within 12 hours keeps the first
  "before". Anyone who can run the scene can reset it. A bulb that reports
  back a little differently (brightness off by a step or two, a colour
  rounded) still counts as the scene left it. Cync lights in a scene (or
  its Reset) change together: each light's power, brightness and colour
  go as one command, all over one connection to Cync. Lights told the same
  thing that make up a whole Cync room or group (as set up in the Cync
  app) get one command for the room, so they change at once; the rest go a
  moment apart, and a light that does not report its change within a few
  seconds is sent it again (twice at most). A white (colour temperature)
  goes as Cync's own white command, so lights a scene turned red go back to
  their white on Reset.
- **Step order**: steps run top to bottom (flashing starts last). Drag a
  step by its ⠿ handle, press ▲ / ▼, or use the arrow keys on the handle.
- **Only when** (scenes and schedules): conditions that must all hold for
  it to run: the sun up or down, Away Mode on or off, someone home or no
  one, a person home or away, an input triggered or clear, between two
  times (22:00 to 06:00 runs over midnight). When one does not hold, the
  run is skipped and says why (a schedule's **Last:** line, or the message
  after **Run**). A schedule with "Away Mode is on" runs while Away Mode
  pauses the others (lights on in the evening while you are away).
- **People** (at the top, once admins have added them): who is home. Your
  own card has your **Switch** (Auto, or Home or Away until set back to
  Auto; admins can switch anyone) and **Check in with my phone's
  location**: while the app is open on your phone, it tells the server
  every few minutes whether you are within the home's radius (only home
  or away is kept, never where you are). Setup: docs/PRESENCE.md.

**Inputs** (Settings › Integrations: URL Inputs, MQTT Inputs, Wired
Inputs; admins): an alarm relay's output (or any contact) by URL from a
network module, over MQTT, or wired to the server. Each shows as a sensor card, can run a scene
when it triggers and another when it clears, and can alert ("An input
triggers" in My Account › Alerts). Setup: docs/INPUTS.md.

Admins choose who may make and change them, the home's time zone and
location (typed in, or **Use the home's address**), and can pause every
schedule: Away Mode (Settings › Admin › Schedules and Scenes). Under
**Presence** there, they add the people who live here and choose Away Mode
when everyone leaves, and the scenes run when the first person arrives and
the last one leaves. Thermostat and water heater schedules stay on their
own cards.

## Cameras

Frigate cameras and their recent events with thumbnails; click one to play
the clip.

## Settings › My Account

- **Password**, **2 Factor Login** (authenticator app and recovery codes).
- **Appearance**: light, dark or the device's theme, colors, a background
  picture.
- **Approved devices** and **Logged-in devices**.
- **Alerts**: which of the home's alerts you get, by email and as
  notifications on this phone or computer. Once you have chosen, your bell
  (and your phone's list) shows only those kinds. **Notifications on this
  device** is for this device only: turning it off here leaves your other
  devices on. On an iPhone, add the app to the Home Screen first.

## Settings › Admin

Admins only: people (add, edit, roles, enrollment and reset codes), homes
(name, address, icon, Add a Home), login rules and password requirements,
the Devices page for everyone (grouped devices, thermostats and doors only
on their own pages), two-factor for everyone, the message of the day,
Schedules and Scenes, the email server and HTTPS.

## Settings › Devices

Rename devices, choose their room and group, create rooms and groups, and
delete devices. The **bell** beside each device sets what it alerts about:
light grey when on, red and struck through when off. A plain bell turns
alerts on and off; a bell with a plus (garage doors, water heaters,
thermostats) opens its alert settings, such as "open longer than" or "too
hot".

## Settings › Integrations

Each brand is turned on here (one that is off takes no commands and adds no
devices):

- **GE Cync**: your Cync account; lights, plugs, switches, thermostats and
  sensors.
- **Philips Hue**: press the bridge's button to pair.
- **TP-Link Kasa**: each device added by its IP address (newer firmware
  also needs your TP-Link login).
- **Rheem EcoNet**: your EcoNet email and password; **Sync** finds the
  water heaters.
- **Samsung, LG and Roku TVs**: **Find TVs on my network** (leave the
  network blank to search the one you or the server are on), then pair.
  Turn on the TV's **Power On with Mobile** (or "IP Remote") so it can be
  turned on over the network.
- **SmartThings** (optional): Samsung TV inputs by name and turning a TV on
  through Samsung's cloud. SmartThings now needs a paid SmartThings API
  plan for a lasting connection; without it, a personal token works for 24
  hours. Named inputs (above) need no SmartThings.
- **Google Nest**: Nest thermostats (on the Thermostats page), and Nest
  cameras, doorbells and displays (what they last saw on their card, and
  alerts: their bell in Settings › Devices picks person, motion, sound and
  doorbell). Google charges a one-time, non-refundable US$5 to register for
  Device Access, the only way in. Setup (about 15 minutes) is in the panel
  and in docs/NEST.md; then **Sign in with Google** and paste back the
  address Google lands on.
- **URL Inputs**, **MQTT Inputs**, **Wired Inputs**: alarm relays and
  other contacts (see Schedules and Scenes, and docs/INPUTS.md).
- **ratgdo garage doors**: added by address.
- **Zigbee2MQTT**: the MQTT broker your Zigbee2MQTT uses (and its base
  topic); its lights, plugs and sensors then appear by themselves, named as
  in Zigbee2MQTT. **Allow new devices to join** opens pairing for 4
  minutes. Contact, motion and leak sensors show Open / Closed (and so on)
  and can be "Only when" conditions. See docs/ZIGBEE2MQTT.md.
- **WiZ** and **Govee**: **Find lights on my network**, or **Add by
  address**. Govee lights need **LAN Control** turned on in the Govee Home
  app. See docs/WIZ-GOVEE.md.
- **Sonos**: **Find speakers on my network**, or **Add by address**. Each
  speaker's card: Play / Pause, volume, and **Announce** (type the words).
  Admins set the **Piper server** (for the words; without it, the chime
  only) and the announcement volume, and can send a **Test announcement**.
  In a scene, a speaker's **Announce** step says the words (chime first if
  ticked). Settings › Admin › Schedules and Scenes: **When a doorbell rings
  (Google Nest), run** a scene. See docs/SONOS.md.
- **Shelly**: **Find Shelly devices on my network**, or **Add by address**.
  Relays and plugs switch; their power, and meters' (EM, Pro 3EM), show on
  the **Energy** window. See docs/SHELLY.md.
- **UPS (NUT)** (admins): where the server's NUT (upsd) is; the UPS shows
  as a card (On mains / On battery / Low battery, battery, time left), and
  "The power goes out or comes back..." in My Account › Alerts tells you.
  See docs/UPS.md.
- **Ecowitt, Ambient Weather, WeatherFlow Tempest** (admins): point the
  station at this server as the panel says, then **Add** it from the
  stations heard on your network (a name and units). It shows as cards:
  the station and each of its sensors. Leak sensors alert ("A leak sensor
  finds water" in My Account › Alerts). See docs/WEATHER.md.
- **Home AI (agents)** (admins): AI agents (Claude, ChatGPT, scripts) use
  the home with an API key. Its settings are on their own page, **Settings
  › AI Agents**, shown while the integration is on: Requests waiting for
  approval and their history (operators and admins; also in the bell),
  then, for admins, what agents may do (allowed, ask a person first,
  never), Permissions for single commands and cameras, keys (read or
  control, which devices, where from, expiry, signed requests), and recent
  activity. See docs/AI-AGENTS.md.
- **Frigate cameras**: the Frigate server's address and login, and which
  detections send a camera alert.
- **Demo Devices**: simulated devices for trying the app.

## Settings › Safety Settings

The range thermostats and water heaters accept, the target new devices
start at, and who may change thermostat installer settings.

## Settings › Activity Log

Admins only. Logins, setting changes and device commands, newest first.

## Not supported

- Samsung 2014-2015 TVs (H and J series, encrypted protocol)
