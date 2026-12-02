"""Phones on the home Wi-Fi (app/presence.py), looked for every PASS_SECONDS.

For each phone: an empty UDP packet to its IP (from its MAC through the
neighbour table when only the MAC is given: app/neighbors.py), which makes
the server look it up on the network; SETTLE_SECONDS later the neighbour
table holds a complete entry (with that MAC, when given) only if the phone
answered. A phone that does not, gets one TCP connection attempt (port
62078, which iPhones answer); any answer counts. Phones asleep may miss a
pass or two: they count as gone only after the home's "away after"
minutes. Like app/neighbors.py this needs the server on the home network
(installed directly, or Docker with network_mode: host).

Then every home with people is worked out again (presence.update), which
also counts people as gone once their time is up.
"""

import asyncio
import logging
import socket
import time

from sqlalchemy import select

from app import neighbors, presence
from app.db_config import SessionLocal
from app.models import Person, utcnow

log = logging.getLogger(__name__)
PASS_SECONDS = 60
SETTLE_SECONDS = 9
TCP_PORT = 62078
TCP_SECONDS = 1.5
PING_PORT = 9  # discard


def _tcp_answers(ip: str) -> bool:
    try:
        socket.create_connection((ip, TCP_PORT), timeout=TCP_SECONDS).close()
        return True
    except ConnectionRefusedError:
        return True  # refused: something is there
    except OSError:
        return False


def _table() -> dict[str, str]:
    """IP -> MAC (complete entries)."""
    try:
        text = neighbors.ARP.read_text()
    except OSError:
        return {}
    return {ip: mac for mac, ip in neighbors.read_table(text).items()}


def seen(phones: list[tuple[str | None, str | None]]) -> list[bool]:
    """For each (ip, mac): whether it is on the network now."""
    ips = [ip or neighbors.ip_for(mac) for ip, mac in phones]
    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for ip in ips:
            if ip and ":" not in ip:
                try:
                    sender.sendto(b"", (ip, PING_PORT))
                except OSError:
                    continue
    finally:
        sender.close()
    time.sleep(SETTLE_SECONDS)
    table = _table()
    found = []
    for ip, (_, mac) in zip(ips, phones, strict=True):
        if ip is None:
            found.append(False)
            continue
        there = ip in table and (mac is None or neighbors.normalize(mac) == table[ip])
        found.append(there or _tcp_answers(ip))
    return found


def one_pass() -> None:
    with SessionLocal() as db:
        phones = [
            (p.id, p.phone_ip, p.phone_mac)
            for p in db.scalars(
                select(Person).where(
                    (Person.phone_ip.is_not(None)) | (Person.phone_mac.is_not(None))
                )
            )
        ]
    found = seen([(ip, mac) for _, ip, mac in phones]) if phones else []
    with SessionLocal() as db:
        now = utcnow()
        for (person_id, _, _), there in zip(phones, found, strict=True):
            person = db.get(Person, person_id)
            if there and person is not None:
                person.wifi_seen_at = now
        db.commit()
        for home_id in presence.homes_with_people(db):
            try:
                presence.update(db, home_id, now)
            except Exception:  # one home must not stop the others
                db.rollback()
                log.exception("presence: working out home %s failed", home_id)


async def run_forever() -> None:
    """Started with the app (main.py)."""
    presence.watching_since = utcnow()
    while True:
        try:
            await asyncio.to_thread(one_pass)
        except Exception:  # never stop watching over one bad pass
            log.exception("presence: a pass failed")
        await asyncio.sleep(PASS_SECONDS)
