"""Code review 2026-12-20: request size (SEC-99), secrets kept out of logs
(SEC-100), forwarded requests checked like others and pairing codes limited
(SEC-101), the weather receiver letting go of a silent connection."""

import asyncio
import json
import logging
import socket
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from app import weather_watch
from app.body_limit import MAX_REQUEST_BYTES, BodyLimitMiddleware
from app.log_redact import AccessLogRedaction, safe_path
from app.models import AuditEvent, SystemSettings, User
from app.rate_limiter import reset_rate_limits
from tests.test_home_sites import PAIR, echo_site, fresh, linked, site_loop  # noqa: F401
from tests.test_weather import listening  # noqa: F401 (a shared fixture)

# ------------------------------------------------------------ SEC-99


def test_a_request_said_to_be_too_large_is_not_read(client):
    r = client.post(
        "/api/v1/auth/login",
        content=b" " * (MAX_REQUEST_BYTES + 1),
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413
    assert r.json() == {"detail": "Request too large"}


def test_a_request_under_the_limit_goes_on(client):
    r = client.post(
        "/api/v1/auth/login",
        content=b" " * 1024 + b'{"login": "nobody", "password": "x"}',
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 422  # read, and answered by the login itself


def run_app(middleware, chunks, headers=()):
    """Run the middleware with a request sent in chunks; what came back."""
    sent = []
    parts = [
        {"type": "http.request", "body": c, "more_body": i < len(chunks) - 1}
        for i, c in enumerate(chunks)
    ]

    async def receive():
        return parts.pop(0)

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/", "headers": list(headers)}
    # A thread of its own: the browser tests keep an event loop running in
    # this one.
    with ThreadPoolExecutor(1) as pool:
        pool.submit(asyncio.run, middleware(scope, receive, send)).result()
    return sent


def reading_app(read):
    async def app(scope, receive, send):
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        read.append(body)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    return app


def test_a_request_that_keeps_sending_is_cut_off():
    """No Content-Length (chunked): counted as it comes."""
    read = []
    sent = run_app(
        BodyLimitMiddleware(reading_app(read), limit=10), [b"123456", b"7890X"]
    )
    assert read == []  # the app never got the whole body
    assert sent[0]["status"] == 413
    read = []
    sent = run_app(
        BodyLimitMiddleware(reading_app(read), limit=10), [b"12345", b"67890"]
    )
    assert read == [b"1234567890"] and sent[0]["status"] == 200


def test_a_wrong_length_is_refused():
    read = []
    sent = run_app(
        BodyLimitMiddleware(reading_app(read), limit=10),
        [b"1"],
        headers=[(b"content-length", b"-5")],
    )
    assert read == [] and sent[0]["status"] == 413


# ------------------------------------------------------------ SEC-100


def test_secrets_in_addresses():
    assert (
        safe_path("/api/v1/hooks/input/s3cr3t-T0ken/on") == "/api/v1/hooks/input/…/on"
    )
    assert (
        safe_path("/api/v1/smartthings/callback?code=abc&state=x")
        == "/api/v1/smartthings/callback"
    )
    assert safe_path("/api/v1/homes/1/devices") == "/api/v1/homes/1/devices"


def test_the_servers_request_log_hides_them():
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("10.0.0.5:1234", "GET", "/api/v1/hooks/input/s3cr3t/on?x=1", "1.1", 200),
        None,
    )
    assert AccessLogRedaction().filter(record)
    assert "s3cr3t" not in record.getMessage()
    assert (
        record.getMessage()
        == '10.0.0.5:1234 - "GET /api/v1/hooks/input/…/on HTTP/1.1" 200'
    )


def test_the_activity_log_hides_them(client, db):
    db.merge(SystemSettings(id=1, verbose_logging=True))
    db.commit()
    client.post("/api/v1/hooks/input/s3cr3t-T0ken/on")
    deadline = time.monotonic() + 5
    paths = []
    while time.monotonic() < deadline and not paths:
        db.expire_all()
        rows = db.scalars(
            select(AuditEvent).where(AuditEvent.event_type == "verbose_request")
        ).all()
        paths = [json.loads(r.details)["path"] for r in rows]
        time.sleep(0.05)
    assert paths and "s3cr3t" not in str(paths)
    assert paths == ["/api/v1/hooks/input/…/on"]


# ------------------------------------------------------------ SEC-101


def test_forwarded_requests_need_an_active_account(
    client,
    new_client,
    db,
    owner,
    make_user,
    login,
    csrf,
    site_loop,  # noqa: F811
):
    linked(client, new_client, csrf, owner, login)
    echo_site(owner.home_id, site_loop)
    base = f"/api/v1/homes/{owner.home_id}"
    member = make_user(owner.home_id, role="member")
    m = new_client()
    assert login(m, member).status_code == 200
    assert m.get(f"{base}/devices").status_code == 200
    db.get(User, member.id).is_active = False  # sessions left in place
    db.commit()
    assert m.get(f"{base}/devices").status_code == 401
    # The CSRF token is checked as everywhere else.
    bad = {"X-CSRF-Token": "not-the-token"}
    assert client.post(f"{base}/devices", json={}, headers=bad).status_code == 403
    assert (
        client.post(f"{base}/devices", json={}, headers=csrf(client)).status_code == 200
    )


def test_wrong_pairing_codes_are_limited(new_client):
    reset_rate_limits()
    c = new_client()
    wrong = {"code": "AAAA-BBBB-CCCC", "site_home_id": "x", "site_name": "Lake"}
    try:
        assert [c.post(PAIR, json=wrong).status_code for _ in range(5)] == [404] * 5
        assert c.post(PAIR, json=wrong).status_code == 429
    finally:
        reset_rate_limits()


# ------------------------------------------------------------ the weather receiver


def test_the_weather_receiver_lets_a_silent_sender_go(listening, monkeypatch):  # noqa: F811
    assert weather_watch._PushHandler.timeout == weather_watch.READ_SECONDS == 10
    monkeypatch.setattr(weather_watch._PushHandler, "timeout", 0.5)  # quicker here
    started = time.monotonic()
    with socket.create_connection(("127.0.0.1", weather_watch.push_port()), 5) as s:
        s.sendall(b"POST /data/report/ HTTP/1.1\r\nContent-Length: 100\r\n\r\nabc")
        s.settimeout(5)
        assert s.recv(100) == b""  # closed, without an answer
    assert time.monotonic() - started < 3


def test_the_weather_receiver_refuses_others_before_reading(listening, monkeypatch):  # noqa: F811
    monkeypatch.setattr(weather_watch, "at_home", lambda address: False)
    with socket.create_connection(("127.0.0.1", weather_watch.push_port()), 5) as s:
        s.sendall(b"POST /data/report/ HTTP/1.1\r\nContent-Length: 100\r\n\r\n")
        s.settimeout(5)
        assert s.recv(100).startswith(b"HTTP/1.0 403")  # without sending the body
