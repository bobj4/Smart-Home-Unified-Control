"""Camera events for AI agents (Frigate), when the home's rule for "Camera
events and snapshots" allows it: the cameras chosen in Settings > AI Agents
> Permissions (all, or some), their events, and an event's snapshot. Never
clips or video. An event's snapshot only for an event of those cameras
(checked as for guests: routes/frigate._event_allowed)."""

from typing import Any

from sqlalchemy.orm import Session

from app import ai_access
from app.ai_access import AiError, Caller
from app.frigate_home import FrigateUnavailable, call, client_for_home

MAX_SNAPSHOT = 5_000_000  # bytes


def _allowed(caller: Caller) -> list[str] | None:
    if caller.rules["cameras"] != "allow":
        raise AiError(403, "AI agents may not see camera events in this home")
    return ai_access.cameras_of(caller.settings)


def _who(caller: Caller) -> str:
    return f"ai:{caller.key.id}"  # the events it was shown, kept apart from people's


def cameras(db: Session, caller: Caller) -> list[str]:
    chosen = _allowed(caller)
    try:
        found: list[str] = call(client_for_home(db, caller.home_id).cameras)
    except FrigateUnavailable as error:
        raise AiError(error.status_code, error.reason) from None
    return [c for c in found if chosen is None or c in chosen]


def events(
    db: Session, caller: Caller, camera: str | None, limit: int
) -> list[dict[str, Any]]:
    from app.routes.frigate import _remember

    names = cameras(db, caller)
    if camera is not None and camera not in names:
        raise AiError(404, "no such camera (or agents may not see it)")
    try:
        client = client_for_home(db, caller.home_id)
        found: list[dict[str, Any]] = []
        for name in [camera] if camera else names:
            found += call(lambda name=name: client.events(limit, name))
    except FrigateUnavailable as error:
        raise AiError(error.status_code, error.reason) from None
    found.sort(key=lambda e: float(e.get("start_time") or 0), reverse=True)
    found = found[:limit]
    _remember(_who(caller), caller.home_id, found)
    return found


def snapshot(db: Session, caller: Caller, event_id: str) -> tuple[str, bytes]:
    """(its content type, the image) for an event of a camera it may see."""
    from app.routes.frigate import _event_allowed

    names = set(cameras(db, caller))
    try:
        client = client_for_home(db, caller.home_id)
        if not _event_allowed(client, _who(caller), caller.home_id, event_id, names):
            raise AiError(404, "no such event (or agents may not see it)")
        media = call(lambda: client.thumbnail(event_id))
    except FrigateUnavailable as error:
        raise AiError(error.status_code, error.reason) from None
    image = b"".join(media.body)
    if len(image) > MAX_SNAPSHOT:
        raise AiError(502, "the snapshot is too large")
    return media.content_type, image
