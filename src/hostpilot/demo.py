"""Made-up hosts, properties, bookings and messages. Nobody here is real."""

import sqlite3
from datetime import timedelta

from . import config

GUIDE = """Check-in is from 14:00 to 22:00. Check-out is by 10:00.
Free parking behind the building, one car.
The beach is 5 minutes on foot. The nearest supermarket is 200 metres to the left.
No smoking inside. Quiet hours are 23:00 to 07:00. Small pets are welcome.
Airport transfers are possible: the host confirms the price and the time."""


class NotEmptyError(RuntimeError):
    pass


def fill(db: sqlite3.Connection) -> None:
    if db.execute("SELECT 1 FROM hosts LIMIT 1").fetchone():
        raise NotEmptyError("The database already has data; the demo needs an empty one.")
    today = config.today()

    def day(offset: int) -> str:
        return (today + timedelta(days=offset)).isoformat()

    with db:
        db.executemany(
            "INSERT INTO hosts (id, name, tax_mode, nipt, vat_registered) VALUES (?, ?, ?, ?, ?)",
            [
                (1, "Demo Mira (individual)", "individual", None, 0),
                (2, "Demo Guesthouse shpk", "business", "L00000000X", 1),
            ],
        )
        db.executemany(
            """INSERT INTO properties (id, host_id, name, certification, guide, private_info)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [
                (
                    1,
                    1,
                    "Apartment Lungomare, Vlorë",
                    "none",
                    GUIDE,
                    "Door code 0000#. Wifi demo-guest, password not-a-real-password.",
                ),
                (
                    2,
                    2,
                    "Guesthouse room 1, Himarë",
                    "accommodation",
                    GUIDE,
                    "Door code 1111#. Wifi demo-himara, password also-not-real.",
                ),
                (3, 2, "Farm stay, Dukat", "agritourism", GUIDE, "The key is with the host."),
            ],
        )
        # id, property, source, uid, in, out, kind, guest, last4, currency, room, commission,
        # rate, paid_on
        bookings = [
            (
                1,
                1,
                "airbnb",
                "demo-a1@example.test",
                day(-40),
                day(-36),
                "stay",
                "Demo Anna",
                "0101",
                "EUR",
                22000,
                3300,
                "96.5",
                day(-39),
            ),
            (
                2,
                1,
                "airbnb",
                "demo-a2@example.test",
                day(-1),
                day(3),
                "stay",
                "Demo Luca",
                "0102",
                "EUR",
                18000,
                2700,
                None,
                None,
            ),
            (
                3,
                1,
                "booking",
                "demo-b1@example.test",
                day(10),
                day(12),
                "unconfirmed",
                None,
                None,
                "EUR",
                None,
                0,
                None,
                None,
            ),
            (
                4,
                2,
                "booking",
                "demo-b2@example.test",
                day(-20),
                day(-17),
                "stay",
                "Demo Marco",
                None,
                "EUR",
                15000,
                2250,
                "96.8",
                day(-17),
            ),
            (
                5,
                2,
                "booking",
                "demo-b3@example.test",
                "2026-12-30",
                "2027-01-03",
                "stay",
                "Demo Elira",
                None,
                "ALL",
                2000000,
                300000,
                None,
                "2027-01-03",
            ),
            (
                6,
                3,
                "manual",
                "demo-m1",
                day(-10),
                day(-8),
                "stay",
                "Demo Sofia",
                None,
                "ALL",
                900000,
                0,
                None,
                day(-8),
            ),
            (
                7,
                2,
                "booking",
                "demo-b4@example.test",
                day(20),
                day(25),
                "stay",
                None,
                None,
                "EUR",
                None,
                0,
                None,
                None,
            ),
        ]
        db.executemany(
            """INSERT INTO bookings (id, property_id, source, uid, check_in, check_out, kind,
               guest_name, phone_last4, currency, room_total_cents, commission_cents, rate_to_all,
               paid_on) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            bookings,
        )
        db.executemany(
            """INSERT INTO extras (booking_id, kind, description, quantity, unit_price_cents,
               service_date) VALUES (?, ?, ?, ?, ?, ?)""",
            [
                (4, "sunbed", "Sunbed and umbrella", 2, 1000, day(-19)),
                (5, "minibar", "Minibar", 1, 120000, "2026-12-31"),
                (5, "transfer", "Airport transfer", 1, 600000, "2027-01-02"),
                (6, "restaurant", "Dinner", 2, 150000, day(-9)),
                (6, "drinks", "Wine", 1, 80000, day(-9)),
            ],
        )
        db.executemany(
            """INSERT INTO conversations (id, property_id, guest_phone, booking_id)
               VALUES (?, ?, ?, ?)""",
            [(1, 1, "390000000102", 2), (2, 2, "355000000000", None)],
        )
        db.executemany(
            """INSERT INTO messages (conversation_id, direction, text, status, author, created_at)
               VALUES (?, 'in', ?, 'received', 'guest', ?)""",
            [
                (1, "Buongiorno, a che ora è il check-out?", f"{day(0)}T09:00:00"),
                (2, "Përshëndetje, a ka parkim afër?", f"{day(0)}T09:05:00"),
            ],
        )
