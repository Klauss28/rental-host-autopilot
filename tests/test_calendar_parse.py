from datetime import date

import pytest

from hostpilot.calendar.ical import CalendarError, parse_calendar
from test_calendar_helpers import FIXTURES, event, ics


def parse(*events, source="airbnb"):
    return parse_calendar(ics(*events), source)


def only(parsed):
    assert len(parsed.events) == 1
    return parsed.events[0]


def test_airbnb_fixture():
    parsed = parse_calendar((FIXTURES / "airbnb.ics").read_bytes(), "airbnb")
    kinds = {e.uid: e.kind for e in parsed.events}
    assert kinds == {
        "demo-airbnb-1@example.test": "stay",
        "demo-airbnb-2@example.test": "block",
        "demo-airbnb-3@example.test": "stay",
        "demo-airbnb-4@example.test": "stay",
    }
    first = parsed.events[0]
    assert first.reservation_url == "https://www.airbnb.com/hosting/reservations/details/HMDEMO0001"
    assert first.phone_last4 == "0001"


def test_booking_fixture_is_unconfirmed():
    parsed = parse_calendar((FIXTURES / "booking.ics").read_bytes(), "booking")
    assert [e.kind for e in parsed.events] == ["unconfirmed", "unconfirmed"]


@pytest.mark.parametrize(
    ("summary", "kind"),
    [
        ("Reserved", "stay"),
        ("  reserved ", "stay"),
        ("Airbnb (Not available)", "block"),
        ("Not available", "block"),
        ("CLOSED - Not available", "unconfirmed"),
        ("Something new", "unconfirmed"),
        ("", "unconfirmed"),
    ],
)
def test_airbnb_summaries(summary, kind):
    assert only(parse(event(summary=summary))).kind == kind


def test_booking_never_guesses_even_for_reserved():
    assert only(parse(event(summary="Reserved"), source="booking")).kind == "unconfirmed"


def test_missing_summary_is_unconfirmed():
    assert only(parse(event(summary=None))).kind == "unconfirmed"


def test_check_out_is_the_end_day():
    e = only(parse(event(start="20270110", end="20270114")))
    assert (e.check_in, e.check_out) == (date(2027, 1, 10), date(2027, 1, 14))


@pytest.mark.parametrize(
    "link",
    [
        "http://www.airbnb.com/hosting/1",
        "https://airbnb.com.evil.example/x",
        "https://evilairbnb.com/x",
        "https://user@www.airbnb.com/x",
        "https://www.airbnb.com:8443/x",
        "https://www.booking.com/x",
    ],
)
def test_reservation_link_kept_only_for_https_airbnb(link):
    extra = (f"DESCRIPTION:Reservation URL: {link}\\nPhone Number (Last 4 Digits): 4242",)
    e = only(parse(event(extra=extra)))
    assert e.reservation_url is None
    assert e.phone_last4 == "4242"


def test_country_domain_link_is_kept():
    extra = ("DESCRIPTION:Reservation URL: https://www.airbnb.it/hosting/reservations/details/X.",)
    assert only(parse(event(extra=extra))).reservation_url.endswith("/details/X")


def test_phone_needs_exactly_four_digits():
    extra = ("DESCRIPTION:Phone Number (Last 4 Digits): 12345",)
    assert only(parse(event(extra=extra))).phone_last4 is None


def test_utc_time_is_converted_to_tirane_day():
    # 23:30 UTC on 9 Jan is 00:30 on 10 Jan in Tirane (winter time, UTC+1).
    e = only(parse(event(start="20270109T233000Z", end="20270112T080000Z", date=False)))
    assert (e.check_in, e.check_out) == (date(2027, 1, 10), date(2027, 1, 12))


def test_zone_and_floating_times():
    zoned = event(
        start=None,
        end=None,
        extra=(
            "DTSTART;TZID=Europe/Tirane:20270110T150000",
            "DTEND;TZID=Europe/Tirane:20270113T110000",
        ),
    )
    floating = event(uid="u2", start="20270120T150000", end="20270122T110000", date=False)
    parsed = parse(zoned, floating)
    days = {e.uid: (e.check_in, e.check_out) for e in parsed.events}
    assert days["u1"] == (date(2027, 1, 10), date(2027, 1, 13))
    assert days["u2"] == (date(2027, 1, 20), date(2027, 1, 22))


def test_missing_dtend_on_a_date_is_one_night():
    e = only(parse(event(end=None)))
    assert e.check_out == date(2027, 1, 11)


def test_duration_instead_of_end():
    e = only(parse(event(end=None, extra=("DURATION:P3D",))))
    assert e.check_out == date(2027, 1, 13)


def test_missing_dtend_on_a_time_has_no_nights():
    parsed = parse(event(start="20270110T150000Z", end=None, date=False))
    assert parsed.events == []
    assert parsed.unusable == 1


@pytest.mark.parametrize(("start", "end"), [("20270110", "20270110"), ("20270114", "20270110")])
def test_zero_length_and_backwards_events_are_skipped(start, end):
    parsed = parse(event(start=start, end=end), event(uid="ok", start="20270201", end="20270203"))
    assert [e.uid for e in parsed.events] == ["ok"]
    assert parsed.unusable == 1


def test_event_without_start_is_skipped():
    parsed = parse(event(start=None))
    assert parsed.events == [] and parsed.unusable == 1


def test_missing_uid_gets_a_stable_one():
    first = only(parse(event(uid=None)))
    second = only(parse(event(uid=None)))
    other = only(parse(event(uid=None, start="20270301", end="20270303")))
    assert first.uid == second.uid != other.uid
    assert parse(event(uid=None)).without_uid == 1


def test_cancelled_event_is_left_out():
    parsed = parse(event(extra=("STATUS:CANCELLED",)), event(uid="b", extra=("STATUS:CONFIRMED",)))
    assert [e.uid for e in parsed.events] == ["b"]
    assert parsed.cancelled == 1


def test_duplicates_in_one_file_keep_the_newest_sequence():
    parsed = parse(
        event(end="20270112", extra=("SEQUENCE:2",)),
        event(end="20270111", extra=("SEQUENCE:1",)),
    )
    assert only(parsed).check_out == date(2027, 1, 12)
    assert parsed.duplicates == 1


def test_duplicates_with_equal_sequence_keep_the_later_one():
    parsed = parse(event(end="20270111"), event(end="20270112"))
    assert only(parsed).check_out == date(2027, 1, 12)


@pytest.mark.parametrize(
    "line",
    ["RRULE:FREQ=WEEKLY;COUNT=4", "RDATE;VALUE=DATE:20270201", "RECURRENCE-ID;VALUE=DATE:20270117"],
)
def test_repeating_events_are_skipped_and_counted(line):
    parsed = parse(event(extra=(line,)), event(uid="plain", start="20270301", end="20270302"))
    assert [e.uid for e in parsed.events] == ["plain"]
    assert parsed.recurring == 1


@pytest.mark.parametrize(
    "data",
    [b"", b"hello", b"\xff\xfe\x00 garbage \x01", b"BEGIN:VEVENT\r\nUID:x\r\nEND:VEVENT\r\n"],
)
def test_garbage_is_refused_without_echoing_it(data):
    with pytest.raises(CalendarError) as caught:
        parse_calendar(data, "airbnb")
    assert "garbage" not in str(caught.value)


def test_calendar_without_events_parses_to_nothing():
    assert parse().events == []


def test_byte_order_mark_is_accepted():
    data = b"\xef\xbb\xbf" + ics(event())
    assert len(parse_calendar(data, "airbnb").events) == 1
