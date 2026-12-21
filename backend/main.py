"""Smart home backend: FastAPI application."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app import (
    alerts,
    automation,
    backup,
    cync_live,
    federation_site,
    hue_events,
    init_db,
    input_watch,
    log_redact,
    neighbors,
    presence_watch,
    refresh,
    weather_watch,
    zigbee2mqtt,
)
from app.body_limit import BodyLimitMiddleware
from app.db_config import settings
from app.headers import SecurityHeadersMiddleware
from app.routes import (
    account,
    admin,
    admin_sessions,
    ai_admin,
    ai_agent,
    audit_log,
    auth,
    background,
    cync,
    devices,
    email_admin,
    frigate,
    groups,
    guest,
    home_security,
    homes,
    https_admin,
    hue,
    inputs,
    integrations,
    kasa,
    lan_lights,
    layout,
    lg,
    login_failures,
    login_times,
    member_access,
    member_codes,
    members,
    motd,
    nest,
    presence,
    ratgdo,
    rheem,
    roku,
    safety_limits,
    samsung,
    setup_steps,
    shelly,
    sonos,
    thermostat,
    thermostat_access,
    tv_scan,
    tv_sources,
    ups,
    user_info,
    verbose,
    weather,
    zigbee,
)
from app.routes import alerts as alerts_routes
from app.routes import automation as automation_routes
from app.routes import federation as federation_routes
from app.verbose import VerboseRequestMiddleware

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
# Only files that exist in web/js, web/css and web/icons when the app starts
# are served, looked up by name: the request never becomes part of a path.
WEB_SCRIPTS = {p.name: p for p in (WEB_DIR / "js").glob("*.js")}
WEB_STYLES = {p.name: p for p in (WEB_DIR / "css").glob("*.css")}
WEB_ICONS = {p.name: p for p in (WEB_DIR / "icons").glob("*.png")}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_db()
    if settings.REFRESH_SECONDS > 0:
        neighbors.enable()  # Cync IP addresses from their MAC (neighbors.py)
    task = (
        asyncio.create_task(refresh.run_forever(settings.REFRESH_SECONDS))
        if settings.REFRESH_SECONDS > 0
        else None
    )
    live = (
        asyncio.create_task(cync_live.run_forever())
        if settings.REFRESH_SECONDS > 0
        else None
    )
    # Homes linked to a main server keep a connection to it (federation_site).
    sites = (
        asyncio.create_task(federation_site.run_forever(app))
        if settings.REFRESH_SECONDS > 0
        else None
    )
    # Alerts: garage left open, devices offline, cameras... (app/alerts.py).
    watching = (
        asyncio.create_task(alerts.run_forever())
        if settings.REFRESH_SECONDS > 0
        else None
    )
    # Hue lights change here at once (the bridge's event stream).
    hue_stream = (
        asyncio.create_task(hue_events.run_forever())
        if settings.REFRESH_SECONDS > 0
        else None
    )
    # Inputs over MQTT and wired to the server (app/input_watch.py).
    watching_inputs = (
        asyncio.create_task(input_watch.run_forever())
        if settings.REFRESH_SECONDS > 0
        else None
    )
    # Presence: phones on the home Wi-Fi (app/presence_watch.py).
    watching_phones = (
        asyncio.create_task(presence_watch.run_forever())
        if settings.REFRESH_SECONDS > 0
        else None
    )
    # Zigbee2MQTT: each home's broker connection (app/zigbee2mqtt.py).
    zigbee_bridges = (
        asyncio.create_task(zigbee2mqtt.run_forever())
        if settings.REFRESH_SECONDS > 0
        else None
    )
    # Weather stations: their uploads and broadcasts (app/weather_watch.py).
    weather_stations = (
        asyncio.create_task(weather_watch.run_forever())
        if settings.REFRESH_SECONDS > 0
        else None
    )
    # Schedules and Scenes: the server runs schedules when they are due.
    schedules = (
        asyncio.create_task(automation.run_forever())
        if settings.REFRESH_SECONDS > 0
        else None
    )
    backups = (
        asyncio.create_task(backup.run_forever(settings.BACKUP_HOURS))
        if settings.BACKUP_HOURS > 0 and settings.DATABASE_URL.startswith("sqlite")
        else None
    )
    yield
    for running in (
        task,
        live,
        sites,
        watching,
        hue_stream,
        watching_inputs,
        watching_phones,
        zigbee_bridges,
        weather_stations,
        schedules,
        backups,
    ):
        if running is not None:
            running.cancel()
    if weather_stations is not None:
        weather_watch.stop_all()


# API docs are off (M8): they would describe every route to anyone.
app = FastAPI(
    title="Smart Home Backend",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

# A home whose devices are at another site: its per-home requests go there.
app.add_middleware(federation_routes.SiteForwarding)

# No origins are allowed unless CORS_ORIGINS lists them (SEC-14).
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(VerboseRequestMiddleware)
# The server's request log hides secrets in addresses (SEC-100).
log_redact.install()

# Outermost: no request larger than the limit is read (SEC-99).
app.add_middleware(BodyLimitMiddleware)

app.include_router(auth.router)
app.include_router(homes.router)
app.include_router(federation_routes.router)
app.include_router(devices.router)
app.include_router(groups.router)
app.include_router(groups.home_router)
app.include_router(safety_limits.router)
app.include_router(account.router)
app.include_router(admin.public_router)
app.include_router(admin.router)
app.include_router(https_admin.router)
app.include_router(email_admin.router)
app.include_router(email_admin.public_router)
app.include_router(member_codes.router)
app.include_router(automation_routes.router)
app.include_router(alerts_routes.router)
app.include_router(alerts_routes.push_router)
app.include_router(automation_routes.guest_router)
app.include_router(members.router)
app.include_router(members.enroll_router)
app.include_router(member_access.router)
app.include_router(audit_log.router)
app.include_router(integrations.router)
app.include_router(rheem.router)
app.include_router(nest.router)
app.include_router(inputs.router)
app.include_router(inputs.hooks)
app.include_router(presence.router)
app.include_router(zigbee.router)
for lan_router in lan_lights.routers:
    app.include_router(lan_router)
app.include_router(sonos.router)
app.include_router(shelly.router)
app.include_router(ups.router)
app.include_router(weather.router)
app.include_router(ai_agent.router)
app.include_router(ai_admin.router)
app.include_router(rheem.usage_router)
app.include_router(thermostat.router)
app.include_router(login_times.router)
app.include_router(admin_sessions.router)
app.include_router(login_failures.router)
app.include_router(verbose.router)
app.include_router(layout.router)
app.include_router(layout.pages_router)
app.include_router(guest.router)
app.include_router(cync.router)
app.include_router(home_security.router)
app.include_router(samsung.router)
app.include_router(roku.router)
app.include_router(hue.router)
app.include_router(kasa.router)
app.include_router(lg.router)
app.include_router(ratgdo.router)
app.include_router(tv_sources.router)
app.include_router(tv_sources.callback_router)
app.include_router(background.router)
app.include_router(motd.router)
app.include_router(user_info.router)
app.include_router(setup_steps.router)
app.include_router(tv_scan.router)
app.include_router(thermostat_access.router)
app.include_router(frigate.settings_router)
app.include_router(frigate.router)


@app.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/v1/health", tags=["health"])
def api_health() -> dict[str, str]:
    return {"status": "ok", "service": "smart-home-backend"}


# Web app (PWA). Served without a session so the login page can load.
# "no-cache": the browser asks each time whether its copy is current (a quick
# 304 when it is), so an update takes effect on the next reload instead of
# the browser running its old copy of a script for hours.
REVALIDATE = {"Cache-Control": "no-cache"}


@app.get("/", include_in_schema=False)
def web_index() -> FileResponse:
    return FileResponse(
        WEB_DIR / "public" / "index.html", media_type="text/html", headers=REVALIDATE
    )


@app.get("/js/{name}", include_in_schema=False)
def web_script(name: str) -> FileResponse:
    path = WEB_SCRIPTS.get(name)
    if path is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path, media_type="text/javascript", headers=REVALIDATE)


@app.get("/css/{name}", include_in_schema=False)
def web_style(name: str) -> FileResponse:
    path = WEB_STYLES.get(name)
    if path is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path, media_type="text/css", headers=REVALIDATE)


@app.get("/icons/{name}", include_in_schema=False)
def web_icon(name: str) -> FileResponse:
    path = WEB_ICONS.get(name)
    if path is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(path, media_type="image/png")


@app.get("/sw.js", include_in_schema=False)
def web_service_worker() -> FileResponse:
    """At the site root, so it covers the whole app (installing on phones)."""
    return FileResponse(
        WEB_DIR / "sw.js", media_type="text/javascript", headers=REVALIDATE
    )


@app.get("/manifest.json", include_in_schema=False)
def web_manifest() -> FileResponse:
    return FileResponse(
        WEB_DIR / "manifest.json", media_type="application/manifest+json"
    )
