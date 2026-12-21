"""The largest request the app takes (SEC-99).

Without a limit a request of any size was read into memory before anything
looked at it, the login included: one 300 MB request took 660 MB, so a few
at once could stop the server. Here a request that says it is larger is
answered 413 without reading it, and one that keeps sending past the limit
is cut off at the limit.

The largest real request is a background picture: 3 MB, about 4 MB as
base64 in JSON.
"""

import json

from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_REQUEST_BYTES = 8 * 1024 * 1024


class _TooLarge(Exception):
    pass


async def _refuse(send: Send) -> None:
    body = json.dumps({"detail": "Request too large"}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"connection", b"close"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class BodyLimitMiddleware:
    """Pure ASGI, outermost: nothing below it sees more than the limit."""

    def __init__(self, app: ASGIApp, limit: int = MAX_REQUEST_BYTES) -> None:
        self.app = app
        self.limit = limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    said = int(value)
                except ValueError:
                    said = -1
                if said < 0 or said > self.limit:
                    await _refuse(send)
                    return
        seen = 0
        started = False

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.limit:
                    raise _TooLarge
            return message

        async def watched(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except _TooLarge:
            if not started:
                await _refuse(send)
