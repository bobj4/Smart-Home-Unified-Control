"""Live state: the server re-reads real devices in the background.

Samsung TVs are probed every pass (a quick local request). Rheem EcoNet is
read at most every RHEEM_SECONDS per home, because EcoNet refuses accounts
that log in too often. Frigate is read by the browser when the Cameras page
is open, so it is not polled here. Google Nest: its events each pass, its
devices now and then (app/nest_home.refresh).

Refresh on the Devices page runs one home's pass now (refresh_home with
forced): Cync is read even if it was read in the last CYNC_SECONDS (but not
twice in FORCED_SECONDS); Rheem keeps its limit (EcoNet locks accounts).
"""

import asyncio
import json
import logging
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import (
    cync_home,
    hue_home,
    integration_status,
    kasa_home,
    lan_lights,
    lg_home,
    nest_home,
    ratgdo_home,
    rheem_home,
    roku_home,
    samsung_home,
    shelly_home,
    smartthings_oauth,
    sonos_home,
    tv_pending,
    tv_power,
    tv_sources,
    ups_home,
    verbose,
    weather_home,
)
from app.db_config import SessionLocal
from app.features import integration_enabled
from app.integrations import samsung
from app.models import Device, Home, utcnow

RHEEM_SECONDS = 300
CYNC_SECONDS = 300  # each read opens a connection to Cync's server
FORCED_SECONDS = 20  # Refresh on the Devices page: at most this often
log = logging.getLogger(__name__)
_rheem_read_at: dict[str, float] = {}
_cync_read_at: dict[str, float] = {}


def refresh_tvs(db: Session, home_id: str) -> int:
    """Update the on/off state of the home's paired TVs, and whether they
    answer; returns how many changed."""
    if not integration_enabled(db, home_id, samsung_home.INTEGRATION):
        return 0
    changed = 0
    for tv in samsung_home.list_tvs(db, home_id):
        settings = samsung_home.config(tv)
        if not settings["paired"]:
            continue
        host, protocol = str(tv.external_id), settings["protocol"]
        on = samsung.is_on(host, protocol)
        if tv_pending.learned(tv, on):
            changed += 1
            continue
        said = None
        if tv_power.unreported(tv):
            # Says "on" even when off (tv_power): as the app's power button
            # left it, while it answers; "standby" after all means it
            # reports off again.
            said = tv_power.power_state(host, protocol)
            if said == "standby":
                tv_power.note_unreported(tv, False)
            elif on:
                on = tv_power.shown_on(tv)
        # Off but answering (2018+ network standby), or not answering but
        # still online in SmartThings (it can turn it on): only a TV neither
        # way is greyed out. It stays "online", as one that can be woken
        # (Wake-on-LAN) still takes the power button.
        reachable = (
            on
            or said == "on"  # one that says "on" even when off: it answers
            or (said or tv_power.power_state(host, protocol)) == "standby"
            or tv_sources.cloud_online(db, tv)
        )
        tv_pending.seen(tv.id, on)
        state = json.loads(tv.state or "{}")
        if state.get("on") != on or state.get("reachable") != reachable:
            tv.state = json.dumps({**state, "on": on, "reachable": reachable})
            tv.last_updated = utcnow()
            changed += 1
    db.commit()
    return changed


def refresh_rheem(db: Session, home_id: str, now: float | None = None) -> bool:
    """Re-read the home's water heaters if the last read is old enough.
    Returns whether EcoNet was read."""
    now = time.monotonic() if now is None else now
    last = _rheem_read_at.get(home_id)
    if last is not None and now - last < RHEEM_SECONDS:
        return False
    has_heaters = db.scalars(
        select(Device.id).where(
            Device.home_id == home_id, Device.integration == rheem_home.INTEGRATION
        )
    ).first()
    if has_heaters is None:
        return False
    _rheem_read_at[home_id] = now
    try:
        rheem_home.sync(db, home_id)  # keeps heaters through an empty answer
    except rheem_home.RheemUnavailable as error:
        db.rollback()
        integration_status.failed(home_id, rheem_home.INTEGRATION, error.reason)
        log.info("Rheem refresh skipped for a home: %s", error.reason)
        verbose.note(
            db,
            "refresh",
            home_id=home_id,
            details={
                "integration": "rheem_econet",
                "result": "failed",
                "reason": error.reason,
            },
        )
        return False
    integration_status.worked(home_id, rheem_home.INTEGRATION)
    return True


def refresh_cync(
    db: Session, home_id: str, now: float | None = None, forced: bool = False
) -> bool:
    """Re-sync the home's Cync account (devices and their state) at most
    every CYNC_SECONDS (FORCED_SECONDS when asked for: Refresh). Returns
    whether Cync was read."""
    now = time.monotonic() if now is None else now
    last = _cync_read_at.get(home_id)
    wait = FORCED_SECONDS if forced else CYNC_SECONDS
    if last is not None and now - last < wait:
        return False
    if not integration_enabled(db, home_id, cync_home.INTEGRATION):
        return False
    _cync_read_at[home_id] = now
    try:
        cync_home.sync(db, home_id)
    except cync_home.CyncUnavailable as error:
        db.rollback()
        integration_status.failed(home_id, cync_home.INTEGRATION, error.reason)
        log.info("Cync refresh skipped for a home: %s", error.reason)
        verbose.note(
            db,
            "refresh",
            home_id=home_id,
            details={"integration": "cync", "result": "failed", "reason": error.reason},
        )
        return False
    integration_status.worked(home_id, cync_home.INTEGRATION)
    return True


def refresh_all(db: Session) -> None:
    for home_id in db.scalars(select(Home.id)).all():
        refresh_home(db, home_id)


def refresh_home(db: Session, home_id: str, forced: bool = False) -> None:
    """One home's pass; one integration failing does not stop the others."""

    def cync(db_: Session, home: str) -> bool:
        return refresh_cync(db_, home, forced=forced)

    steps = (
        (refresh_tvs, "samsung_tv"),
        (roku_home.refresh, "roku_tv"),
        (hue_home.refresh, "hue"),
        (kasa_home.refresh, "kasa"),
        (lg_home.refresh, "lg_tv"),
        (ratgdo_home.refresh, "ratgdo"),
        (refresh_rheem, "rheem_econet"),
        (cync, "cync"),
        (smartthings_oauth.keep_fresh, "smartthings"),
        (nest_home.refresh, "google_nest"),
        (lan_lights.refresh, "wiz and govee"),
        (sonos_home.refresh, "sonos"),
        (shelly_home.refresh, "shelly"),
        (ups_home.refresh, "ups"),
        (weather_home.refresh, "weather stations"),
    )
    for step, integration in steps:
        start = time.monotonic()
        try:
            result = step(db, home_id)
        except Exception as error:  # one broken home must not stop the others
            db.rollback()
            log.exception("live refresh failed (%s)", step.__name__)
            verbose.note(
                db,
                "refresh",
                home_id=home_id,
                details={
                    "integration": integration,
                    "result": "error",
                    "reason": type(error).__name__,
                    "ms": verbose.ms_since(start),
                },
            )
            continue
        if result:  # it really read the integration (not skipped as recent)
            verbose.note(
                db,
                "refresh",
                home_id=home_id,
                details={
                    "integration": integration,
                    "result": "ok",
                    "changed": result if result is not True else None,
                    "ms": verbose.ms_since(start),
                },
            )


def _pass() -> None:
    with SessionLocal() as db:
        refresh_all(db)


async def run_forever(every_seconds: int) -> None:
    """The background task started with the app (REFRESH_SECONDS)."""
    while True:
        await asyncio.sleep(every_seconds)
        await asyncio.to_thread(_pass)
