"""The live Cync connection: a new login is used at once (before, the old one
was kept until a restart), a refused login is not tried every 30 seconds
(Cync locks accounts that keep failing) and shows as the connection problem."""

import asyncio
import concurrent.futures

import pytest

from app import cync_live, integration_status
from app.integrations import cync

HOME = "home-1"


def run(coroutine):
    # In its own thread: the browser tests keep an event loop running here.
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


@pytest.fixture(autouse=True)
def _clean():
    integration_status.clear()
    cync_live._listeners.clear()
    cync_live._tokens.clear()
    yield
    integration_status.clear()
    cync_live._listeners.clear()
    cync_live._tokens.clear()


def waits_after(monkeypatch, attempt, times):
    """Run the listener until it has waited `times` times: the waits."""
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        if len(waits) >= times:
            raise asyncio.CancelledError

    async def listen(tokens, on_states, poll_seconds=15, on_open=None):
        await attempt(on_open)

    monkeypatch.setattr(cync_live, "_sleep", sleep)
    monkeypatch.setattr(cync, "listen", listen)

    async def go():
        with pytest.raises(asyncio.CancelledError):
            await cync_live._listen(HOME, {"access_token": "a"})

    run(go())
    return waits


def test_a_refused_login_waits_longer_each_time(monkeypatch):
    async def refused(on_open):
        raise cync.CyncLoginError("Cync refused the login: log in again")

    waits = waits_after(monkeypatch, refused, 5)
    assert waits == [300, 600, 1200, 1800, 1800]  # not every 30 seconds
    assert (
        integration_status.for_home(HOME)["cync"]["reason"] == cync_live.LOGIN_REFUSED
    )


def test_pycyncs_own_refusal_counts_too(monkeypatch):
    class AuthFailedError(Exception):
        pass

    async def refused(on_open):
        raise AuthFailedError()

    assert waits_after(monkeypatch, refused, 2) == [300, 600]


def test_a_dropped_connection_waits_a_little_longer_each_time(monkeypatch):
    async def dropped(on_open):
        raise OSError("connection reset")

    assert waits_after(monkeypatch, dropped, 7) == [30, 60, 120, 240, 480, 600, 600]
    assert integration_status.for_home(HOME) == {}  # not a login problem


def test_a_connection_that_opens_starts_again_and_clears_the_problem(monkeypatch):
    integration_status.failed(HOME, "cync", cync_live.LOGIN_REFUSED)

    async def opens_then_drops(on_open):
        on_open("api")
        raise OSError("connection reset")

    assert waits_after(monkeypatch, opens_then_drops, 3) == [30, 30, 30]
    assert integration_status.for_home(HOME) == {}


def test_a_new_login_is_used_at_once(monkeypatch):
    started = []
    logins = iter(
        [{"access_token": "old"}, {"access_token": "old"}, {"access_token": "new"}]
    )

    async def listen(tokens, on_states, poll_seconds=15, on_open=None):
        started.append(tokens["access_token"])
        await asyncio.sleep(3600)

    monkeypatch.setattr(cync, "listen", listen)
    monkeypatch.setattr(cync_live, "wanted_homes", lambda: {HOME: next(logins)})

    async def go():
        await cync_live.check_once()
        await asyncio.sleep(0.05)
        await cync_live.check_once()  # the same login: kept
        await asyncio.sleep(0.05)
        await cync_live.check_once()  # a new login: a new connection with it
        await asyncio.sleep(0.05)
        assert list(cync_live._listeners) == [HOME]
        assert cync_live._tokens[HOME] == {"access_token": "new"}
        for task in cync_live._listeners.values():
            task.cancel()

    run(go())
    assert started == ["old", "new"]
