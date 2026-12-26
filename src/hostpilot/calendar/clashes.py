"""Double bookings.

Two bookings of one property clash when both are active, both are a stay or unconfirmed, and they
share a night. A booking that ends the day another begins shares no night.

A block never clashes with anything. Airbnb and Booking calendars are often synced into each
other, so one real stay shows up as a block in the other calendar; that is not a double booking.
An unconfirmed booking can be such a copy too, so a clash with one is shown with the advice to
mark the copy as a block, which clears it."""

import sqlite3

SQL = """
SELECT a.id AS first_id, b.id AS second_id
FROM bookings a JOIN bookings b
  ON a.property_id = b.property_id AND a.id < b.id
 AND a.check_in < b.check_out AND b.check_in < a.check_out
WHERE a.status = 'active' AND b.status = 'active'
  AND a.kind IN ('stay', 'unconfirmed') AND b.kind IN ('stay', 'unconfirmed')
"""


def find_clashes(db: sqlite3.Connection, property_id: int | None = None) -> dict[int, set[int]]:
    """Booking id -> the ids it clashes with. Only bookings in a clash appear."""
    sql = SQL + (" AND a.property_id = ?" if property_id is not None else "")
    args = (property_id,) if property_id is not None else ()
    clashes: dict[int, set[int]] = {}
    for row in db.execute(sql, args):
        clashes.setdefault(row["first_id"], set()).add(row["second_id"])
        clashes.setdefault(row["second_id"], set()).add(row["first_id"])
    return clashes
