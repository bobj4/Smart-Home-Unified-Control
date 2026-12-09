"""Each person's bell shows the kinds they chose in My Account > Alerts
(everything until they have chosen)."""

from app import alerts
from app.models import HomeMembership


def test_the_bell_shows_my_kinds(client, new_client, db, owner, make_user, login, csrf):
    member = make_user(owner.home_id, role="member")
    h = owner.home_id
    alerts.remember(db, h, "doorbell", "Front door", "Someone rang")
    alerts.remember(db, h, "garage_open", "Garage", "Left open")
    assert login(client, owner).status_code == 200
    other = new_client()
    assert login(other, member).status_code == 200
    bell = f"/api/v1/homes/{h}/alerts/feed"

    def titles(c):
        return [i["title"] for i in c.get(bell).json()["items"]]

    assert titles(client) == ["Garage", "Front door"]  # not chosen yet: all
    r = client.put(
        f"/api/v1/homes/{h}/alerts/mine",
        json={"kinds": ["doorbell"]},
        headers=csrf(client),
    )
    assert r.status_code == 200
    assert titles(client) == ["Front door"]
    assert client.get(bell).json()["unseen"] == 1
    assert titles(other) == ["Garage", "Front door"]  # someone else's choice
    other.put(f"/api/v1/homes/{h}/alerts/mine", json={"kinds": []}, headers=csrf(other))
    assert titles(other) == []
    # Clearing my bell leaves alerts I do not see for when I choose them.
    client.delete(f"/api/v1/homes/{h}/alerts/feed", headers=csrf(client))
    client.put(
        f"/api/v1/homes/{h}/alerts/mine",
        json={"kinds": ["doorbell", "garage_open"]},
        headers=csrf(client),
    )
    assert titles(client) == ["Garage"]
    assert db.query(HomeMembership).count() == 2
