import httpx
import pytest

from hostpilot.calendar import fetch, sync
from hostpilot.calendar.sync import import_calendar
from test_calendar_helpers import FIXTURES, event, ics, make_property

# Today in the tests is 2026-12-26.


@pytest.fixture
def prop(db):
    return make_property(db)


def bookings(db, **where):
    sql = "SELECT * FROM bookings"
    if where:
        sql += " WHERE " + " AND ".join(f"{k} = ?" for k in where)
    return db.execute(sql + " ORDER BY id", tuple(where.values())).fetchall()


def by_uid(db, uid):
    return db.execute("SELECT * FROM bookings WHERE uid = ?", (uid,)).fetchone()


def add_feed(db, prop, source="airbnb", url="https://www.airbnb.com/calendar/ical/1.ics?s=secret"):
    with db:
        db.execute(
            "INSERT INTO feeds (property_id, source, url) VALUES (?, ?, ?)", (prop, source, url)
        )


def test_first_import_creates_bookings(db, prop):
    data = (FIXTURES / "airbnb.ics").read_bytes()
    result = import_calendar(db, prop, "airbnb", data)
    assert result.ok and result.created == 4
    rows = {r["uid"]: r for r in bookings(db)}
    assert rows["demo-airbnb-1@example.test"]["kind"] == "stay"
    assert rows["demo-airbnb-1@example.test"]["phone_last4"] == "0001"
    assert rows["demo-airbnb-2@example.test"]["kind"] == "block"
    assert rows["demo-airbnb-3@example.test"]["check_in"] == "2027-03-01"
    assert all(r["status"] == "active" and r["source"] == "airbnb" for r in rows.values())


def test_second_import_makes_no_duplicates(db, prop):
    data = (FIXTURES / "airbnb.ics").read_bytes()
    import_calendar(db, prop, "airbnb", data)
    result = import_calendar(db, prop, "airbnb", data)
    assert (result.created, result.updated, result.gone, result.returned) == (0, 0, 0, 0)
    assert len(bookings(db)) == 4


def test_same_uid_in_two_sources_or_properties_is_separate(db, prop):
    other = make_property(db, "Second")
    data = ics(event(uid="same"))
    import_calendar(db, prop, "airbnb", data)
    import_calendar(db, prop, "booking", data)
    import_calendar(db, other, "airbnb", data)
    assert len(bookings(db)) == 3


def test_changed_dates_update_the_booking(db, prop):
    import_calendar(db, prop, "airbnb", ics(event(start="20270110", end="20270114")))
    result = import_calendar(db, prop, "airbnb", ics(event(start="20270111", end="20270116")))
    row = by_uid(db, "u1")
    assert (row["check_in"], row["check_out"]) == ("2027-01-11", "2027-01-16")
    assert result.updated == 1 and len(bookings(db)) == 1


def test_import_never_overwrites_what_the_host_typed(db, prop):
    import_calendar(db, prop, "airbnb", ics(event(summary="Something new")))
    with db:
        db.execute(
            """UPDATE bookings SET guest_name = 'Demo Ana', currency = 'ALL',
               room_total_cents = 50000, commission_cents = 7000, rate_to_all = '97.5',
               paid_on = '2027-01-14', notes = 'late arrival', kind = 'stay'"""
        )
    import_calendar(db, prop, "airbnb", ics(event(summary="Something new", end="20270115")))
    row = by_uid(db, "u1")
    assert row["check_out"] == "2027-01-15"
    assert (row["guest_name"], row["currency"], row["room_total_cents"]) == (
        "Demo Ana",
        "ALL",
        50000,
    )
    assert (row["commission_cents"], row["rate_to_all"], row["paid_on"]) == (
        7000,
        "97.5",
        "2027-01-14",
    )
    assert row["notes"] == "late arrival"
    assert row["kind"] == "stay"


def test_hosts_decision_on_an_unconfirmed_booking_survives(db, prop):
    data = (FIXTURES / "booking.ics").read_bytes()
    import_calendar(db, prop, "booking", data)
    with db:
        db.execute("UPDATE bookings SET kind = 'block' WHERE uid = 'demo-booking-1@example.test'")
        db.execute("UPDATE bookings SET kind = 'stay' WHERE uid = 'demo-booking-2@example.test'")
    result = import_calendar(db, prop, "booking", data)
    assert by_uid(db, "demo-booking-1@example.test")["kind"] == "block"
    assert by_uid(db, "demo-booking-2@example.test")["kind"] == "stay"
    assert result.warnings == []


def test_a_stay_that_turns_into_a_block_in_the_feed_is_flagged_not_changed(db, prop):
    import_calendar(db, prop, "airbnb", ics(event(summary="Reserved")))
    result = import_calendar(db, prop, "airbnb", ics(event(summary="Not available")))
    assert by_uid(db, "u1")["kind"] == "stay"
    assert any("different in the calendar" in w for w in result.warnings)


def test_hosts_cancellation_survives_an_import(db, prop):
    import_calendar(db, prop, "airbnb", ics(event()))
    with db:
        db.execute("UPDATE bookings SET status = 'cancelled'")
    import_calendar(
        db, prop, "airbnb", ics(event(), event(uid="other", start="20270301", end="20270302"))
    )
    assert by_uid(db, "u1")["status"] == "cancelled"


def test_future_booking_gone_from_the_feed_becomes_missing_and_comes_back(db, prop):
    both = ics(event(uid="a"), event(uid="b", start="20270201", end="20270203"))
    import_calendar(db, prop, "airbnb", both)
    result = import_calendar(db, prop, "airbnb", ics(event(uid="a")))
    assert result.gone == 1
    assert by_uid(db, "b")["status"] == "missing"
    assert len(bookings(db)) == 2

    again = import_calendar(db, prop, "airbnb", both)
    assert again.returned == 1
    assert by_uid(db, "b")["status"] == "active"


def test_a_stay_in_progress_counts_as_future_and_a_past_one_is_left_alone(db, prop):
    current = event(uid="now", start="20261224", end="20261228")
    past = event(uid="past", start="20261201", end="20261205")
    ends_today = event(uid="today", start="20261220", end="20261226")
    import_calendar(db, prop, "airbnb", ics(current, past, ends_today, event(uid="keep")))
    import_calendar(db, prop, "airbnb", ics(event(uid="keep")))
    assert by_uid(db, "now")["status"] == "missing"
    assert by_uid(db, "past")["status"] == "active"
    assert by_uid(db, "today")["status"] == "active"


def test_missing_is_judged_per_source(db, prop):
    import_calendar(
        db, prop, "booking", ics(event(uid="b1"), event(uid="b2", start="20270301", end="20270303"))
    )
    import_calendar(db, prop, "airbnb", ics(event(uid="a1")))
    assert {r["uid"]: r["status"] for r in bookings(db)} == {
        "b1": "active",
        "b2": "active",
        "a1": "active",
    }


def test_manual_bookings_are_never_touched(db, prop):
    import_calendar(db, prop, "airbnb", ics(event(uid="a1")))
    with db:
        db.execute(
            """INSERT INTO bookings (property_id, source, uid, check_in, check_out, kind)
               VALUES (?, 'manual', 'm1', '2027-05-01', '2027-05-03', 'stay')""",
            (prop,),
        )
    import_calendar(db, prop, "airbnb", ics(event(uid="a1")))
    assert by_uid(db, "m1")["status"] == "active"


@pytest.mark.parametrize("data", [b"hello", b"", b"\xff\xfe\x00 not a calendar"])
def test_broken_feed_changes_nothing_and_stores_an_error(db, prop, data):
    add_feed(db, prop)
    import_calendar(
        db, prop, "airbnb", ics(event(uid="a"), event(uid="b", start="20270201", end="20270203"))
    )
    before = [tuple(r) for r in bookings(db)]
    result = import_calendar(db, prop, "airbnb", data)
    assert not result.ok
    assert [tuple(r) for r in bookings(db)] == before
    feed = db.execute("SELECT * FROM feeds").fetchone()
    assert feed["last_error"] == result.message and feed["last_error"]


def test_empty_calendar_changes_nothing_and_stores_an_error(db, prop):
    add_feed(db, prop)
    import_calendar(db, prop, "airbnb", ics(event(uid="a")))
    result = import_calendar(db, prop, "airbnb", ics())
    assert not result.ok
    assert by_uid(db, "a")["status"] == "active"
    assert "no bookings" in db.execute("SELECT last_error FROM feeds").fetchone()[0]


def test_calendar_with_only_unusable_events_is_treated_as_empty(db, prop):
    import_calendar(db, prop, "airbnb", ics(event(uid="a")))
    result = import_calendar(db, prop, "airbnb", ics(event(uid="r", extra=("RRULE:FREQ=DAILY",))))
    assert not result.ok and "repeating" in result.message
    assert by_uid(db, "a")["status"] == "active"


def test_a_good_import_clears_the_old_error_and_notes_the_time(db, prop):
    add_feed(db, prop)
    import_calendar(db, prop, "airbnb", b"hello")
    import_calendar(db, prop, "airbnb", ics(event()))
    feed = db.execute("SELECT * FROM feeds").fetchone()
    assert feed["last_error"] is None and feed["last_sync_at"]


def test_upload_does_not_write_the_feed_row(db, prop):
    add_feed(db, prop)
    import_calendar(db, prop, "airbnb", b"hello", record=False)
    assert db.execute("SELECT last_error FROM feeds").fetchone()[0] is None


def test_repeating_entries_are_reported_not_silently_dropped(db, prop):
    result = import_calendar(
        db, prop, "airbnb", ics(event(uid="a"), event(uid="r", extra=("RRULE:FREQ=DAILY",)))
    )
    assert result.ok and "repeating" in result.message


def test_the_import_is_one_transaction(db, prop, monkeypatch):
    import_calendar(db, prop, "airbnb", ics(event(uid="a")))
    real = sync._insert
    calls = []

    def failing(*args):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("disk problem")
        real(*args)

    monkeypatch.setattr(sync, "_insert", failing)
    data = ics(
        event(uid="n1", start="20270301", end="20270302"),
        event(uid="n2", start="20270401", end="20270402"),
    )
    with pytest.raises(RuntimeError):
        import_calendar(db, prop, "airbnb", data)
    assert [r["uid"] for r in bookings(db)] == ["a"]
    assert by_uid(db, "a")["status"] == "active"


@pytest.mark.parametrize(
    ("invoice", "warned"), [("draft", False), ("approved", True), ("sent", True)]
)
def test_changed_dates_with_an_issued_invoice_are_reported(db, prop, invoice, warned):
    import_calendar(db, prop, "airbnb", ics(event(start="20270110", end="20270114")))
    booking = by_uid(db, "u1")["id"]
    with db:
        db.execute(
            """INSERT INTO invoices (booking_id, status, doc_id, payment_type, total_cents,
               created_at)
               VALUES (?, ?, 'doc-1', 'CASH', 100, '2026-12-26T10:00:00')""",
            (booking, invoice),
        )
    result = import_calendar(db, prop, "airbnb", ics(event(start="20270110", end="20270115")))
    assert by_uid(db, "u1")["check_out"] == "2027-01-15"
    assert any("invoice" in w for w in result.warnings) is warned
    assert ("invoice" in result.message) is warned


def test_sync_feed_fetches_with_the_saved_address(db, prop):
    add_feed(db, prop)
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=ics(event()))

    result = sync.sync_feed(db, prop, "airbnb", transport=httpx.MockTransport(handler))
    assert result.ok and len(bookings(db)) == 1
    assert seen == ["https://www.airbnb.com/calendar/ical/1.ics?s=secret"]


def test_sync_feed_stores_a_fetch_error_without_the_address(db, prop):
    add_feed(db, prop)

    def handler(request):
        raise httpx.ConnectError("boom " + str(request.url))

    result = sync.sync_feed(db, prop, "airbnb", transport=httpx.MockTransport(handler))
    stored = db.execute("SELECT last_error FROM feeds").fetchone()[0]
    assert not result.ok and stored == result.message
    assert "secret" not in stored and "airbnb.com" not in stored
    assert fetch.TRANSPORT is None


def test_sync_feed_without_an_address(db, prop):
    assert not sync.sync_feed(db, prop, "airbnb").ok


def test_refused_feed_of_only_cancelled_entries_does_not_claim_a_change(db, prop):
    import_calendar(db, prop, "airbnb", ics(event(uid="a")))
    result = import_calendar(db, prop, "airbnb", ics(event(uid="a", extra=("STATUS:CANCELLED",))))
    assert not result.ok
    assert "cancelled entry was left out" in result.message
    assert "marked as gone" not in result.message
    assert by_uid(db, "a")["status"] == "active"


def test_cancelled_entries_in_a_good_feed_say_what_happened(db, prop):
    import_calendar(
        db, prop, "airbnb", ics(event(uid="a"), event(uid="b", start="20270301", end="20270302"))
    )
    result = import_calendar(
        db, prop, "airbnb", ics(event(uid="a"), event(uid="b", extra=("STATUS:CANCELLED",)))
    )
    assert result.ok and "marked as gone" in result.message
    assert by_uid(db, "b")["status"] == "missing"


@pytest.mark.parametrize(
    ("invoice", "warned"),
    [
        ("draft", False),
        ("failed", False),
        ("approved", True),
        ("sending", True),
        ("sent", True),
        ("unknown", True),
    ],
)
def test_booking_gone_from_the_feed_with_an_issued_invoice_is_reported(db, prop, invoice, warned):
    import_calendar(
        db, prop, "airbnb", ics(event(uid="a"), event(uid="b", start="20270301", end="20270304"))
    )
    booking = by_uid(db, "b")["id"]
    with db:
        db.execute(
            """INSERT INTO invoices (booking_id, status, doc_id, payment_type, total_cents,
               created_at) VALUES (?, ?, 'doc-1', 'CASH', 100, '2026-12-26T10:00:00')""",
            (booking, invoice),
        )
    result = import_calendar(db, prop, "airbnb", ics(event(uid="a")))
    assert by_uid(db, "b")["status"] == "missing"
    assert ("gone from the calendar and already has an invoice" in result.message) is warned
