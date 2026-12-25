"""Live Cync state: while the server runs, each home with Cync turned on and
a saved login keeps one connection to Cync open and stores state reports as
they arrive, so the app shows changes made anywhere within seconds.

A new login (Settings > Integrations > GE Cync) starts a new connection with
it at the next check. A dropped connection is tried again after
RETRY_SECONDS, doubling each time to RETRY_MAX; a refused login waits
LOGIN_RETRY_SECONDS, doubling to LOGIN_RETRY_MAX (Cync locks accounts that
keep failing), and shows as the integration's connection problem (and so
its alert, app/alerts). A connection that opens starts the waits again."""

import asyncio
import logging
from typing import Any

from sqlalchemy import select

from app import credentials, cync_home, integration_status
from app.db_config import SessionLocal
from app.features import integration_enabled
from app.integrations import cync
from app.models import Home
from app.vault import VaultError

CHECK_SECONDS = 60  # how often to look for homes to start or stop
RETRY_SECONDS = 30  # after a dropped or failed connection (doubling)
RETRY_MAX = 600
LOGIN_RETRY_SECONDS = 300  # after a refused login (doubling)
LOGIN_RETRY_MAX = 1800
LOGIN_REFUSED = "Cync refused the login: log in again"
log = logging.getLogger(__name__)
_listeners: dict[str, asyncio.Task[None]] = {}
# home id -> (open pycync connection, its event loop), while connected
_open: dict[str, tuple[Any, asyncio.AbstractEventLoop]] = {}
_tokens: dict[str, dict[str, Any]] = {}  # home id -> the login it listens with
_sleep = asyncio.sleep  # (tests)


def connection(home_id: str) -> tuple[Any, asyncio.AbstractEventLoop] | None:
    """The live connection for a home, if one is open (for commands)."""
    return _open.get(home_id)


def wanted_homes() -> dict[str, dict[str, Any]]:
    """Home id -> saved Cync tokens, for homes that should be listening."""
    found: dict[str, dict[str, Any]] = {}
    with SessionLocal() as db:
        for home_id in db.scalars(select(Home.id)).all():
            if not integration_enabled(db, home_id, cync_home.INTEGRATION):
                continue
            try:
                saved = credentials.load(db, home_id, cync_home.INTEGRATION)
            except VaultError:
                continue
            if saved and saved.get("tokens"):
                found[home_id] = saved["tokens"]
    return found


def _store(home_id: str, states: dict[str, dict[str, Any]]) -> None:
    with SessionLocal() as db:
        cync_home.store_states(db, home_id, states)


def _refused(error: Exception) -> bool:
    return (
        isinstance(error, cync.CyncLoginError)
        or type(error).__name__ == "AuthFailedError"
    )


async def _listen(home_id: str, tokens: dict[str, Any]) -> None:
    async def on_states(states: dict[str, dict[str, Any]]) -> None:
        await asyncio.to_thread(_store, home_id, states)

    loop = asyncio.get_running_loop()
    opened = False

    def on_open(api: Any) -> None:
        nonlocal opened
        opened = True
        _open[home_id] = (api, loop)
        integration_status.worked(home_id, cync_home.INTEGRATION)

    wait = 0.0
    while True:
        opened = False
        refused = False
        try:
            await cync.listen(tokens, on_states, on_open=on_open)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # reconnect later; never stop the server
            refused = _refused(error)
            log.info("Cync live connection ended: %s", type(error).__name__)
        finally:
            _open.pop(home_id, None)
        if refused:
            integration_status.failed(home_id, cync_home.INTEGRATION, LOGIN_REFUSED)
            wait = (
                LOGIN_RETRY_SECONDS
                if opened or wait < LOGIN_RETRY_SECONDS
                else wait * 2
            )
            wait = min(wait, LOGIN_RETRY_MAX)
        else:
            wait = RETRY_SECONDS if opened or not wait else min(wait * 2, RETRY_MAX)
        await _sleep(wait)


async def check_once() -> None:
    wanted = await asyncio.to_thread(wanted_homes)
    for home_id in list(_listeners):
        stale = wanted.get(home_id) != _tokens.get(home_id)  # a new login
        if home_id not in wanted or stale or _listeners[home_id].done():
            _listeners.pop(home_id).cancel()
            _tokens.pop(home_id, None)
    for home_id, tokens in wanted.items():
        if home_id not in _listeners:
            _tokens[home_id] = tokens
            _listeners[home_id] = asyncio.create_task(_listen(home_id, tokens))


async def run_forever() -> None:
    try:
        while True:
            await check_once()
            await asyncio.sleep(CHECK_SECONDS)
    finally:
        for task in _listeners.values():
            task.cancel()
        _listeners.clear()
        _tokens.clear()
