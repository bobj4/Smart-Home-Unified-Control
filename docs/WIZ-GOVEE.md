# WiZ and Govee lights

Both are controlled on the home network, with no account and nothing sent
to the internet. The server must be on that network (installed directly,
or Docker with host networking: deploy/docker-compose.host.yml), since
both answer over UDP.

## WiZ

Lights and plugs from WiZ (Philips WiZ Connected, and other brands built on
WiZ). Set them up in the WiZ app first (Wi-Fi), then Settings ›
Integrations: turn on **WiZ**, and **Find lights on my network** (a
broadcast on UDP port 38899; each answers), or **Add by address** with its
IP (a DHCP reservation in the router keeps it). Colour bulbs do on/off,
brightness (10–100%), white and colour; tunable white bulbs on/off,
brightness and white; plugs on/off.

## Govee

1. In the Govee Home app, open each light's settings and turn on **LAN
   Control** (not every model has it; Govee lists the ones that do).
2. Settings › Integrations: turn on **Govee**, then **Find lights on my
   network** (a multicast to 239.255.255.250 port 4001), or **Add by
   address**.

The lights answer on UDP port 4002 of this server, so nothing else on the
server may use that port. On/off, brightness, white and colour.

## Both

Names start as "WiZ light 1", "Govee light 2"...: rename them, and put them
in rooms, like any device. Their state is read every refresh pass; one
that stops answering shows as offline. A search again updates the address
of a light that moved.

`backend/app/integrations/wiz.py`, `backend/app/integrations/govee.py`,
`backend/app/lan_lights.py`, `backend/app/routes/lan_lights.py`,
`web/js/lan-lights.js`.
