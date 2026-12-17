# Weather stations: Ecowitt, Ambient Weather, WeatherFlow Tempest

Weather stations on your home network show as sensor cards: the station
(outdoor temperature, humidity, dew point, wind, gusts, rain, pressure, UV,
sunlight, lightning) and one card for each other sensor it reports (indoor,
extra temperature/humidity channels, soil moisture, temperature probes,
leak sensors, air quality). No cloud account is used: the stations talk to
this server directly.

## Turn it on

Settings › Integrations › **Add integration** › Ecowitt, Ambient Weather or
WeatherFlow Tempest (admins). Its panel says how to point the station at
this server and lists the stations heard on your network. Give one a name
and units (°F, mph, in or °C, km/h, mm) and press **Add**: its cards appear
at its next report. Nothing is kept for a station nobody added. A station
belongs to one home.

## Ecowitt (gateways GW1000, GW1100, GW1200, GW2000, GW3000; consoles WS3900, HP2550, HP2560...)

In the Ecowitt or WS View Plus app (or the gateway's web page): **Weather
Services › Customized**:

- Enable
- Protocol type: **Ecowitt**
- Server IP / Hostname: this server's address on your network (the panel
  shows it when you open it from a computer on that network)
- Path: `/data/report/`
- Port: **8012**
- Upload interval: 16 to 60 seconds

Froggit, Misol, Sainlogic and other stations built by Ecowitt work the same
way. A station set to the Weather Underground protocol works too.

## Ambient Weather (WS-2902, WS-2000, WS-5000...)

In the awnet app: your station › **Customized**: Enable, Protocol type
**Ambient Weather**, Server IP as above, Path `/data/report/?`, Port
**8012**, Upload interval 16 to 60 seconds. (The console needs Wi-Fi
firmware 4.2.8 or later for the path.)

## WeatherFlow Tempest

Nothing to set in the Tempest app: the hub broadcasts its readings on your
network (UDP port **50222**) every minute, and this server listens while the
integration is on. The hub and the server must be on the same network
(broadcasts do not cross routers or VLANs). Rain and lightning strikes come
per minute; the day's totals are added up here and start again at midnight
in the home's time zone (Settings › Admin › Schedules and Scenes). Pressure
is the station's own (not corrected to sea level).

## The firewall

The server listens on TCP **8012** (Ecowitt, Ambient Weather: plain HTTP,
which is all the consoles can send) and UDP **50222** (Tempest), only while
a home has that integration on, and only takes reports from addresses on
your home network (private addresses). On Rocky Linux:

```bash
sudo firewall-cmd --permanent --add-port=8012/tcp
sudo firewall-cmd --permanent --add-port=50222/udp
sudo firewall-cmd --reload
```

`WEATHER_PORT` and `TEMPEST_PORT` in deploy/.env change the ports;
`WEATHER_BIND` limits the address listened on. If a port is taken, the
integration's panel says so.

## Leak sensors

Ecowitt WH55 and Ambient Weather leak sensors show **Dry** or **Leak**. When
one finds water, everyone who picked "A leak sensor finds water" in My
Account › Alerts is told. They also work as inputs in a scene's or
schedule's conditions ("only when Leak 1 is clear").

## Offline

A station not heard for 10 minutes shows offline, with all its cards; the
bell beside each card in Settings › Devices can alert you about that.
