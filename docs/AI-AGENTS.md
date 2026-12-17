# Home AI: AI agents with an API key

AI agents (Claude, ChatGPT, your own scripts) can see the home and control
it through **MCP** (the Model Context Protocol most AI apps use) or plain
**REST**, with an API key. They only ever see and do what the key and the
home's rules allow, and everything they do is logged.

## Turn it on

Settings › Integrations › **Add integration** › Home AI (agents). An
**AI Agents** page then appears in Settings (admins only). It has:

- **Connect an agent**: this server's MCP and REST addresses, with
  examples for Claude Code, other MCP apps and curl.
- **What agents may do**: for each kind of action (lights and plugs,
  thermostats, TVs and speakers, water heaters, garage doors, running
  scenes, Away Mode): **Allowed**, **Ask a person first** or **Never**; how
  long a request waits for approval; requests a minute per key; MCP and
  REST each on or off. Agents never see cameras.
- **Keys**: make, change and delete keys.
- **Waiting for approval**: Approve or Deny what agents asked for.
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
happens yet: it gets `waiting_for_approval` and an `approval_id`, and the
home's admins are told (pick **An AI agent asks to do something that needs
approval** in My Account › Alerts for a notification). An admin approves or
denies it on the AI Agents page; approving runs it. The agent checks with
`check_approval` (MCP) or `GET /api/v1/ai/approvals/{id}` (REST). Requests
not decided in time expire. A scene asks first (or is refused) if any
device it changes would.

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
`list_scenes`, `run_scene`, `set_away_mode`, `check_approval`. Each device
lists the commands it takes and whether the agent may use them.

REST (`Authorization: Bearer <key>` or `X-API-Key: <key>`):

| Method | Path | |
| --- | --- | --- |
| GET | `/api/v1/ai/home` | the home, devices, rules |
| GET | `/api/v1/ai/devices?room=&type=` | devices |
| GET | `/api/v1/ai/devices/{id}` | one device |
| POST | `/api/v1/ai/devices/{id}/command` | `{"command": "turn_on", "payload": {}}` |
| GET | `/api/v1/ai/scenes` | scenes |
| POST | `/api/v1/ai/scenes/{id}/run` | |
| PUT | `/api/v1/ai/away` | `{"on": true}` |
| GET | `/api/v1/ai/approvals/{id}` | how a request that waited went |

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
