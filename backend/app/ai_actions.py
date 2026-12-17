"""What AI agents can see and do (app/routes/ai_agent.py, through MCP or
REST), within their key and the home's rules (app/ai_access.py):

- see the home: its devices (not cameras) with their state, the scenes,
  Away Mode; a key that lists devices sees only those.
- control a device, run a scene, switch Away Mode: as the home's rule for
  that kind of action says. "approve": the request waits (AiApproval) and
  the admins are told ("ai" alerts); an admin approves or denies it in
  Settings > AI Agents, and approving runs it. The agent asks how it went
  (check_approval).

A command is checked before anyone is asked, so nobody approves one that
cannot run. Everything an agent does is in the Activity Log.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import automation
from app.ai_access import CATEGORIES, HIDDEN_TYPES, RULES, AiError, Caller, category_of
from app.audit import record_event
from app.models import AiApproval, Device, DeviceGroup, Home, Scene, utcnow

# What each device type takes: command -> its payload (for agents to read).
COMMANDS: dict[str, dict[str, str]] = {
    "light": {
        "turn_on": "{}",
        "turn_off": "{}",
        "set_brightness": '{"brightness": 1-100}',
        "set_color_temp": '{"kelvin": 2000-6500}',
        "set_color": '{"color": "#rrggbb"}',
    },
    "plug": {"turn_on": "{}", "turn_off": "{}"},
    "thermostat": {
        "set_temperature": '{"temperature": number} (heat set point, or the only one)',
        "set_cool_temperature": '{"temperature": number}',
        "set_mode": '{"mode": one of state.modes}',
        "set_fan": '{"fan": "auto" or "on"}',
        "set_hold": '{"hold": "schedule", "temporary" or "permanent"}',
    },
    "water_heater": {
        "set_temperature": '{"temperature": number}',
        "turn_on": "{}",
        "turn_off": "{}",
        "set_mode": '{"mode": one of state.modes}',
        "set_away": '{"away": true or false}',
        "resume_schedule": "{}",
    },
    "tv": {
        "turn_on": "{}",
        "turn_off": "{}",
        "volume_up": "{}",
        "volume_down": "{}",
        "set_volume": '{"level": 0-100}',
        "toggle_mute": "{}",
        "channel_up": "{}",
        "channel_down": "{}",
        "set_channel": '{"channel": number}',
        "set_input": '{"source": "tv", "hdmi1"... }',
        "launch_app": '{"app": "netflix", "youtube"...}',
        "press_key": '{"key": "up", "down", "left", "right", "enter", "back", "home"...}',
    },
    "speaker": {
        "play": "{}",
        "pause": "{}",
        "set_volume": '{"volume": 0-100}',
        "announce": '{"text": "words to say"}',
    },
    "garage_door": {
        "open": "{}",
        "close": "{}",
        "stop": "{}",
        "light_on": "{}",
        "light_off": "{}",
        "lock": "{} (the wall button and remotes stop working)",
        "unlock": "{}",
    },
}
STRICTNESS = {rule: n for n, rule in enumerate(RULES)}  # allow < approve < never


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _allowed_ids(caller: Caller) -> set[str] | None:
    if caller.key.devices is None:
        return None
    return set(json.loads(caller.key.devices))


def _visible(caller: Caller, device: Device) -> bool:
    if device.home_id != caller.home_id or device.type in HIDDEN_TYPES:
        return False
    allowed = _allowed_ids(caller)
    return allowed is None or device.id in allowed


def _rule_for(caller: Caller, device: Device) -> str:
    """allow, approve or never for this key and device; "read only" when
    the key or the device cannot be controlled."""
    category = category_of(device.type)
    if not caller.key.can_control or category is None:
        return "read only"
    return caller.rules[category]


def device_out(caller: Caller, device: Device) -> dict[str, Any]:
    rule = _rule_for(caller, device)
    return {
        "id": device.id,
        "name": device.name,
        "type": device.type,
        "room": device.room,
        "online": bool(device.online),
        "state": json.loads(device.state or "{}"),
        "control": rule,  # allow, approve (asks a person first), never, read only
        "commands": COMMANDS.get(device.type, {})
        if rule in ("allow", "approve")
        else {},
    }


def devices(
    db: Session, caller: Caller, room: str | None = None, kind: str | None = None
) -> list[dict[str, Any]]:
    found = db.scalars(
        select(Device).where(Device.home_id == caller.home_id).order_by(Device.name)
    )
    return [
        device_out(caller, d)
        for d in found
        if _visible(caller, d)
        and (room is None or (d.room or "").lower() == room.lower())
        and (kind is None or d.type == kind)
    ]


def _device(db: Session, caller: Caller, device_id: str) -> Device:
    device = db.get(Device, device_id)
    if device is None or not _visible(caller, device):
        raise AiError(404, "no such device (or this key may not see it)")
    return device


def get_device(db: Session, caller: Caller, device_id: str) -> dict[str, Any]:
    return device_out(caller, _device(db, caller, device_id))


def overview(db: Session, caller: Caller) -> dict[str, Any]:
    home = db.get(Home, caller.home_id)
    shown = devices(db, caller)
    return {
        "home": home.name if home else "",
        "away_mode": bool(automation.settings_for(db, caller.home_id).paused),
        "rooms": sorted({d["room"] for d in shown if d["room"]}),
        "devices": shown,
        "can_control": bool(caller.key.can_control),
        "rules": caller.rules,
    }


# ------------------------------------------------------------ scenes


def _scene_devices(db: Session, scene: Scene) -> list[Device]:
    found: list[Device] = []
    for step in json.loads(scene.steps or "[]"):
        if step.get("kind") == "device":
            device = db.get(Device, step.get("id"))
            if device is not None:
                found.append(device)
        elif step.get("kind") == "group":
            from app.groups import members

            group = db.get(DeviceGroup, step.get("id"))
            if group is not None and group.home_id == scene.home_id:
                found += members(db, group)
    return found


def _scene_rule(db: Session, caller: Caller, scene: Scene) -> str:
    """The scenes rule, or stricter: a scene that opens a garage door waits
    for approval if garage doors do."""
    if not caller.key.can_control:
        return "read only"
    rule = caller.rules["scenes"]
    allowed = _allowed_ids(caller)
    for device in _scene_devices(db, scene):
        if allowed is not None and device.id not in allowed:
            return "never"  # it changes devices this key may not control
        category = category_of(device.type)
        if category and STRICTNESS[caller.rules[category]] > STRICTNESS[rule]:
            rule = caller.rules[category]
    return rule


def scenes(db: Session, caller: Caller) -> list[dict[str, Any]]:
    found = db.scalars(
        select(Scene).where(Scene.home_id == caller.home_id).order_by(Scene.name)
    )
    return [
        {"id": s.id, "name": s.name, "control": _scene_rule(db, caller, s)}
        for s in found
    ]


# ------------------------------------------------------------ doing


def _check(rule: str, what: str) -> None:
    if rule == "read only":
        raise AiError(403, "this key may only read")
    if rule == "never":
        raise AiError(
            403, f"AI agents may not {what} in this home (Settings > AI Agents)"
        )


def control(
    db: Session, caller: Caller, device_id: str, command: str, payload: dict[str, Any]
) -> dict[str, Any]:
    from app.routes.devices import CommandRejected, DeviceCommand, _new_state

    device = _device(db, caller, device_id)
    rule = _rule_for(caller, device)
    _check(
        rule, f"control {CATEGORIES[category_of(device.type) or 'lights'][0].lower()}"
    )
    try:
        body = DeviceCommand(command=command, payload=payload or {})
    except ValueError:
        raise AiError(422, "command: lowercase letters and _ only") from None
    try:
        _new_state(db, device, body)  # will it run? (changes nothing)
    except CommandRejected as rejected:
        raise AiError(rejected.status_code, rejected.reason) from None
    summary = f"{_words(command)} {device.name}" + (
        f" {json.dumps(payload)}" if payload else ""
    )
    if rule == "approve":
        return _ask(db, caller, "device", device.id, command, payload or {}, summary)
    return _run(
        db,
        caller.home_id,
        caller.key.name,
        caller.address,
        None,
        "device",
        device.id,
        command,
        payload or {},
    )


def run_scene(db: Session, caller: Caller, scene_id: str) -> dict[str, Any]:
    scene = db.get(Scene, scene_id)
    if scene is None or scene.home_id != caller.home_id:
        raise AiError(404, "no such scene")
    rule = _scene_rule(db, caller, scene)
    _check(rule, "run this scene")
    if rule == "approve":
        return _ask(
            db, caller, "scene", scene.id, "run", {}, f"run the scene {scene.name}"
        )
    return _run(
        db,
        caller.home_id,
        caller.key.name,
        caller.address,
        None,
        "scene",
        scene.id,
        "run",
        {},
    )


def set_away(db: Session, caller: Caller, on: bool) -> dict[str, Any]:
    rule = caller.rules["away_mode"] if caller.key.can_control else "read only"
    _check(rule, "switch Away Mode")
    command = "away_on" if on else "away_off"
    if rule == "approve":
        return _ask(
            db,
            caller,
            "away",
            None,
            command,
            {},
            f"turn Away Mode {'on' if on else 'off'}",
        )
    return _run(
        db,
        caller.home_id,
        caller.key.name,
        caller.address,
        None,
        "away",
        None,
        command,
        {},
    )


def _words(command: str) -> str:
    return command.replace("_", " ")


def _run(
    db: Session,
    home_id: str,
    key_name: str,
    address: str | None,
    user_id: str | None,
    kind: str,
    target_id: str | None,
    command: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Do it now (allowed, or just approved by user_id)."""
    from app.routes.devices import CommandRejected, DeviceCommand, apply_command

    via = f"AI agent: {key_name}"
    details = {"agent": key_name, "kind": kind, "target": target_id, "command": command}
    if kind == "device":
        device = db.get(Device, target_id)
        if device is None or device.home_id != home_id:
            raise AiError(404, "the device was removed")
        audit = {"user_id": user_id, "home_id": home_id, "ip_address": address}
        try:
            state = apply_command(
                db,
                device,
                DeviceCommand(command=command, payload=payload),
                audit,
                via=via,
            )
        except CommandRejected as rejected:
            raise AiError(rejected.status_code, rejected.reason) from None
        out: dict[str, Any] = {"status": "done", "device": device.name, "state": state}
    elif kind == "scene":
        scene = db.get(Scene, target_id)
        if scene is None or scene.home_id != home_id:
            raise AiError(404, "the scene was removed")
        result = automation.run_scene(db, scene, user_id, f"scene {scene.name} ({via})")
        out = {"status": "done", "scene": scene.name, "result": result}
    else:
        on = command == "away_on"
        automation.save_settings(db, home_id, {"paused": on})
        out = {"status": "done", "away_mode": on}
    record_event(
        db,
        "ai_action",
        user_id=user_id,
        home_id=home_id,
        ip_address=address,
        details=details,
    )
    return out


# ------------------------------------------------------------ approvals


def _ask(
    db: Session,
    caller: Caller,
    kind: str,
    target_id: str | None,
    command: str,
    payload: dict[str, Any],
    summary: str,
) -> dict[str, Any]:
    from app import alerts

    minutes = caller.settings.approval_minutes
    row = AiApproval(
        home_id=caller.home_id,
        key_id=caller.key.id,
        key_name=caller.key.name,
        kind=kind,
        target_id=target_id,
        command=command,
        payload=json.dumps(payload),
        summary=summary[:200],
        status="pending",
        created_at=utcnow(),
        expires_at=utcnow() + timedelta(minutes=minutes),
    )
    db.add(row)
    db.commit()
    record_event(
        db,
        "ai_approval_asked",
        home_id=caller.home_id,
        ip_address=caller.address,
        details={"agent": caller.key.name, "summary": row.summary},
    )
    alerts.deliver(
        db,
        caller.home_id,
        "ai",
        f"AI agent asks: {row.summary}",
        f"{caller.key.name} asks to {row.summary}. Approve or deny it in Settings › AI Agents within {minutes} minute{'s' if minutes != 1 else ''}.",
        f"ai-{row.id}",
    )
    return {
        **approval_out(row),
        "message": "A person must approve this first: ask again with check_approval.",
    }


def _expire(db: Session, row: AiApproval) -> None:
    if row.status == "pending" and _aware(row.expires_at) <= utcnow():
        row.status = "expired"
        db.commit()


def approval_out(row: AiApproval) -> dict[str, Any]:
    return {
        "approval_id": row.id,
        "status": "waiting_for_approval" if row.status == "pending" else row.status,
        "summary": row.summary,
        "key": row.key_name,
        "asked_at": _aware(row.created_at).isoformat(),
        "expires_at": _aware(row.expires_at).isoformat(),
        "result": json.loads(row.result) if row.result else None,
    }


def approval(db: Session, caller: Caller, approval_id: str) -> dict[str, Any]:
    row = db.get(AiApproval, approval_id)
    if row is None or row.home_id != caller.home_id or row.key_id != caller.key.id:
        raise AiError(404, "no such request")
    _expire(db, row)
    return approval_out(row)


def pending(db: Session, home_id: str) -> list[AiApproval]:
    rows = list(
        db.scalars(
            select(AiApproval)
            .where(AiApproval.home_id == home_id)
            .order_by(AiApproval.created_at.desc())
            .limit(30)
        )
    )
    for row in rows:
        _expire(db, row)
    return rows


def decide(
    db: Session, home_id: str, approval_id: str, approve: bool, user_id: str
) -> AiApproval:
    row = db.get(AiApproval, approval_id)
    if row is None or row.home_id != home_id:
        raise AiError(404, "no such request")
    _expire(db, row)
    if row.status != "pending":
        raise AiError(409, f"this request is {row.status} already")
    row.decided_at = utcnow()
    row.decided_by = user_id
    if not approve:
        row.status = "denied"
        db.commit()
    else:
        try:
            result = _run(
                db,
                home_id,
                row.key_name,
                None,
                user_id,
                row.kind,
                row.target_id,
                row.command,
                json.loads(row.payload or "{}"),
            )
            row.status = "done"
            row.result = json.dumps(result, default=str)
        except AiError as error:
            row.status = "failed"
            row.result = json.dumps({"reason": error.reason})
        db.commit()
    record_event(
        db,
        "ai_approval_decided",
        user_id=user_id,
        home_id=home_id,
        details={"agent": row.key_name, "summary": row.summary, "status": row.status},
    )
    return row
