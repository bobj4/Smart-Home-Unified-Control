"""What AI agents may send each device type: command -> its payload, as
they read it (app/ai_actions.py), and a payload ready to send as it is
(example). The home's rules can be set for each of these (Settings > AI
Agents > Permissions; app/ai_access.py)."""

from typing import Any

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


# A payload for each command that can be sent as it is ({} for the rest).
EXAMPLES: dict[str, dict[str, dict[str, Any]]] = {
    "light": {
        "set_brightness": {"brightness": 50},
        "set_color_temp": {"kelvin": 2700},
        "set_color": {"color": "#ff8800"},
    },
    "thermostat": {"set_fan": {"fan": "auto"}, "set_hold": {"hold": "schedule"}},
    "water_heater": {"set_away": {"away": True}},
    "tv": {
        "set_volume": {"level": 20},
        "set_channel": {"channel": 5},
        "set_input": {"source": "hdmi1"},
        "launch_app": {"app": "netflix"},
        "press_key": {"key": "enter"},
    },
    "speaker": {"set_volume": {"volume": 30}, "announce": {"text": "Dinner is ready"}},
}

_NOW = {  # examples from the device's own state: its current value
    ("thermostat", "set_temperature"): (
        "heat_setpoint",
        "target_temperature",
        "temperature",
    ),
    ("thermostat", "set_cool_temperature"): ("cool_setpoint", "target_temperature"),
    ("water_heater", "set_temperature"): (
        "set_point",
        "target_temperature",
        "temperature",
    ),
}


def example(device_type: str, command: str, state: dict[str, Any]) -> dict[str, Any]:
    """A payload for this command, ready to send: the device's own current
    value where there is one (temperatures in its unit, its own modes)."""
    for key in _NOW.get((device_type, command), ()):
        if isinstance(state.get(key), int | float):
            return {"temperature": state[key]}
    if command == "set_mode":
        modes = state.get("modes")
        if isinstance(modes, list) and modes:
            return {"mode": modes[0]}
    return dict(EXAMPLES.get(device_type, {}).get(command, {}))
