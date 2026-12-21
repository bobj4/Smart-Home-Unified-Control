"""Device groups for AI agents (app/routes/ai_agent.py: list_groups and
control_group in MCP, /api/v1/ai/groups in REST).

An agent sees a group if its key sees at least one of the group's devices,
with those devices listed. It may send a group what the app's own group
controls take (on, off, brightness, white, color), to the devices that take
it (plugs only on and off), as the strictest rule among them says: one
light whose command waits for approval makes the group's wait, and a group
with a device the key may not control is never allowed (as for scenes).
"""

from typing import Any

from sqlalchemy.orm import Session

from app.ai_access import AiError, Caller
from app.ai_actions import STRICTNESS, _allowed_ids, _check, _visible, _words
from app.ai_commands import COMMANDS, example
from app.groups import GROUP_COMMANDS, group_out, list_groups, members
from app.models import Device, DeviceGroup


def _takes(device: Device, command: str) -> bool:
    if device.type == "light":
        return True
    return device.type == "plug" and command in ("turn_on", "turn_off")


def _group(db: Session, caller: Caller, group_id: str) -> DeviceGroup:
    group = db.get(DeviceGroup, group_id)
    if group is None or group.home_id != caller.home_id or not _seen(db, caller, group):
        raise AiError(404, "no such group (or this key may not see it)")
    return group


def _seen(db: Session, caller: Caller, group: DeviceGroup) -> list[Device]:
    return [d for d in members(db, group) if _visible(caller, d)]


def group_rule(db: Session, caller: Caller, group: DeviceGroup, command: str) -> str:
    """allow, approve, never or read only, for this command to this group."""
    if not caller.key.can_control:
        return "read only"
    taking = [d for d in members(db, group) if _takes(d, command)]
    if not taking:
        return "never"
    allowed = _allowed_ids(caller)
    if allowed is not None and any(d.id not in allowed for d in taking):
        return "never"  # it changes devices this key may not control
    rules = [caller.rule_for(d.type, command) for d in taking]
    if any(r not in STRICTNESS for r in rules):
        return "never"
    return max(rules, key=lambda r: STRICTNESS[r])


def group_view(db: Session, caller: Caller, group: DeviceGroup) -> dict[str, Any]:
    """A group as agents see it. Each command as for a device (what it takes
    in words, an example to send as it is, allow or approve), and the call to
    make (control_group's arguments), so an agent need not work it out."""
    out = group_out(db, group)
    seen = _seen(db, caller, group)
    commands = {}
    for command in GROUP_COMMANDS:
        rule = group_rule(db, caller, group, command)
        if rule not in ("allow", "approve"):
            continue
        taker = next(d for d in seen if _takes(d, command))  # one exists: allowed
        payload = example(taker.type, command, {})
        commands[command] = {
            "payload": COMMANDS[taker.type][command],
            "example": payload,
            "control": rule,
            "call": {"group_id": group.id, "command": command, "payload": payload},
        }
    return {
        "id": group.id,
        "name": group.name,
        "room": out["room"],
        "online": out["online"],
        "state": out["state"],
        "devices": [{"id": d.id, "name": d.name, "type": d.type} for d in seen],
        "commands": commands,
    }


def groups(db: Session, caller: Caller) -> list[dict[str, Any]]:
    return [
        group_view(db, caller, g)
        for g in list_groups(db, caller.home_id)
        if _seen(db, caller, g)
    ]


def get_group(db: Session, caller: Caller, group_id: str) -> dict[str, Any]:
    return group_view(db, caller, _group(db, caller, group_id))


def control_group(
    db: Session, caller: Caller, group_id: str, command: str, payload: dict[str, Any]
) -> dict[str, Any]:
    from app.ai_actions import run_action
    from app.ai_requests import ask
    from app.routes.devices import CommandRejected, DeviceCommand, _new_state

    group = _group(db, caller, group_id)
    if command not in GROUP_COMMANDS:
        raise AiError(422, "groups take " + ", ".join(GROUP_COMMANDS))
    rule = group_rule(db, caller, group, command)
    _check(rule, f"{_words(command)} this group")
    try:
        body = DeviceCommand(command=command, payload=payload or {})
    except ValueError:
        raise AiError(422, "command: lowercase letters and _ only") from None
    for device in members(db, group):  # will it run? (changes nothing)
        if _takes(device, command):
            try:
                _new_state(db, device, body)
            except CommandRejected as rejected:
                raise AiError(rejected.status_code, rejected.reason) from None
    if rule == "approve":
        from app.ai_actions import summary_of

        summary = summary_of(f"the group {group.name}", command, body.payload)
        return ask(db, caller, "group", group.id, command, body.payload, summary)
    return run_action(
        db,
        caller.home_id,
        caller.key.name,
        caller.address,
        None,
        "group",
        group.id,
        command,
        payload or {},
    )


def run_group(
    db: Session,
    home_id: str,
    group_id: str | None,
    command: str,
    payload: dict[str, Any],
    audit: dict[str, Any],
    via: str,
) -> dict[str, Any]:
    """Do it now: each device that takes it (one failing does not stop the
    others)."""
    from app.routes.devices import CommandRejected, DeviceCommand, apply_command

    group = db.get(DeviceGroup, group_id)
    if group is None or group.home_id != home_id:
        raise AiError(404, "the group was removed")
    body = DeviceCommand(command=command, payload=payload)
    results = []
    for device in members(db, group):
        if not _takes(device, command):
            continue
        try:
            apply_command(db, device, body, audit, via=via)
            results.append({"device": device.name, "ok": True})
        except CommandRejected as rejected:
            db.rollback()
            results.append(
                {"device": device.name, "ok": False, "reason": rejected.reason}
            )
    worked = sum(1 for r in results if r["ok"])
    status = (
        "done" if worked == len(results) else "failed" if not worked else "partly done"
    )
    return {"status": status, "group": group.name, "results": results}
