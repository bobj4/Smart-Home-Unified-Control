"""Speakers (type "speaker", Sonos): the commands and the state they leave.

- play, pause: {"playing"};
- set_volume {"volume": 0-100};
- announce {"text" (up to 300 characters, may be empty), "chime" (true by
  default), "volume" (5-100, optional: as it is)}: a chime, then the words
  (app/announce.py); what was playing comes back after. The state does not
  change.
"""

from typing import Any

SPEAKER_COMMANDS = ("play", "pause", "set_volume", "announce")
MAX_TEXT = 300


class SpeakerError(Exception):
    def __init__(self, status_code: int, reason: str) -> None:
        self.status_code = status_code
        self.reason = reason


def _whole(payload: dict[str, Any], key: str, low: int, high: int) -> int:
    value = payload.get(key)
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not low <= value <= high
    ):
        raise SpeakerError(422, f"{key} must be a whole number from {low} to {high}")
    return value


def speaker_state(
    state: dict[str, Any], command: str, payload: dict[str, Any]
) -> dict[str, Any]:
    if command in ("play", "pause"):
        if payload:
            raise SpeakerError(422, "no payload")
        return {**state, "playing": command == "play"}
    if command == "set_volume":
        if set(payload) != {"volume"}:
            raise SpeakerError(422, "payload must contain exactly: volume")
        return {**state, "volume": _whole(payload, "volume", 0, 100)}
    if command == "announce":
        extra = set(payload) - {"text", "chime", "volume"}
        if extra:
            raise SpeakerError(422, f"unknown: {', '.join(sorted(extra))}")
        text = payload.get("text", "")
        if not isinstance(text, str) or len(text) > MAX_TEXT:
            raise SpeakerError(422, f"text: up to {MAX_TEXT} characters")
        if not isinstance(payload.get("chime", True), bool):
            raise SpeakerError(422, "chime must be true or false")
        if "volume" in payload:
            _whole(payload, "volume", 5, 100)
        if not text.strip() and payload.get("chime") is False:
            raise SpeakerError(422, "say something, or play the chime")
        return dict(state)
    raise SpeakerError(422, "unsupported command")
