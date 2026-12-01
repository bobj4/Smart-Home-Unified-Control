# Shelly relays, plugs and power meters

Shelly devices are read and switched on the home network over HTTP, with
no Shelly account. Gen 1 and Gen 2/3 (Plus, Pro, Mini) devices both work.

## Adding them

Settings › Integrations: turn on **Shelly**, then **Find Shelly devices on
my network** (it asks every address of the server's /24, a few seconds),
or **Add by address** with the device's IP (a DHCP reservation keeps it).

- Each relay is a plug: on/off, and its power when it measures it (Plug S,
  Plus Plug, 1PM, 2PM, Pro 4PM...). A device with several relays gives one
  plug each ("Relay 1", "Relay 2").
- Each meter is a sensor showing its power and its use today: Plus PM Mini,
  EM, Pro EM, 3EM and Pro 3EM (the three phases together).
- A device with a password (Shelly app › Settings › Authentication) is not
  supported: turn it off, or leave that device out.

## The Energy window

Devices page, **⚡ … W now**: the power of every plug that measures it
(Kasa and Shelly) and their use today, then **Meters** on their own: a
whole-home meter would otherwise count the plugs twice. With meters only,
the button shows the meters' power.

"Today" counts from midnight in the home's time zone (Settings › Admin ›
Schedules and Scenes), from the device's own running total, so it survives
a server restart; a device whose total was reset starts the day again.

`backend/app/integrations/shelly.py`, `backend/app/shelly_home.py`,
`backend/app/routes/shelly.py`, `web/js/lan-lights.js` (its panel),
`web/js/energy.js`.
