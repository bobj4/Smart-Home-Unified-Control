# The server's UPS (NUT)

With the server on a UPS, the app can tell you when the power goes out,
when the UPS battery runs low (the server will shut down soon), and when
the power comes back. It reads the UPS through
[Network UPS Tools](https://networkupstools.org/) (NUT), which talks to the
UPS over USB and serves its readings on TCP port 3493.

## 1. NUT on the server (Rocky Linux)

    sudo dnf install -y epel-release && sudo dnf install -y nut nut-client

Plug the UPS's USB cable into the server, then:

1. `/etc/ups/ups.conf` (the UPS; `nut-scanner -U` prints this block):

       [myups]
           driver = usbhid-ups
           port = auto
           desc = "Server UPS"

2. `/etc/ups/upsd.conf`: `LISTEN 127.0.0.1 3493`
3. `/etc/ups/nut.conf`: `MODE=standalone`
4. `sudo systemctl enable --now nut-driver-enumerator nut-server`, then
   `upsc myups` prints its readings.

(On Debian and Ubuntu: `sudo apt install nut`, and the folder is `/etc/nut`.)
To also shut the server down cleanly when the battery runs out, set up
`upsmon` as NUT's documentation says; the app only watches.

## 2. In the app

Settings › Integrations: turn on **UPS (NUT)**. In its panel (admins):

- **upsd (NUT) server**: `127.0.0.1` when the app uses host networking
  (deploy/docker-compose.host.yml); otherwise the server's own address on
  the network, with `LISTEN` in upsd.conf set to that address too.
- **UPS name in NUT**: `myups` above (empty when upsd has only one).
- **Username** and **Password**: only if your upsd asks for a login to read
  (a default one does not).

**Save and read** checks upsd answers. The UPS then shows as a card on the
Devices page (On mains, On battery or Low battery; battery; time left;
load), read every refresh pass.

## Alerts

In My Account › Alerts, tick **The power goes out or comes back (the UPS),
or its battery runs low**. You are told once each: when it goes on battery,
when the battery is low, and when the power is back. If upsd stops
answering, the card shows offline (and its bell in Settings › Devices can
alert after a while, like any device).

`backend/app/integrations/nut.py`, `backend/app/ups_home.py`,
`backend/app/routes/ups.py`, `web/js/ups.js`.
