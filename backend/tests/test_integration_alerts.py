# ruff: noqa: F811 (fixtures from test_alerts and test_package1 are arguments here)
"""An integration that stops connecting (the "Connection problem" in
Settings > Integrations: Cync refused the login, say) is in the activity
log at once, alerts (kind integration) once it has lasted a couple of
minutes, and its recovery is in the activity log too."""

import json

import pytest
from sqlalchemy import select

from app import alerts, features, integration_status
from app.models import AuditEvent
from tests.test_alerts import pushed, ready  # noqa: F401
from tests.test_package1 import outbox, secrets_key  # noqa: F401

REFUSED = "Cync refused the login: log in again"


@pytest.fixture(autouse=True)
def _clean():
    integration_status.clear()
    yield
    integration_status.clear()


def events(db, home_id, kind):
    db.expire_all()
    rows = db.scalars(
        select(AuditEvent)
        .where(AuditEvent.home_id == home_id, AuditEvent.event_type == kind)
        .order_by(AuditEvent.created_at)
    ).all()
    return [json.loads(r.details) for r in rows]


def test_a_refused_login_is_logged_alerted_and_its_recovery_logged(
    client, db, owner, login, csrf, secrets_key, outbox, pushed
):
    h = owner.home_id
    features.set_integration(db, h, "cync", True, None, None)
    ready(client, db, owner, login, csrf, ["integration"], push=False)
    watch = alerts.Watch()
    integration_status.failed(h, "cync", REFUSED)
    # In the activity log at once; no alert yet (it may work next time).
    assert alerts.check_home(db, h, now=0, watch=watch) == 0
    assert events(db, h, "integration_problem") == [
        {"integration": "GE Cync", "reason": REFUSED}
    ]
    assert alerts.check_home(db, h, now=60, watch=watch) == 0
    # Two minutes on: the alert, once.
    assert alerts.check_home(db, h, now=120, watch=watch) == 1
    to, subject, text = outbox[-1]
    assert to == owner.email and subject.endswith("GE Cync stopped connecting")
    assert REFUSED in text and "Settings > Integrations" in text
    assert alerts.check_home(db, h, now=180, watch=watch) == 0
    assert len(events(db, h, "integration_problem")) == 1  # not every pass
    # In the bell too.
    feed = client.get(f"/api/v1/homes/{h}/alerts/feed").json()
    assert any(i["kind"] == "integration" for i in feed["items"])
    # It works again: logged, with how long it lasted.
    integration_status.worked(h, "cync")
    assert alerts.check_home(db, h, now=300, watch=watch) == 0
    assert events(db, h, "integration_recovered") == [
        {"integration": "GE Cync", "minutes": 5}
    ]
    # The next time it stops, it alerts again.
    integration_status.failed(h, "cync", REFUSED)
    alerts.check_home(db, h, now=400, watch=watch)
    assert alerts.check_home(db, h, now=520, watch=watch) == 1
    assert len(events(db, h, "integration_problem")) == 2


def test_a_problem_that_clears_quickly_does_not_alert(
    client, db, owner, login, csrf, secrets_key, outbox, pushed
):
    h = owner.home_id
    features.set_integration(db, h, "cync", True, None, None)
    ready(client, db, owner, login, csrf, ["integration"], push=False)
    watch = alerts.Watch()
    integration_status.failed(h, "cync", "Cync did not answer in time")
    alerts.check_home(db, h, now=0, watch=watch)
    integration_status.worked(h, "cync")
    assert alerts.check_home(db, h, now=60, watch=watch) == 0
    assert alerts.check_home(db, h, now=600, watch=watch) == 0
    assert outbox == []
    assert len(events(db, h, "integration_problem")) == 1
    assert len(events(db, h, "integration_recovered")) == 1


def test_a_new_reason_is_logged_but_alerts_once(
    client, db, owner, login, csrf, secrets_key, outbox, pushed
):
    h = owner.home_id
    features.set_integration(db, h, "cync", True, None, None)
    ready(client, db, owner, login, csrf, ["integration"], push=False)
    watch = alerts.Watch()
    integration_status.failed(h, "cync", "Cync did not answer in time")
    alerts.check_home(db, h, now=0, watch=watch)
    assert alerts.check_home(db, h, now=120, watch=watch) == 1
    integration_status.failed(h, "cync", REFUSED)
    assert alerts.check_home(db, h, now=180, watch=watch) == 0
    assert [e["reason"] for e in events(db, h, "integration_problem")] == [
        "Cync did not answer in time",
        REFUSED,
    ]


def test_nest_and_smartthings_have_their_own_kinds_and_off_is_off(
    client, db, owner, login, csrf, secrets_key, outbox, pushed
):
    h = owner.home_id
    features.set_integration(db, h, "samsung_tv", True, None, None)
    ready(client, db, owner, login, csrf, ["integration"], push=False)
    watch = alerts.Watch()
    integration_status.failed(h, "samsung_tv", "SmartThings needs connecting again")
    integration_status.failed(h, "hue", "the bridge did not answer")  # turned off
    alerts.check_home(db, h, now=0, watch=watch)
    assert alerts.check_home(db, h, now=600, watch=watch) == 0  # its own kind
    assert [e["integration"] for e in events(db, h, "integration_problem")] == [
        "Samsung TV"
    ]
    # Turned off while it had a problem: not called working again.
    features.set_integration(db, h, "samsung_tv", False, None, None)
    alerts.check_home(db, h, now=700, watch=watch)
    assert events(db, h, "integration_recovered") == []


def test_people_can_choose_it():
    assert "integration" in alerts.KINDS
