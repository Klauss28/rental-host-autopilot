"""Small helpers to put made-up hosts, properties and bookings into the test database.

A test module that lists `pytestmark = pytest.mark.usefixtures("seeded_file")` starts every test
from a copy of a database file whose schema was made once, which is much faster than making it
again each time.
"""

import os
import shutil
from pathlib import Path

import pytest

from hostpilot.db import connect

_template: list[Path] = []


@pytest.fixture
def seeded_file(tmp_path_factory):
    if not _template:
        path = tmp_path_factory.mktemp("template") / "template.db"
        connect(path).close()
        _template.append(path)
    shutil.copyfile(_template[0], Path(os.environ["HOSTPILOT_DB"]))


def add_host(db, name="Test Host shpk", tax_mode="business", nipt="K00000000A", vat=1):
    with db:
        cursor = db.execute(
            "INSERT INTO hosts (name, tax_mode, nipt, vat_registered) VALUES (?, ?, ?, ?)",
            (name, tax_mode, nipt, vat),
        )
    return cursor.lastrowid


def add_property(db, host_id, certification="accommodation", name="Test unit"):
    with db:
        cursor = db.execute(
            "INSERT INTO properties (host_id, name, certification) VALUES (?, ?, ?)",
            (host_id, name, certification),
        )
    return cursor.lastrowid


_uid = iter(range(1, 10_000))


def add_booking(
    db,
    property_id,
    check_in,
    check_out,
    *,
    kind="stay",
    status="active",
    currency="ALL",
    room=100000,
    commission=0,
    rate=None,
    paid_on=None,
    guest="Test Guest",
):
    with db:
        cursor = db.execute(
            """INSERT INTO bookings (property_id, source, uid, check_in, check_out, kind, status,
               guest_name, currency, room_total_cents, commission_cents, rate_to_all, paid_on)
               VALUES (?, 'manual', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                property_id,
                f"t{next(_uid)}",
                check_in,
                check_out,
                kind,
                status,
                guest,
                currency,
                room,
                commission,
                rate,
                paid_on,
            ),
        )
    return cursor.lastrowid


def add_extra(db, booking_id, kind, description, quantity, unit_cents, service_date):
    with db:
        db.execute(
            """INSERT INTO extras (booking_id, kind, description, quantity, unit_price_cents,
               service_date) VALUES (?, ?, ?, ?, ?, ?)""",
            (booking_id, kind, description, quantity, unit_cents, service_date),
        )


def line_tuples(lines):
    """(description, quantity, vat %, gross, net, vat) of each line, for readable comparisons."""
    return [
        (
            line.description,
            line.quantity,
            line.vat_percent,
            line.gross_cents,
            line.net_cents,
            line.vat_cents,
        )
        for line in lines
    ]
