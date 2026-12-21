"""What AI agents can see and do (app/routes/ai_agent.py, through MCP or
REST), within their key and the home's rules (app/ai_access.py):

- see the home: its devices (not camera devices: camera events are in
  app/ai_cameras.py) with their state, its device groups (app/ai_groups.py),
  the scenes, Away Mode; a key that lists devices sees only those.
- control a device or a group, run a scene, switch Away Mode: as the home's rule for
  that command (or its kind) says. "approve": the request waits
  (app/ai_requests.py) until a person decides it; approving runs it. The
  agent asks how it went (check_approval).

A command is checked before anyone is asked, so nobody approves one that
cannot run. Everything an agent does is in the Activity Log.
"""

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import automation
from app.ai_access import (
    CATEGORIES,
    HIDDEN_TYPES,
    RULES,
    AiError,
    Caller,
    category_of,
)
from app.ai_commands import COMMANDS, example
from app.audit import record_event
from app.models import Device, DeviceGroup, Home, Scene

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


def device_out(caller: Caller, device: Device) -> dict[str, Any]:
    """A device as agents see it: its commands, each with whether they may
    use it now (allow) or a person must approve it first (approve)."""
    state = json.loads(device.state or "{}")
    commands = {}
    for command, payload in COMMANDS.get(device.type, {}).items():
        rule = caller.rule_for(device.type, command)
        if rule in ("allow", "approve"):
            commands[command] = {
                "payload": payload,  # what it takes, in words
                "example": example(device.type, command, state),  # send as is
                "control": rule,
            }
    return {
        "id": device.id,
        "name": device.name,
        "type": device.type,
        "room": device.room,
        "online": bool(device.online),
        "state": state,
        # its kind's rule: allow, approve (a person first), never, read only
        "control": caller.rule_for(device.type),
        "commands": commands,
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
    from app import ai_groups

    home = db.get(Home, caller.home_id)
    shown = devices(db, caller)
    return {
        "home": home.name if home else "",
        "away_mode": bool(automation.settings_for(db, caller.home_id).paused),
        "rooms": sorted({d["room"] for d in shown if d["room"]}),
        "devices": shown,
        "groups": ai_groups.groups(db, caller),
        "can_control": bool(caller.key.can_control),
        "rules": caller.rules,
    }


# ------------------------------------------------------------ scenes


def _scene_steps(db: Session, scene: Scene) -> list[tuple[Device, str]]:
    """(device, command) for each device a scene's steps change."""
    found: list[tuple[Device, str]] = []
    for step in json.loads(scene.steps or "[]"):
        command = str(step.get("command") or "")
        if step.get("kind") == "device":
            device = db.get(Device, step.get("id"))
            if device is not None:
                found.append((device, command))
        elif step.get("kind") == "group":
            from app.groups import members

            group = db.get(DeviceGroup, step.get("id"))
            if group is not None and group.home_id == scene.home_id:
                found += [(d, command) for d in members(db, group)]
    return found


def scene_rule(db: Session, caller: Caller, scene: Scene) -> str:
    """The scenes rule, or stricter: a scene that opens a garage door waits
    for approval if opening garage doors does."""
    if not caller.key.can_control:
        return "read only"
    rule = caller.rules["scenes"]
    allowed = _allowed_ids(caller)
    for device, command in _scene_steps(db, scene):
        if allowed is not None and device.id not in allowed:
            return "never"  # it changes devices this key may not control
        own = caller.rule_for(device.type, command or None)
        if own in STRICTNESS and STRICTNESS[own] > STRICTNESS[rule]:
            rule = own
    return rule


def scenes(db: Session, caller: Caller) -> list[dict[str, Any]]:
    found = db.scalars(
        select(Scene).where(Scene.home_id == caller.home_id).order_by(Scene.name)
    )
    return [
        {"id": s.id, "name": s.name, "control": scene_rule(db, caller, s)}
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
    from app.ai_requests import ask
    from app.routes.devices import CommandRejected, DeviceCommand, _new_state

    device = _device(db, caller, device_id)
    rule = caller.rule_for(device.type, command)
    kind = CATEGORIES[category_of(device.type) or "lights"][0].lower()
    _check(rule, f"{_words(command)} ({kind})")
    try:
        body = DeviceCommand(command=command, payload=payload or {})
    except ValueError:
        raise AiError(422, "command: lowercase letters and _ only") from None
    try:
        _new_state(db, device, body)  # will it run? (changes nothing)
    except CommandRejected as rejected:
        raise AiError(rejected.status_code, rejected.reason) from None
    if rule == "approve":
        summary = summary_of(device.name, command, body.payload)
        return ask(db, caller, "device", device.id, command, body.payload, summary)
    return run_action(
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


MAX_AT_ONCE = 50


def control_many(
    db: Session,
    caller: Caller,
    device_ids: list[str],
    command: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """The same command to several devices in one call (one action for the
    rate limit): each as control() would do it, one refused or failing not
    stopping the others. results: each device's answer, or its error."""
    if not device_ids or len(device_ids) > MAX_AT_ONCE:
        raise AiError(422, f"device_ids: 1 to {MAX_AT_ONCE}")
    results = []
    for device_id in dict.fromkeys(device_ids):  # each once, in order
        try:
            out = control(db, caller, device_id, command, payload)
            results.append({"device_id": device_id, **out})
        except AiError as error:
            db.rollback()
            results.append(
                {"device_id": device_id, "status": "refused", "reason": error.reason}
            )
    done = sum(1 for r in results if r.get("status") == "done")
    return {"done": done, "of": len(results), "results": results}


def run_scene(db: Session, caller: Caller, scene_id: str) -> dict[str, Any]:
    scene = db.get(Scene, scene_id)
    if scene is None or scene.home_id != caller.home_id:
        raise AiError(404, "no such scene")
    rule = scene_rule(db, caller, scene)
    _check(rule, "run this scene")
    if rule == "approve":
        from app.ai_requests import ask

        return ask(
            db, caller, "scene", scene.id, "run", {}, f"run the scene {scene.name}"
        )
    return run_action(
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
        from app.ai_requests import ask

        return ask(
            db,
            caller,
            "away",
            None,
            command,
            {},
            f"turn Away Mode {'on' if on else 'off'}",
        )
    return run_action(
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


def summary_of(device_name: str, command: str, payload: dict[str, Any]) -> str:
    """What a person is asked to approve, built here from the checked
    command (an announcement's words are shown quoted, cut short)."""
    parts = []
    for key, value in payload.items():
        shown = (
            f'"{str(value)[:80]}"'
            if isinstance(value, str) and key == "text"
            else value
        )
        parts.append(f"{key.replace('_', ' ')} {shown}")
    return f"{_words(command)} {device_name}" + (
        f" ({', '.join(parts)})" if parts else ""
    )


def run_action(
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
    elif kind == "group":
        from app.ai_groups import run_group

        audit = {"user_id": user_id, "home_id": home_id, "ip_address": address}
        out = run_group(db, home_id, target_id, command, payload, audit, via)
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
