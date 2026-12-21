"""Secrets in request addresses stay out of the logs (SEC-100).

A webhook input's address is its secret (/api/v1/hooks/input/<token>/on),
and query strings can carry one-time codes (the SmartThings sign-in's code).
The server's request log and the activity log's verbose_request rows show
such addresses with the secret replaced and without the query string.
"""

import logging
import re

_SECRET_PATHS = (re.compile(r"^(/api/v1/hooks/input/)[^/?]+"),)
HIDDEN = "…"


def safe_path(path: str) -> str:
    """The path to log: secrets replaced, no query string."""
    path = path.split("?", 1)[0]
    for pattern in _SECRET_PATHS:
        path = pattern.sub(rf"\g<1>{HIDDEN}", path)
    return path


class AccessLogRedaction(logging.Filter):
    """For uvicorn's request log, whose arguments are (client, method, path
    with query, HTTP version, status)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = (*args[:2], safe_path(args[2]), *args[3:])
        return True


def install() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, AccessLogRedaction) for f in access.filters):
        access.addFilter(AccessLogRedaction())
