# Presence and Away Mode

The app can tell who is home and put the home in **Away Mode** (every
schedule paused, Settings › Admin › Schedules and Scenes) when everyone has
left, and take it out again when someone comes back.

## People

Settings › Admin › Schedules and Scenes › **Presence** (admins): add each
person who lives here. A person is followed by any of these:

| Source | How | Notes |
| --- | --- | --- |
| Phone on the home Wi-Fi | The phone's IP or MAC address | The server looks for it every minute. Unseen for the **Away after** minutes (10 by default), the person counts as gone. |
| The app's check-in | **Their app account**, then they tick Schedules and Scenes › People › **Check in with my phone's location** (only they can) | While the app is open on their phone or tablet, it sends where it is every 5 minutes; within the radius (150 m by default) of the home's location is home. Computers do not check in. Only home or away is kept, never the location. |
| Their switch | Schedules and Scenes › People › **Switch** | **Home** or **Away** holds until set back to **Auto**. The person (if linked to an account) or an admin. |

With **Auto**, the latest news wins: the phone seen (and, the Away after
minutes later, gone) or the last check-in. With nothing heard, a person
counts as away. The app's check-in only runs while the app is open, so on
its own it does not notice someone leaving with the app closed: use it
with the Wi-Fi, or the switch.

### The phone on the Wi-Fi

- Give the phone a fixed address in the router (a DHCP reservation) and
  enter that IP, or enter the phone's Wi-Fi MAC address (or both: then the
  server also checks it is that phone).
- Phones use a private (random) Wi-Fi address per network: on an iPhone,
  Settings › Wi-Fi › (i) beside the network › **Private Wi-Fi Address**:
  Fixed (or Off); on Android, the network's settings › Privacy › **Use
  device MAC** (or keep the randomized one: it stays the same for that
  network). The MAC to enter is the one shown there.
- The server must be on the home network: installed directly, or Docker
  with host networking (deploy/linux uses deploy/docker-compose.host.yml). It sends
  the phone one empty packet and reads the server's neighbour (ARP) table;
  a phone that does not answer gets one connection attempt (port 62078,
  which iPhones answer). Nothing is read from the phone.
- A sleeping phone may miss a minute or two; that is what **Away after** is
  for. If someone shows as away while home, raise it (20–30 minutes).

## Away Mode when everyone leaves

**Away Mode when everyone leaves** (Presence settings): when the last
person leaves, Away Mode turns on; when the first one comes back, it turns
off, but only if presence turned it on (Away Mode turned on by hand stays
on until turned off by hand). Schedules with the condition **Away Mode is
on** keep running while it pauses the others.

**When the first person arrives, run** / **When the last person leaves,
run**: a scene each (its own conditions still apply).

Each change (a person arriving or leaving, Away Mode turned on or off) is in
the Activity Log.

## Conditions ("Only when")

Scenes and schedules can have conditions, all of which must hold for them
to run:

- the sun is up / down (needs the home's location);
- Away Mode is on / off;
- someone is home / no one is home;
- a person is home / away;
- an input is triggered / clear (docs/INPUTS.md);
- between two times (the home's time zone; 22:00 to 06:00 runs over
  midnight).

A run whose conditions do not hold is skipped and says why. A schedule's
own conditions cover all of it; its scene's conditions cover only the
scene's steps (the schedule's own steps still run). A scene's conditions
apply however it is started: pressed, by a schedule, an input, or presence.

## For developers

`backend/app/presence.py` (people, check-in, working out who is home,
Away Mode), `backend/app/presence_watch.py` (the Wi-Fi),
`backend/app/conditions.py`, `backend/app/routes/presence.py`,
`web/js/presence.js`, `web/js/presence-admin.js`, `web/js/conditions.js`.
