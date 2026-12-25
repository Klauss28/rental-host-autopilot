import csv
import io
from datetime import date

import pytest
from openpyxl import load_workbook

from hostpilot.billing import export, income
from test_billing_support import add_booking, add_extra, add_host, add_property, seeded_file  # noqa: F401

pytestmark = pytest.mark.usefixtures("seeded_file")


def rows(sheet):
    return [(r.booking_id, r.day, r.expected, r.gross, r.commission, r.net) for r in sheet.rows]


def test_demo_individual_2026(demo_db):
    sheet = income.build_sheet(demo_db, 1, 2026)
    # Anna: 220.00 EUR at 96.5 = 21,230.00 lek; commission 33.00 EUR = 3,184.50 lek.
    assert rows(sheet) == [(1, "2026-11-17", False, 2_123_000, 318_450, 1_804_550)]
    assert (sheet.gross, sheet.commission, sheet.net) == (2_123_000, 318_450, 1_804_550)
    # 15% of 1,804,550 is 270,682.5, rounded half up.
    assert sheet.diva_estimate == 270_683
    assert not sheet.over_declaration_line
    assert sheet.diva_due == date(2027, 3, 31)
    # Luca is priced in EUR with no rate.
    assert [(m.booking_id, m.reason) for m in sheet.missing] == [
        (2, "price in EUR and no exchange rate")
    ]


def test_demo_business_2026_and_2027(demo_db):
    sheet = income.build_sheet(demo_db, 2, 2026)
    # Marco: room 1,452,000 + sunbed 2 x 10.00 EUR = 193,600; commission 22.50 EUR = 217,800.
    # Sofia: room 900,000 + dinner 2 x 1,500.00 + wine 800.00 = 1,280,000, no commission.
    assert rows(sheet) == [
        (4, "2026-12-09", False, 1_645_600, 217_800, 1_427_800),
        (6, "2026-12-18", False, 1_280_000, 0, 1_280_000),
    ]
    assert [(r.running_gross, r.running_net) for r in sheet.rows] == [
        (1_645_600, 1_427_800),
        (2_925_600, 2_707_800),
    ]
    assert [(m.month, m.stays, m.gross, m.net, m.running_net) for m in sheet.months] == [
        ("2026-12", 2, 2_925_600, 2_707_800, 2_707_800)
    ]
    assert (sheet.gross, sheet.commission, sheet.net) == (2_925_600, 217_800, 2_707_800)
    assert sheet.vat_threshold == 1_000_000_000 and not sheet.vat_threshold_reached
    assert sheet.missing == []

    later = income.build_sheet(demo_db, 2, 2027)
    # Elira: 2,000,000 + minibar 120,000 + transfer 600,000; commission 300,000.
    assert rows(later) == [(5, "2027-01-03", False, 2_720_000, 300_000, 2_420_000)]
    assert later.vat_threshold == 500_000_000
    assert [(m.booking_id, m.reason) for m in later.missing] == [(7, "no price")]


def test_month_is_the_paid_month_else_checkout_month_marked_expected(db):
    host = add_host(db)
    prop = add_property(db, host)
    paid = add_booking(db, prop, "2026-12-28", "2027-01-03", room=100_000, paid_on="2026-12-31")
    unpaid = add_booking(db, prop, "2026-03-01", "2026-03-10", room=50_000)
    sheet = income.build_sheet(db, host, 2026)
    assert [(r.booking_id, r.month, r.expected) for r in sheet.rows] == [
        (unpaid, "2026-03", True),
        (paid, "2026-12", False),
    ]
    assert [(m.month, m.running_net) for m in sheet.months] == [
        ("2026-03", 50_000),
        ("2026-12", 150_000),
    ]
    assert income.build_sheet(db, host, 2027).rows == []


def test_only_active_stays_count_and_other_hosts_are_left_out(db):
    host, other = add_host(db), add_host(db, name="Other shpk")
    prop, other_prop = add_property(db, host), add_property(db, other)
    add_booking(db, prop, "2026-05-01", "2026-05-03", room=10_000)
    add_booking(db, prop, "2026-05-05", "2026-05-07", kind="block", room=None)
    add_booking(db, prop, "2026-05-08", "2026-05-09", kind="unconfirmed", room=None)
    add_booking(db, prop, "2026-05-10", "2026-05-11", status="cancelled", room=None)
    add_booking(db, prop, "2026-05-12", "2026-05-13", status="missing", room=None)
    add_booking(db, other_prop, "2026-05-01", "2026-05-03", room=99_999)
    sheet = income.build_sheet(db, host, 2026)
    assert (sheet.gross, len(sheet.rows), sheet.missing) == (10_000, 1, [])


def test_missing_stays_are_named_with_their_reason(db):
    host = add_host(db, tax_mode="individual", nipt=None)
    prop = add_property(db, host)
    unpriced = add_booking(db, prop, "2026-05-01", "2026-05-03", room=None, guest="No Price")
    no_rate = add_booking(
        db, prop, "2026-06-01", "2026-06-03", room=5000, currency="EUR", guest="No Rate"
    )
    add_booking(db, prop, "2026-07-01", "2026-07-03", room=20_000)
    sheet = income.build_sheet(db, host, 2026)
    assert sheet.net == 20_000
    assert [(m.booking_id, m.guest, m.reason) for m in sheet.missing] == [
        (unpriced, "No Price", "no price"),
        (no_rate, "No Rate", "price in EUR and no exchange rate"),
    ]


def test_commission_above_gross_counts_as_zero_net_with_a_note(db):
    host = add_host(db)
    prop = add_property(db, host)
    add_booking(db, prop, "2026-05-01", "2026-05-03", room=10_000, commission=15_000)
    (row,) = income.build_sheet(db, host, 2026).rows
    assert (row.gross, row.commission, row.net) == (10_000, 15_000, 0)
    assert "Commission is higher" in row.note


def test_individual_above_the_declaration_line(db):
    host = add_host(db, tax_mode="individual", nipt=None)
    prop = add_property(db, host)
    add_booking(db, prop, "2026-05-01", "2026-05-03", room=6_000_000, paid_on="2026-05-03")
    sheet = income.build_sheet(db, host, 2026)
    assert sheet.over_declaration_line
    assert sheet.diva_estimate == 900_000


def test_extras_in_eur_add_up_like_the_invoice(db):
    host = add_host(db)
    prop = add_property(db, host)
    booking = add_booking(
        db, prop, "2026-08-10", "2026-08-13", currency="EUR", room=15_000, rate="96.8"
    )
    add_extra(db, booking, "sunbed", "Sunbed", 2, 1000, "2026-08-11")
    assert income.build_sheet(db, host, 2026).gross == 1_645_600


def test_years_offered(demo_db):
    assert income.years_with_data(demo_db, 2, 2026) == [2027, 2026]


# --- exports


@pytest.fixture
def nasty(db):
    host = add_host(db, name="Nasty shpk")
    prop = add_property(db, host, name="=cmd|' /C calc'!A0")
    for index, guest in enumerate(["=1+1", "+1", "-1", "@SUM(A1)", "\tx", "\rx", "Dëmo Çela"]):
        add_booking(
            db, prop, f"2026-05-{index + 1:02d}", f"2026-05-{index + 2:02d}",
            room=10_000, guest=guest, paid_on="2026-05-20",
        )  # fmt: skip
    return income.build_sheet(db, host, 2026)


def csv_rows(data):
    text = data.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline="")))


def test_csv_has_a_byte_order_mark_and_keeps_accents(nasty):
    data = export.to_csv(nasty)
    assert data.startswith(b"\xef\xbb\xbf")
    assert "Dëmo Çela" in data.decode("utf-8-sig")


def test_csv_neutralises_formula_cells(nasty):
    rows_ = csv_rows(export.to_csv(nasty))
    guests = {row[4] for row in rows_ if len(row) == 13 and row[0] == "2026-05"}
    assert guests == {"'=1+1", "'+1", "'-1", "'@SUM(A1)", "'\tx", "'\rx", "Dëmo Çela"}
    properties = {row[3] for row in rows_ if len(row) == 13 and row[0] == "2026-05"}
    assert properties == {"'=cmd|' /C calc'!A0"}
    for row in rows_:
        for cell in row:
            assert not cell.startswith(export.DANGEROUS_START)


def test_csv_money_is_plain_decimal(demo_db):
    data = export.to_csv(income.build_sheet(demo_db, 2, 2026)).decode("utf-8-sig")
    assert "1645600" not in data
    assert "16456.00,2178.00,14278.00,16456.00,14278.00" in data


def test_xlsx_has_real_numbers_and_no_formulas(nasty):
    book = load_workbook(io.BytesIO(export.to_xlsx(nasty)))
    assert book.sheetnames == ["Summary", "Bookings", "Months", "Not counted"]
    sheet = book["Bookings"]
    guests = set()
    for row in sheet.iter_rows(min_row=2):
        guests.add(row[4].value.replace("\n", "\r"))  # XML turns a carriage return into a newline
        assert isinstance(row[7].value, (int, float)) and row[7].value == 100.0
        for cell in row:
            assert cell.data_type != "f"
            if isinstance(cell.value, str):
                assert not cell.value.startswith(export.DANGEROUS_START)
    assert guests == {"'=1+1", "'+1", "'-1", "'@SUM(A1)", "'\tx", "'\rx", "Dëmo Çela"}
    months = book["Months"]
    assert [c.value for c in months[2]][:5] == ["2026-05", 7, 700.0, 0.0, 700.0]


def test_xlsx_survives_control_characters(db):
    host = add_host(db)
    prop = add_property(db, host)
    add_booking(db, prop, "2026-05-01", "2026-05-03", guest="a\x01b", paid_on="2026-05-03")
    book = load_workbook(io.BytesIO(export.to_xlsx(income.build_sheet(db, host, 2026))))
    assert book["Bookings"]["E2"].value == "ab"


def test_exports_say_which_stays_are_missing(demo_db):
    sheet = income.build_sheet(demo_db, 1, 2026)
    text = export.to_csv(sheet).decode("utf-8-sig")
    assert "Stays not counted (no price or no rate),1" in text
    assert "price in EUR and no exchange rate" in text
    book = load_workbook(io.BytesIO(export.to_xlsx(sheet)))
    assert [c.value for c in book["Not counted"][2]][0] == 2


def test_business_exports_never_mention_diva(demo_db):
    sheet = income.build_sheet(demo_db, 2, 2026)
    assert "DIVA" not in export.to_csv(sheet).decode("utf-8-sig")
    book = load_workbook(io.BytesIO(export.to_xlsx(sheet)))
    assert not any(
        "DIVA" in str(cell.value) for page in book for row in page.iter_rows() for cell in row
    )


def test_individual_exports_carry_the_estimate_and_the_date(demo_db):
    text = export.to_csv(income.build_sheet(demo_db, 1, 2026)).decode("utf-8-sig")
    assert "Estimated DIVA tax ALL (an estimate: 15% of net),2706.83" in text
    assert "Declaration line ALL,50000.00" in text
    assert "Due date,2027-03-31" in text
