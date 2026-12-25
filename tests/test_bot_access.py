from datetime import date

import pytest

from hostpilot.bot.access import private_access

TODAY = date(2026, 12, 26)


def booking(check_in="2026-12-25", check_out="2026-12-29", **changes):
    return {
        "property_id": 1,
        "kind": "stay",
        "status": "active",
        "check_in": check_in,
        "check_out": check_out,
    } | changes


@pytest.mark.parametrize(
    ("check_in", "check_out"),
    [
        ("2026-12-25", "2026-12-29"),  # in the middle
        ("2026-12-27", "2026-12-30"),  # the day before check-in
        ("2026-12-20", "2026-12-26"),  # the check-out day
    ],
)
def test_allowed_inside_the_window(check_in, check_out):
    assert private_access(booking(check_in, check_out), 1, TODAY).allowed


@pytest.mark.parametrize(
    ("what", "linked", "words"),
    [
        ("none", None, "No booking"),
        ("other property", booking(property_id=2), "another property"),
        ("unconfirmed", booking(kind="unconfirmed"), "not confirmed"),
        ("block", booking(kind="block"), "not confirmed"),
        ("cancelled", booking(status="cancelled"), "cancelled"),
        ("missing", booking(status="missing"), "missing"),
        ("two days early", booking("2026-12-28", "2026-12-30"), "Too early"),
        ("a day late", booking("2026-12-20", "2026-12-25"), "Too late"),
    ],
)
def test_refused_outside_the_rule(what, linked, words):
    access = private_access(linked, 1, TODAY)
    assert not access.allowed, what
    assert words in access.reason
