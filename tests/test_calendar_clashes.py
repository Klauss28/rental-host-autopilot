import pytest

from hostpilot.calendar.clashes import find_clashes
from hostpilot.calendar.sync import import_calendar
from test_calendar_helpers import event, ics, make_property


@pytest.fixture
def prop(db):
    return make_property(db)


def add(db, prop, uid, start, end, kind="stay", status="active", source="airbnb"):
    with db:
        return db.execute(
            """INSERT INTO bookings (property_id, source, uid, check_in, check_out, kind, status)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (prop, source, uid, start, end, kind, status),
        ).lastrowid


def test_overlapping_stays_clash(db, prop):
    a = add(db, prop, "a", "2027-01-10", "2027-01-14")
    b = add(db, prop, "b", "2027-01-13", "2027-01-16", source="booking")
    assert find_clashes(db) == {a: {b}, b: {a}}


def test_same_night_inside_another_stay_clashes(db, prop):
    a = add(db, prop, "a", "2027-01-10", "2027-01-20")
    b = add(db, prop, "b", "2027-01-12", "2027-01-13")
    assert set(find_clashes(db)) == {a, b}


def test_check_out_day_equal_to_check_in_day_is_no_clash(db, prop):
    add(db, prop, "a", "2027-01-10", "2027-01-14")
    add(db, prop, "b", "2027-01-14", "2027-01-16")
    assert find_clashes(db) == {}


def test_unconfirmed_counts(db, prop):
    a = add(db, prop, "a", "2027-01-10", "2027-01-14")
    b = add(db, prop, "b", "2027-01-12", "2027-01-15", kind="unconfirmed", source="booking")
    assert set(find_clashes(db)) == {a, b}


def test_block_never_clashes_so_mirrored_calendars_are_quiet(db, prop):
    add(db, prop, "stay", "2027-01-10", "2027-01-14", source="airbnb")
    add(db, prop, "mirror", "2027-01-10", "2027-01-14", kind="block", source="booking")
    add(db, prop, "wider", "2027-01-05", "2027-01-30", kind="block", source="booking")
    assert find_clashes(db) == {}


def test_marking_the_mirrored_copy_as_a_block_clears_the_clash(db, prop):
    add(db, prop, "stay", "2027-01-10", "2027-01-14", source="airbnb")
    mirror = add(
        db, prop, "mirror", "2027-01-10", "2027-01-14", kind="unconfirmed", source="booking"
    )
    assert find_clashes(db)
    with db:
        db.execute("UPDATE bookings SET kind = 'block' WHERE id = ?", (mirror,))
    assert find_clashes(db) == {}


@pytest.mark.parametrize("status", ["cancelled", "missing"])
def test_inactive_bookings_do_not_clash(db, prop, status):
    add(db, prop, "a", "2027-01-10", "2027-01-14")
    add(db, prop, "b", "2027-01-12", "2027-01-15", status=status)
    assert find_clashes(db) == {}


def test_other_property_does_not_clash(db, prop):
    other = make_property(db, "Other")
    add(db, prop, "a", "2027-01-10", "2027-01-14")
    add(db, other, "b", "2027-01-10", "2027-01-14")
    assert find_clashes(db) == {}


def test_filter_by_property(db, prop):
    other = make_property(db, "Other")
    add(db, prop, "a", "2027-01-10", "2027-01-14")
    add(db, prop, "b", "2027-01-11", "2027-01-14")
    add(db, other, "c", "2027-01-10", "2027-01-14")
    add(db, other, "d", "2027-01-11", "2027-01-14")
    assert len(find_clashes(db, prop)) == 2 and len(find_clashes(db)) == 4


def test_imports_from_both_calendars_clash_only_when_not_a_block(db, prop):
    import_calendar(db, prop, "airbnb", ics(event(uid="r", summary="Reserved")))
    import_calendar(db, prop, "booking", ics(event(uid="c", summary="CLOSED - Not available")))
    assert len(find_clashes(db)) == 2
