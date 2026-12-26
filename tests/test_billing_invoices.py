from datetime import date

import pytest

from hostpilot.billing import invoices as inv
from test_billing_support import (  # noqa: F401
    add_booking,
    add_extra,
    add_host,
    add_property,
    line_tuples,
    seeded_file,
)

DEMO_STAY = 5  # 30 Dec 2026 to 3 Jan 2027, 20,000.00 lek, accommodation, VAT registered

pytestmark = pytest.mark.usefixtures("seeded_file")


def test_demo_stay_across_the_rate_change(demo_db):
    draft = inv.build_draft(demo_db, DEMO_STAY)
    assert line_tuples(draft.lines) == [
        ("Room - 2 nights (30-31 Dec 2026)", 2, 6, 1_000_000, 943_396, 56_604),
        ("Room - 2 nights (1-2 Jan 2027)", 2, 10, 1_000_000, 909_091, 90_909),
        ("Minibar", 1, 20, 120_000, 100_000, 20_000),
        ("Airport transfer", 1, 21, 600_000, 495_868, 104_132),
    ]
    assert draft.total_cents == 2_720_000
    assert [
        (t.vat_percent, t.gross_cents, t.net_cents, t.vat_cents) for t in draft.rate_totals()
    ] == [
        (6, 1_000_000, 943_396, 56_604),
        (10, 1_000_000, 909_091, 90_909),
        (20, 120_000, 100_000, 20_000),
        (21, 600_000, 495_868, 104_132),
    ]


@pytest.mark.parametrize(
    ("first", "last", "text"),
    [
        (date(2026, 12, 31), date(2026, 12, 31), "31 Dec 2026"),
        (date(2026, 12, 30), date(2026, 12, 31), "30-31 Dec 2026"),
        (date(2027, 1, 30), date(2027, 2, 2), "30 Jan - 2 Feb 2027"),
        (date(2026, 12, 30), date(2027, 1, 2), "30 Dec 2026 - 2 Jan 2027"),
    ],
)
def test_ranges_of_nights(first, last, text):
    assert inv.format_nights(first, last) == text


@pytest.fixture
def unit(db):
    host = add_host(db)
    return {
        "host": host,
        "hotel": add_property(db, host, "accommodation"),
        "farm": add_property(db, host, "agritourism"),
        "plain": add_property(db, host, "none"),
    }


def test_one_night_and_many_nights_wording(db, unit):
    one = add_booking(db, unit["plain"], "2026-08-10", "2026-08-11", room=12000)
    three = add_booking(db, unit["plain"], "2026-08-12", "2026-08-15", room=36000)
    assert inv.build_draft(db, one).lines[0].description == "Room - 1 night"
    assert inv.build_draft(db, three).lines[0].description == "Room - 3 nights"


def test_left_over_cents_go_to_the_first_nights_and_lines_add_up(db, unit):
    # 3 nights: 30 Dec, 31 Dec, 1 Jan. 10000 splits as 3334 + 3333 + 3333.
    booking = add_booking(db, unit["hotel"], "2026-12-30", "2027-01-02", room=10000)
    draft = inv.build_draft(db, booking)
    assert line_tuples(draft.lines) == [
        ("Room - 2 nights (30-31 Dec 2026)", 2, 6, 6667, 6290, 377),
        ("Room - 1 night (1 Jan 2027)", 1, 10, 3333, 3030, 303),
    ]
    assert draft.total_cents == 10000


def test_one_cent_extra_goes_to_the_first_night(db, unit):
    # 2 nights, 10001 splits as 5001 + 5000.
    booking = add_booking(db, unit["hotel"], "2026-12-31", "2027-01-02", room=10001)
    assert line_tuples(inv.build_draft(db, booking).lines) == [
        ("Room - 1 night (31 Dec 2026)", 1, 6, 5001, 4718, 283),
        ("Room - 1 night (1 Jan 2027)", 1, 10, 5000, 4545, 455),
    ]


def test_agritourism_stays_one_line_and_restaurant_keeps_six_percent(db, unit):
    booking = add_booking(db, unit["farm"], "2026-12-30", "2027-01-03", room=2_000_000)
    add_extra(db, booking, "restaurant", "Dinner", 2, 150_000, "2027-01-01")
    add_extra(db, booking, "drinks", "Wine", 1, 80_000, "2027-01-01")
    assert line_tuples(inv.build_draft(db, booking).lines) == [
        ("Room - 4 nights", 4, 6, 2_000_000, 1_886_792, 113_208),
        ("Dinner", 2, 6, 300_000, 283_019, 16_981),
        ("Wine", 1, 21, 80_000, 66_116, 13_884),
    ]


def test_host_without_vat_gets_one_line_at_zero(db):
    host = add_host(db, vat=0)
    prop = add_property(db, host, "accommodation")
    booking = add_booking(db, prop, "2026-12-30", "2027-01-03", room=2_000_000)
    add_extra(db, booking, "minibar", "Minibar", 1, 1000, "2027-01-01")
    assert line_tuples(inv.build_draft(db, booking).lines) == [
        ("Room - 4 nights", 4, 0, 2_000_000, 2_000_000, 0),
        ("Minibar", 1, 0, 1000, 1000, 0),
    ]


def test_eur_is_converted_first_then_split(db, unit):
    booking = add_booking(
        db, unit["hotel"], "2026-08-10", "2026-08-13", currency="EUR", room=15000, rate="96.8"
    )
    add_extra(db, booking, "sunbed", "Sunbed", 2, 1000, "2026-08-11")
    draft = inv.build_draft(db, booking)
    assert line_tuples(draft.lines) == [
        ("Room - 3 nights", 3, 6, 1_452_000, 1_369_811, 82_189),
        ("Sunbed", 2, 20, 193_600, 161_333, 32_267),
    ]
    assert draft.total_cents == 1_645_600


@pytest.mark.parametrize(
    "typed",
    [
        "Room - 3 nights",
        "room",
        "  ROOM\n- 1 night",
        "\u200bRoom",
        "\uff32\uff2f\uff2f\uff2d",
        "- Room",
    ],
)
def test_a_typed_description_cannot_pass_for_a_room_line(db, unit, typed):
    booking = add_booking(db, unit["plain"], "2026-08-10", "2026-08-12", room=20000)
    add_extra(db, booking, "other", typed, 1, 5000, "2026-08-11")
    lines = inv.build_draft(db, booking).lines
    assert lines[0].category == "room"
    extra = lines[1]
    assert extra.category == "other"
    assert extra.description.startswith("Extra - ")
    assert "\n" not in extra.description


def test_description_is_cleaned_and_never_empty(db, unit):
    booking = add_booking(db, unit["plain"], "2026-08-10", "2026-08-12", room=20000)
    add_extra(db, booking, "parking", "  \t\n ", 1, 500, "2026-08-11")
    add_extra(db, booking, "other", "Two\nlines\x07 here", 1, 500, "2026-08-11")
    descriptions = [line.description for line in inv.build_draft(db, booking).lines[1:]]
    assert descriptions == ["Parking", "Two lines here"]


@pytest.mark.parametrize(
    ("make", "phrase"),
    [
        (
            lambda db, u: add_booking(db, u["hotel"], "2026-08-10", "2026-08-12", kind="block"),
            "block",
        ),
        (
            lambda db, u: add_booking(
                db, u["hotel"], "2026-08-10", "2026-08-12", kind="unconfirmed"
            ),
            "not yet confirmed",
        ),
        (
            lambda db, u: add_booking(
                db, u["hotel"], "2026-08-10", "2026-08-12", status="cancelled"
            ),
            "cancelled",
        ),
        (
            lambda db, u: add_booking(db, u["hotel"], "2026-08-10", "2026-08-12", status="missing"),
            "gone from the calendar",
        ),
        (
            lambda db, u: add_booking(db, u["hotel"], "2026-08-10", "2026-08-12", room=None),
            "no price",
        ),
        (
            lambda db, u: add_booking(db, u["hotel"], "2026-08-10", "2026-08-12", room=0),
            "price is 0",
        ),
        (
            lambda db, u: add_booking(
                db, u["hotel"], "2026-08-10", "2026-08-12", currency="EUR", room=10000
            ),
            "no exchange rate",
        ),
    ],
)
def test_refusals(db, unit, make, phrase):
    booking = make(db, unit)
    with pytest.raises(inv.NotInvoiceable, match=phrase):
        inv.build_draft(db, booking)


def test_a_missing_booking_is_refused(db):
    with pytest.raises(inv.NotInvoiceable, match="does not exist"):
        inv.build_draft(db, 999)


def test_individual_host_gets_an_explanation(demo_db):
    with pytest.raises(inv.NotInvoiceable, match="individual host.*DIVA.*no fiscal invoice"):
        inv.build_draft(demo_db, 1)


def test_business_host_without_nipt_is_refused(db):
    host = add_host(db, nipt=None)
    booking = add_booking(db, add_property(db, host), "2026-08-10", "2026-08-12")
    with pytest.raises(inv.NotInvoiceable, match="NIPT"):
        inv.build_draft(db, booking)


def test_a_free_extra_is_left_out_and_named(db, unit):
    booking = add_booking(db, unit["plain"], "2026-08-10", "2026-08-12", room=20000)
    add_extra(db, booking, "drinks", "Welcome drink", 1, 0, "2026-08-11")
    add_extra(db, booking, "parking", "Parking", 1, 1200, "2026-08-11")
    draft = inv.build_draft(db, booking)
    assert line_tuples(draft.lines) == [
        ("Room - 2 nights", 2, 20, 20000, 16667, 3333),
        ("Parking", 1, 20, 1200, 1000, 200),
    ]
    assert draft.total_cents == 21200
    assert draft.free_extras == ["Welcome drink"]


def test_extra_with_a_broken_date_is_refused(db, unit):
    booking = add_booking(db, unit["plain"], "2026-08-10", "2026-08-12")
    add_extra(db, booking, "parking", "Parking", 1, 500, "soon")
    with pytest.raises(inv.NotInvoiceable, match="no valid date"):
        inv.build_draft(db, booking)


@pytest.fixture
def draft_id(db, unit):
    booking = add_booking(db, unit["plain"], "2026-08-10", "2026-08-13", room=36000)
    return inv.create_draft(db, booking, "CASH")


def test_create_stores_lines_and_one_invoice_per_booking(db, draft_id):
    row = inv.get_invoice(db, draft_id)
    assert (row["status"], row["total_cents"], row["payment_type"]) == ("draft", 36000, "CASH")
    assert len(row["doc_id"]) == 36
    assert line_tuples(inv.stored_lines(db, draft_id)) == [
        ("Room - 3 nights", 3, 20, 36000, 30000, 6000)
    ]
    with pytest.raises(inv.InvoiceError, match="already has an invoice"):
        inv.create_draft(db, row["booking_id"], "CASH")


def test_create_refuses_unknown_payment_type_and_unfit_bookings(db, unit):
    booking = add_booking(db, unit["plain"], "2026-08-10", "2026-08-13")
    with pytest.raises(inv.InvoiceError, match="how the guest paid"):
        inv.create_draft(db, booking, "BITCOIN")
    block = add_booking(db, unit["plain"], "2026-09-10", "2026-09-13", kind="block")
    with pytest.raises(inv.InvoiceError, match="block"):
        inv.create_draft(db, block, "CASH")
    assert db.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == 0


def test_a_fresh_draft_is_not_stale(db, draft_id):
    assert inv.freshness(db, inv.get_invoice(db, draft_id)) == inv.Freshness(False)


def test_stale_when_the_price_or_an_extra_changes(db, draft_id):
    row = inv.get_invoice(db, draft_id)
    with db:
        db.execute(
            "UPDATE bookings SET room_total_cents = 39000 WHERE id = ?", (row["booking_id"],)
        )
    assert inv.freshness(db, row).stale
    with db:
        db.execute(
            "UPDATE bookings SET room_total_cents = 36000 WHERE id = ?", (row["booking_id"],)
        )
    assert not inv.freshness(db, row).stale
    add_extra(db, row["booking_id"], "parking", "Parking", 1, 500, "2026-08-11")
    assert inv.freshness(db, row).stale


def test_stale_draft_cannot_be_approved_until_rebuilt(db, draft_id):
    booking = inv.get_invoice(db, draft_id)["booking_id"]
    with db:
        db.execute("UPDATE bookings SET room_total_cents = 39000 WHERE id = ?", (booking,))
    with pytest.raises(inv.InvoiceError, match="changed after this draft"):
        inv.approve(db, draft_id)
    doc_id = inv.get_invoice(db, draft_id)["doc_id"]
    inv.rebuild(db, draft_id)
    row = inv.get_invoice(db, draft_id)
    assert (row["total_cents"], row["doc_id"]) == (39000, doc_id)
    assert inv.stored_lines(db, draft_id)[0].gross_cents == 39000
    inv.approve(db, draft_id)
    assert inv.get_invoice(db, draft_id)["status"] == "approved"


def test_booking_that_cannot_be_invoiced_any_more_blocks_approval(db, draft_id):
    booking = inv.get_invoice(db, draft_id)["booking_id"]
    with db:
        db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking,))
    check = inv.freshness(db, inv.get_invoice(db, draft_id))
    assert check.stale and "cancelled" in check.reason
    with pytest.raises(inv.InvoiceError, match="cancelled"):
        inv.approve(db, draft_id)


def test_approved_goes_back_to_draft_and_changes_are_refused_after_a_send(db, draft_id):
    inv.approve(db, draft_id)
    inv.back_to_draft(db, draft_id)
    row = inv.get_invoice(db, draft_id)
    assert (row["status"], row["approved_at"]) == ("draft", None)
    inv.approve(db, draft_id)
    with db:
        db.execute(
            "UPDATE invoices SET status = 'sent', fiscal_ref = 'X' WHERE id = ?", (draft_id,)
        )
    for step in (inv.back_to_draft, inv.rebuild, inv.approve):
        with pytest.raises(inv.InvoiceError):
            step(db, draft_id)
    assert inv.get_invoice(db, draft_id)["status"] == "sent"


@pytest.mark.parametrize("state", ["sending", "unknown", "sent"])
def test_after_a_send_attempt_nothing_changes(db, draft_id, state):
    with db:
        db.execute("UPDATE invoices SET status = ? WHERE id = ?", (state, draft_id))
    for step in (inv.back_to_draft, inv.rebuild, inv.approve):
        with pytest.raises(inv.InvoiceError):
            step(db, draft_id)
    assert inv.get_invoice(db, draft_id)["status"] == state


def test_rebuild_changes_the_payment_type_and_failed_goes_back_to_draft(db, draft_id):
    inv.rebuild(db, draft_id, "CARD")
    assert inv.get_invoice(db, draft_id)["payment_type"] == "CARD"
    with db:
        db.execute("UPDATE invoices SET status = 'failed', error = 'no' WHERE id = ?", (draft_id,))
    inv.rebuild(db, draft_id)
    row = inv.get_invoice(db, draft_id)
    assert (row["status"], row["error"]) == ("draft", None)


def test_candidates_split_ready_and_blocked(demo_db):
    found, individuals = inv.candidates(demo_db)
    by_id = {c.booking["id"]: c for c in found}
    assert by_id[DEMO_STAY].total_cents == 2_720_000
    assert "no price" in by_id[7].reason
    assert 1 not in by_id and 2 not in by_id  # individual host
    assert individuals == ["Demo Mira (individual)"]
