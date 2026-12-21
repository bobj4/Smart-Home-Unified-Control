"""The Home AI integration's doors for AI agents (docs/AI-AGENTS.md), with an
API key, not a login (app/ai_access.py checks every request):

- MCP (Model Context Protocol, Streamable HTTP, no sessions): POST
  /api/v1/ai/mcp takes JSON-RPC (initialize, tools/list, tools/call, ping)
  and answers JSON. Its tools do what the REST routes do.
- REST: /api/v1/ai/home, /devices, /devices/{id}, /devices/{id}/command,
  /devices/command (several at once),
  /groups, /groups/{id}, /groups/{id}/command,
  /scenes, /scenes/{id}/run, /away, /approvals/{id}, /cameras,
  /camera-events, /camera-events/{id}/snapshot (never clips), /invites.

No cookies are read here, so a browser cannot be made to call these with a
person's login (and requests with an Origin from elsewhere are refused).
"""

import base64
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import ai_access, ai_actions, ai_cameras, ai_groups, ai_requests
from app.ai_access import AiError, Caller
from app.db_config import get_db
from app.dependencies import client_ip

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SERVER = {"name": "smart-home", "title": "Smart Home", "version": "1.0.0"}
INSTRUCTIONS = (
    "Controls a home's lights, plugs, thermostats, TVs, speakers, water"
    " heaters and garage doors, its device groups, its scenes and Away Mode."
    " Use as few calls as you can (each counts against a limit):"
    " 1) Call get_home once: it has every device, group and scene with its"
    " state and commands, so the list_ and get_ tools are not needed after"
    " it (call get_home again only to see changes others made)."
    " 2) For several devices use one call: control_group for a group,"
    " control_devices for any list of devices; control_device for one."
    " 3) A command's answer has the device's new state: do not read it again."
    " 4) A scene (run_scene) is one call for many changes."
    " Each command lists whether you may use it (control: allow; approve: a"
    " person must approve first; absent: you may not) and an example payload"
    " to send as it is (change only the value); a group's commands give the"
    " whole call. An action that needs approval answers waiting_for_approval"
    " with an approval_id: tell the user, then ask check_approval later."
    " A rate limit answer (rate limit: ... try again in N seconds) is not a"
    " fault in the home: wait that long, then go on."
)
MAX_BODY = 65_536


def _http(error: AiError) -> HTTPException:
    headers = {"WWW-Authenticate": "Bearer"} if error.status_code == 401 else None
    if isinstance(error, ai_access.RateLimited):
        headers = {"Retry-After": str(error.retry_after)}
    return HTTPException(error.status_code, error.reason, headers=headers)


def _same_origin(request: Request) -> None:
    """MCP's rule against DNS rebinding: a browser page from elsewhere."""
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "requests from web pages are not accepted")


async def _authenticate(
    request: Request, db: Session, way: str, action: bool = True
) -> Caller:
    """ai_access.authenticate for this request (raises AiError)."""
    _same_origin(request)
    body = await request.body()
    if len(body) > MAX_BODY:
        raise HTTPException(413, "request too large")
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return await run_in_threadpool(
        ai_access.authenticate,
        db,
        request.headers,
        client_ip(request),
        request.method,
        path,
        body,
        way,
        action,
    )


async def _caller(request: Request, db: Session, way: str) -> Caller:
    try:
        return await _authenticate(request, db, way)
    except AiError as error:
        raise _http(error) from None


async def rest_caller(request: Request, db: Session = Depends(get_db)) -> Caller:
    return await _caller(request, db, "rest")


def _do(call: Any, *args: Any) -> Any:
    try:
        return call(*args)
    except AiError as error:
        raise _http(error) from None


# ------------------------------------------------------------ REST


class CommandIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str = Field(min_length=1, max_length=50, pattern=r"^[a-z_]+$")
    payload: dict[str, Any] = Field(default_factory=dict)


class AwayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: StrictBool


class InviteIn(BaseModel):
    """Only ever a guest: there is no role to send."""

    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=255)
    name: str | None = Field(default=None, max_length=100)


EVENT_ID = Path(pattern=r"^[A-Za-z0-9._-]{1,80}$")


@router.get("/home")
def home(caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)) -> Any:
    return _do(ai_actions.overview, db, caller)


@router.get("/devices")
def devices(
    room: str | None = None,
    type: str | None = None,  # noqa: A002 (the query's name)
    caller: Caller = Depends(rest_caller),
    db: Session = Depends(get_db),
) -> Any:
    return _do(ai_actions.devices, db, caller, room, type)


@router.get("/devices/{device_id}")
def device(
    device_id: str, caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)
) -> Any:
    return _do(ai_actions.get_device, db, caller, device_id)


@router.post("/devices/{device_id}/command")
def command(
    device_id: str,
    body: CommandIn,
    caller: Caller = Depends(rest_caller),
    db: Session = Depends(get_db),
) -> Any:
    return _do(ai_actions.control, db, caller, device_id, body.command, body.payload)


class ManyIn(CommandIn):
    device_ids: list[str] = Field(min_length=1, max_length=ai_actions.MAX_AT_ONCE)


@router.post("/devices/command")
def command_many(
    body: ManyIn, caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)
) -> Any:
    return _do(
        ai_actions.control_many, db, caller, body.device_ids, body.command, body.payload
    )


@router.get("/groups")
def groups(caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)) -> Any:
    return _do(ai_groups.groups, db, caller)


@router.get("/groups/{group_id}")
def group(
    group_id: str, caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)
) -> Any:
    return _do(ai_groups.get_group, db, caller, group_id)


@router.post("/groups/{group_id}/command")
def group_command(
    group_id: str,
    body: CommandIn,
    caller: Caller = Depends(rest_caller),
    db: Session = Depends(get_db),
) -> Any:
    return _do(
        ai_groups.control_group, db, caller, group_id, body.command, body.payload
    )


@router.get("/scenes")
def scenes(caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)) -> Any:
    return _do(ai_actions.scenes, db, caller)


@router.post("/scenes/{scene_id}/run")
def run_scene(
    scene_id: str, caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)
) -> Any:
    return _do(ai_actions.run_scene, db, caller, scene_id)


@router.put("/away")
def away(
    body: AwayIn, caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)
) -> Any:
    return _do(ai_actions.set_away, db, caller, body.on)


@router.get("/approvals/{approval_id}")
def check_approval(
    approval_id: str,
    caller: Caller = Depends(rest_caller),
    db: Session = Depends(get_db),
) -> Any:
    return _do(ai_requests.for_agent, db, caller, approval_id)


@router.post("/invites", status_code=202)
def invite_guest(
    body: InviteIn, caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)
) -> Any:
    return _do(ai_requests.invite, db, caller, body.email, body.name)


@router.get("/cameras")
def cameras(
    caller: Caller = Depends(rest_caller), db: Session = Depends(get_db)
) -> Any:
    return _do(ai_cameras.cameras, db, caller)


@router.get("/camera-events")
def camera_events(
    camera: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$"),
    limit: int = Query(default=20, ge=1, le=50),
    caller: Caller = Depends(rest_caller),
    db: Session = Depends(get_db),
) -> Any:
    return _do(ai_cameras.events, db, caller, camera, limit)


@router.get("/camera-events/{event_id}/snapshot")
def event_snapshot(
    event_id: str = EVENT_ID,
    caller: Caller = Depends(rest_caller),
    db: Session = Depends(get_db),
) -> Response:
    kind, image = _do(ai_cameras.snapshot, db, caller, event_id)
    return Response(image, media_type=kind, headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------ MCP


def _schema(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


ID = {"type": "string", "maxLength": 36}
TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_home",
        "description": "The home: Away Mode, rooms, every device you may see with its state, the commands it takes and whether you may use them.",
        "inputSchema": _schema({}, []),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "list_devices",
        "description": "Devices, optionally only one room's or one type's (light, plug, thermostat, tv, speaker, water_heater, garage_door, sensor).",
        "inputSchema": _schema(
            {
                "room": {"type": "string", "maxLength": 50},
                "type": {"type": "string", "maxLength": 20},
            },
            [],
        ),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_device",
        "description": "One device: its state and the commands it takes.",
        "inputSchema": _schema({"device_id": ID}, ["device_id"]),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "control_device",
        "description": "Send a device one of its commands: command is the command's name, payload is the command's example from list_devices (e.g. {\"brightness\": 50}; {} for turn_on). May answer waiting_for_approval: a person must approve it first.",
        "inputSchema": _schema(
            {
                "device_id": ID,
                "command": {"type": "string", "pattern": "^[a-z_]+$", "maxLength": 50},
                "payload": {"type": "object"},
            },
            ["device_id", "command"],
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "control_devices",
        "description": "Send several devices the same command in one call (e.g. turn_off for every light in a room): device_ids from get_home, command and payload as for control_device. Answers each device's result. Prefer this (or control_group) to calling control_device again and again.",
        "inputSchema": _schema(
            {
                "device_ids": {
                    "type": "array",
                    "items": ID,
                    "minItems": 1,
                    "maxItems": 50,
                },
                "command": {"type": "string", "pattern": "^[a-z_]+$", "maxLength": 50},
                "payload": {"type": "object"},
            },
            ["device_ids", "command"],
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "list_groups",
        "description": "Device groups (several lights, or plugs, worked as one): their devices, state and the commands they take.",
        "inputSchema": _schema({}, []),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "control_group",
        "description": "Send every device in a group a command at once: turn_on, turn_off, set_brightness, set_color_temp or set_color. Each command in list_groups has a call: pass its arguments (group_id, command, payload) as they are, changing only the value. May answer waiting_for_approval: a person must approve it first.",
        "inputSchema": _schema(
            {
                "group_id": ID,
                "command": {"type": "string", "pattern": "^[a-z_]+$", "maxLength": 50},
                "payload": {"type": "object"},
            },
            ["group_id", "command"],
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "list_scenes",
        "description": "The home's scenes, and whether you may run each.",
        "inputSchema": _schema({}, []),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "run_scene",
        "description": "Run a scene. May answer waiting_for_approval.",
        "inputSchema": _schema({"scene_id": ID}, ["scene_id"]),
        "annotations": {"readOnlyHint": False},
    },
    {
        "name": "set_away_mode",
        "description": "Turn the home's Away Mode on or off. May answer waiting_for_approval.",
        "inputSchema": _schema({"on": {"type": "boolean"}}, ["on"]),
        "annotations": {"readOnlyHint": False},
    },
    {
        "name": "list_cameras",
        "description": "The cameras whose events you may see (if the home allows it).",
        "inputSchema": _schema({}, []),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "list_camera_events",
        "description": "Recent camera events (what was seen, when, where), newest first; optionally one camera's.",
        "inputSchema": _schema(
            {
                "camera": {"type": "string", "maxLength": 64},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            [],
        ),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "get_event_snapshot",
        "description": "The snapshot image of a camera event (from list_camera_events). No video.",
        "inputSchema": _schema(
            {"event_id": {"type": "string", "maxLength": 80}}, ["event_id"]
        ),
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "invite_guest",
        "description": "Ask to invite someone as a guest of the home (an admin must approve it; they get the code, not you).",
        "inputSchema": _schema(
            {
                "email": {"type": "string", "maxLength": 255},
                "name": {"type": "string", "maxLength": 100},
            },
            ["email"],
        ),
        "annotations": {"readOnlyHint": False},
    },
    {
        "name": "check_approval",
        "description": "How a request that waited for approval went: waiting_for_approval, done, failed, denied or expired.",
        "inputSchema": _schema({"approval_id": ID}, ["approval_id"]),
        "annotations": {"readOnlyHint": True},
    },
]


def _arguments(arguments: dict[str, Any], tool: dict[str, Any]) -> dict[str, Any]:
    schema = tool["inputSchema"]
    unknown = set(arguments) - set(schema["properties"])
    missing = [k for k in schema["required"] if k not in arguments]
    if unknown or missing:
        raise AiError(422, f"arguments: unknown {sorted(unknown)}, missing {missing}")
    for name, value in arguments.items():
        kind = schema["properties"][name]["type"]
        spec = schema["properties"][name]
        ok = {
            "string": isinstance(value, str)
            and len(value) <= spec.get("maxLength", 200),
            "boolean": isinstance(value, bool),
            "object": isinstance(value, dict),
            "array": isinstance(value, list)
            and spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", 50)
            and all(isinstance(v, str) for v in value),
            "integer": isinstance(value, int)
            and not isinstance(value, bool)
            and spec.get("minimum", value) <= value <= spec.get("maximum", value),
        }[kind]
        if not ok:
            raise AiError(422, f"{name} must be a {kind}")
    return arguments


def call_tool(db: Session, caller: Caller, name: str, arguments: dict[str, Any]) -> Any:
    tool = next((t for t in TOOLS if t["name"] == name), None)
    if tool is None:
        raise AiError(404, f"no tool called {name}")
    args = _arguments(arguments, tool)
    if name == "get_home":
        return ai_actions.overview(db, caller)
    if name == "list_devices":
        return {
            "devices": ai_actions.devices(
                db, caller, args.get("room"), args.get("type")
            )
        }
    if name == "get_device":
        return ai_actions.get_device(db, caller, args["device_id"])
    if name == "control_device":
        command = args["command"]
        return ai_actions.control(
            db, caller, args["device_id"], command, args.get("payload") or {}
        )
    if name == "control_devices":
        ids = args.get("device_ids")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise AiError(422, "device_ids: a list of device ids")
        return ai_actions.control_many(
            db, caller, ids, args["command"], args.get("payload") or {}
        )
    if name == "list_groups":
        return {"groups": ai_groups.groups(db, caller)}
    if name == "control_group":
        return ai_groups.control_group(
            db, caller, args["group_id"], args["command"], args.get("payload") or {}
        )
    if name == "list_scenes":
        return {"scenes": ai_actions.scenes(db, caller)}
    if name == "run_scene":
        return ai_actions.run_scene(db, caller, args["scene_id"])
    if name == "set_away_mode":
        return ai_actions.set_away(db, caller, args["on"])
    if name == "list_cameras":
        return {"cameras": ai_cameras.cameras(db, caller)}
    if name == "list_camera_events":
        events = ai_cameras.events(
            db, caller, args.get("camera"), args.get("limit", 20)
        )
        return {"events": events}
    if name == "get_event_snapshot":
        kind, image = ai_cameras.snapshot(db, caller, args["event_id"])
        return Image(kind, image)
    if name == "invite_guest":
        return ai_requests.invite(db, caller, args["email"], args.get("name"))
    return ai_requests.for_agent(db, caller, args["approval_id"])


class Image:
    """A tool's answer that is a picture (MCP image content)."""

    def __init__(self, kind: str, data: bytes) -> None:
        self.kind = kind
        self.data = data


def _error(id_: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def handle(db: Session, caller: Caller, message: Any) -> dict[str, Any] | None:
    """One JSON-RPC message; None for a notification (no answer)."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "not a JSON-RPC 2.0 request")
    method = message.get("method")
    if "id" not in message:
        return None  # notifications/initialized and the like
    id_ = message["id"]
    if not isinstance(method, str):
        return _error(id_, -32600, "no method")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return _error(id_, -32602, "params must be an object")
    if method == "initialize":
        asked = params.get("protocolVersion")
        result: dict[str, Any] = {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[1],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER,
            "instructions": INSTRUCTIONS,
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return _error(id_, -32602, "tools/call needs a name and arguments")
        try:
            out = call_tool(db, caller, name, arguments)
            if isinstance(out, Image):
                image = base64.b64encode(out.data).decode()
                content = [{"type": "image", "data": image, "mimeType": out.kind}]
                return {
                    "jsonrpc": "2.0",
                    "id": id_,
                    "result": {"content": content, "isError": False},
                }
            result = {
                "content": [{"type": "text", "text": json.dumps(out, default=str)}],
                "isError": False,
            }
        except AiError as error:
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": f"Refused ({error.status_code}): {error.reason}",
                    }
                ],
                "isError": True,
            }
    else:
        return _error(id_, -32601, f"no method {method}")
    return {"jsonrpc": "2.0", "id": id_, "result": result}


@router.post("/mcp")
async def mcp(request: Request, db: Session = Depends(get_db)) -> Response:
    message: Any
    try:
        message = json.loads(await request.body())
    except ValueError:
        message = None  # answered once the key is checked
    messages = message if isinstance(message, list) else [message]
    calls = [
        m for m in messages if isinstance(m, dict) and m.get("method") == "tools/call"
    ]
    try:
        caller = await _authenticate(request, db, "mcp", action=bool(calls))
    except ai_access.RateLimited as limited:
        if isinstance(message, dict) and calls and "id" in message:
            # A tool call over the limit: an answer the agent reads (not a
            # refused request it may take for a broken connection).
            refused = {
                "jsonrpc": "2.0",
                "id": message["id"],
                "result": {
                    "content": [{"type": "text", "text": limited.reason}],
                    "isError": True,
                },
            }
            return JSONResponse(
                refused, headers={"Retry-After": str(limited.retry_after)}
            )
        raise _http(limited) from None
    except AiError as error:
        raise _http(error) from None
    if message is None:
        return JSONResponse(_error(None, -32700, "not JSON"), status_code=400)
    if isinstance(message, list):  # a batch (older clients)
        if not message or len(message) > 20:
            return JSONResponse(
                _error(None, -32600, "1 to 20 messages"), status_code=400
            )
        answers = [await run_in_threadpool(handle, db, caller, m) for m in message]
        found = [a for a in answers if a is not None]
        return JSONResponse(found) if found else Response(status_code=202)
    answer = await run_in_threadpool(handle, db, caller, message)
    if answer is None:
        return Response(status_code=202)
    return JSONResponse(answer)


@router.get("/mcp")
def mcp_stream() -> Response:
    """No server-sent stream: everything is answered at once."""
    return Response(status_code=405, headers={"Allow": "POST"})
