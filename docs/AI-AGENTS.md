# Home AI: AI agents with an API key

AI agents (Claude, ChatGPT, your own scripts) can see the home and control
it through **MCP** (the Model Context Protocol most AI apps use) or plain
**REST**, with an API key. They only ever see and do what the key and the
home's rules allow, and everything they do is logged.

## Turn it on

Settings › Integrations › **Add integration** › Home AI (agents). An
**AI Agents** page then appears in Settings, for operators and admins (it
comes and goes with the integration, on every open screen, without
reloading). Each part folds:

- **Requests** (first): what agents asked for that waits for a person,
  with Approve and Deny, then the history (who decided, and how it went).
  Operators see only this part.
- **Connect an agent** (admins, as the rest): this server's MCP and REST
  addresses, with examples for Claude Code, other MCP apps and curl.
- **What agents may do**: for each kind of action (lights and plugs,
  thermostats, TVs and speakers, water heaters, garage doors, running
  scenes, Away Mode): **Allowed**, **Ask a person first** or **Never**;
  camera events and snapshots: allowed or never (default never); inviting
  guests: ask a person first or never (default never). Also how long a
  request waits for approval, requests a minute per key, MCP and REST each
  on or off.
- **Permissions**: a rule for single commands over their kind's rule (for
  example lights on and off allowed, brightness and color asked first),
  and which cameras' events agents may see.
- **Keys**: make, change and delete keys.
- **Recent activity**: what agents did, what was refused, and why.

## Keys

Each key has:

- **Access**: read only, or read and control.
- **Devices**: all, or only the ones you tick (it does not even see the
  others, and cannot run a scene that changes them).
- **Where from**: the home network only (the default), the home network and
  addresses you list, only listed addresses (and ranges like
  `203.0.113.0/24`), or anywhere.
- **Expires**: never, or after 30, 90 or 365 days.
- **Signed requests** (optional): the agent must also sign every request
  with a private key (see below), so a stolen key alone is useless.

The key looks like `shk_abcdefghij_…` and is shown **once**. Only a SHA-256
hash of it is kept; if it is lost, delete it and make another. An address
that tries 20 wrong keys in 5 minutes is refused for a while.

## Ask a person first

When an agent asks for something set to "Ask a person first", nothing
happens yet: it gets `waiting_for_approval` and an `approval_id`. The
request shows in the bell (with Approve and Deny) and under Requests for
everyone who may decide it: operators and admins for devices and scenes,
admins only for Away Mode and guest invites. To be notified by phone or
email too, pick **An AI agent asks to do something that needs approval** in
My Account › Alerts. Approving runs it; the agent checks with
`check_approval` (MCP) or `GET /api/v1/ai/approvals/{id}` (REST).

- Approving checks everything again first: the key still exists and has
  not expired, Home AI is on, the rules and the key still allow it, the
  device or scene is still there. If not, the request fails and nothing
  happens. Safety limits apply as for anyone.
- Only one person can decide a request: a second Approve is refused.
- What a person is asked is written by the server from the checked command
  (an announcement's words are shown quoted).
- A key can have at most 10 requests waiting. Requests not decided in time
  expire.
- A scene asks first (or is refused) if any command it sends would.

## Camera events

If "Camera events and snapshots" is allowed (and the home has Frigate),
agents can list the cameras chosen under Permissions, their recent events,
and an event's snapshot image. Never clips or video.

## Guest invites

If "Inviting guests" is set to ask first, an agent can ask to invite
someone by email (only ever as a guest). An admin approves it; the one-time
code goes to that admin (on screen, on the guest's card in Settings › Admin
› Users, and by the invite email), never to the agent.

## Connecting

MCP: `https://<this server>/api/v1/ai/mcp` with the header
`Authorization: Bearer <key>`.

Claude Code:

```bash
claude mcp add --transport http smart-home https://<this server>/api/v1/ai/mcp --header "Authorization: Bearer <key>"
```

Other MCP apps (their settings file):

```json
{"mcpServers": {"smart-home": {"type": "http", "url": "https://<this server>/api/v1/ai/mcp",
  "headers": {"Authorization": "Bearer <key>"}}}}
```

The tools: `get_home`, `list_devices`, `get_device`, `control_device`,
`control_devices`, `list_groups`, `control_group`, `list_scenes`, `run_scene`, `set_away_mode`, `list_cameras`,
`list_camera_events`, `get_event_snapshot`, `invite_guest`,
`check_approval`. Each device lists the commands it takes and, for each,
whether the agent may use it now or a person must approve it first.

Fewest requests: agents are told (MCP's instructions) to call `get_home`
once (it has every device, group and scene, with state and commands), to
use one call for several devices (`control_group`, `control_devices`), and
not to read a device again after a command (the answer has its new state).
The rate limit (requests a minute, What agents may do) counts actions only:
REST calls and MCP tool calls, not MCP's own messages (those may be ten
times as many). Over it, an agent gets an answer saying how long to wait
(and Retry-After).

Each command an agent may use comes with `payload` (what it takes, in
words), `example` (a payload to send as it is: `{"brightness": 50}`; for a
thermostat its current set point, for a mode one of its own modes) and
`control` (allow or approve). A group's commands also give `call`: the
whole of control_group's arguments.

Device groups: an agent sees a group if its key sees one of the group's
devices. It may send a group what the app's group controls take (on, off,
brightness, white, color), to the devices that take it (plugs: on and off),
under the strictest rule among them: one light whose command waits for
approval makes the group's wait, and a group with a device the key may not
control is never allowed (as for scenes).

REST (`Authorization: Bearer <key>` or `X-API-Key: <key>`):

| Method | Path | |
| --- | --- | --- |
| GET | `/api/v1/ai/home` | the home, devices, rules |
| GET | `/api/v1/ai/devices?room=&type=` | devices |
| GET | `/api/v1/ai/devices/{id}` | one device |
| POST | `/api/v1/ai/devices/{id}/command` | `{"command": "turn_on", "payload": {}}` |
| POST | `/api/v1/ai/devices/command` | `{"device_ids": ["…", "…"], "command": "turn_off", "payload": {}}` |
| GET | `/api/v1/ai/groups` | device groups |
| GET | `/api/v1/ai/groups/{id}` | one group |
| POST | `/api/v1/ai/groups/{id}/command` | `{"command": "turn_off", "payload": {}}` |
| GET | `/api/v1/ai/scenes` | scenes |
| POST | `/api/v1/ai/scenes/{id}/run` | |
| PUT | `/api/v1/ai/away` | `{"on": true}` |
| GET | `/api/v1/ai/approvals/{id}` | how a request that waited went |
| GET | `/api/v1/ai/cameras` | cameras whose events it may see |
| GET | `/api/v1/ai/camera-events?camera=&limit=` | recent events |
| GET | `/api/v1/ai/camera-events/{id}/snapshot` | an event's snapshot (image) |
| POST | `/api/v1/ai/invites` | `{"email": "...", "name": "..."}`: asks to invite a guest |

Apps that run in the cloud (claude.ai, ChatGPT connectors) can only reach
this server if it is on the internet; their key must then allow
**Anywhere** (better: signed requests too, or "Ask a person first" for
anything that matters).

## Signed requests

With a signed key, each request also carries:

- `X-Signature-Timestamp`: the time, in Unix seconds (within 5 minutes)
- `X-Signature-Nonce`: 16 to 64 characters, never used again
- `X-Signature`: base64 of the Ed25519 signature of these lines, joined by
  a newline: the method, the path (with `?query` if any), the timestamp,
  the nonce, and the SHA-256 of the body in hex (of nothing, for a GET).

The page makes the key pair and shows the private key once (or paste your
own public key, and the private key never leaves your agent). In Python,
with the `cryptography` package:

```python
import base64, hashlib, secrets, time
from cryptography.hazmat.primitives import serialization

private = serialization.load_pem_private_key(open("agent.pem", "rb").read(), None)

def signed(method, path, body=b""):
    timestamp, nonce = str(int(time.time())), secrets.token_hex(16)
    text = "\n".join([method, path, timestamp, nonce, hashlib.sha256(body).hexdigest()])
    return {
        "Authorization": "Bearer shk_…",
        "X-Signature-Timestamp": timestamp,
        "X-Signature-Nonce": nonce,
        "X-Signature": base64.b64encode(private.sign(text.encode())).decode(),
    }
```

Most AI apps cannot sign requests: use signed keys for your own agents and
scripts.
