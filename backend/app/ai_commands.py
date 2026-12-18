"""What AI agents may send each device type: command -> its payload, as
they read it (app/ai_actions.py). The home's rules can be set for each of
these (Settings > AI Agents > Permissions; app/ai_access.py)."""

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
