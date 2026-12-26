"""CSV and Excel files of the income sheet.

Text that starts with = + - @ tab or carriage return could run as a formula in a spreadsheet, so
every text cell gets a leading apostrophe in that case, in both formats.
"""

import csv
import io
from decimal import Decimal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from . import tax_rules
from .income import Sheet

DANGEROUS_START = ("=", "+", "-", "@", "\t", "\r")
ACCOUNTANT_LINE = "Check the tax rules with your accountant before you use this."
Cell = str | int | Decimal | None
Section = tuple[str, list[str], list[list[Cell]]]


def neutralise(value: str) -> str:
    return "'" + value if value.startswith(DANGEROUS_START) else value


def _money(cents: int) -> Decimal:
    return (Decimal(cents) / 100).quantize(Decimal("0.01"))


def sections(sheet: Sheet) -> list[Section]:
    rows: list[list[Cell]] = []
    for row in sheet.rows:
        rows.append(
            [
                row.month,
                row.day,
                "expected (check-out)" if row.expected else "paid",
                row.property_name,
                row.guest,
                row.check_in,
                row.check_out,
                _money(row.gross),
                _money(row.commission),
                _money(row.net),
                _money(row.running_gross),
                _money(row.running_net),
                row.note,
            ]
        )
    bookings: Section = (
        "Bookings",
        [
            "Month",
            "Date",
            "Date kind",
            "Property",
            "Guest",
            "Check-in",
            "Check-out",
            "Gross ALL",
            "Commission ALL",
            "Net ALL",
            "Running gross ALL",
            "Running net ALL",
            "Note",
        ],
        rows,
    )
    months: Section = (
        "Months",
        [
            "Month",
            "Stays",
            "Gross ALL",
            "Commission ALL",
            "Net ALL",
            "Running gross ALL",
            "Running net ALL",
        ],
        [
            [
                m.month,
                m.stays,
                _money(m.gross),
                _money(m.commission),
                _money(m.net),
                _money(m.running_gross),
                _money(m.running_net),
            ]
            for m in sheet.months
        ],
    )
    summary_rows: list[list[Cell]] = [
        ["Host", sheet.host["name"]],
        ["Year", sheet.year],
        ["Gross ALL", _money(sheet.gross)],
        ["Commission ALL", _money(sheet.commission)],
        ["Net ALL", _money(sheet.net)],
    ]
    if sheet.is_individual:
        summary_rows += [
            [
                f"Estimated DIVA tax ALL (an estimate: {tax_rules.DIVA_RATE_PERCENT}% of net)",
                _money(sheet.diva_estimate),
            ],
            ["Declaration line ALL", _money(tax_rules.DIVA_DECLARATION_LINE_CENTS)],
            ["Net is above the declaration line", "yes" if sheet.over_declaration_line else "no"],
            ["Due date", sheet.diva_due.isoformat()],
        ]
    else:
        summary_rows += [
            ["VAT registration threshold ALL", _money(sheet.vat_threshold)],
            [
                "Gross turnover is above the threshold",
                "yes" if sheet.vat_threshold_reached else "no",
            ],
        ]
    summary_rows += [
        ["Entries not counted", len(sheet.missing)],
        ["Note", ACCOUNTANT_LINE],
    ]
    summary: Section = ("Summary", ["Item", "Value"], summary_rows)
    missing: Section = (
        "Not counted",
        ["Booking", "Property", "Guest", "Check-in", "Check-out", "Reason", "Page"],
        [
            [
                m.booking_id,
                m.property_name,
                m.guest,
                m.check_in,
                m.check_out,
                m.reason,
                f"/bookings/{m.booking_id}",
            ]
            for m in sheet.missing
        ],
    )
    return [summary, bookings, months, missing]


def _csv_cell(value: Cell) -> str | int:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, str):
        return neutralise(value)
    return value


def to_csv(sheet: Sheet) -> bytes:
    """UTF-8 with a byte order mark, so Excel shows ë and ç."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    for title, header, rows in sections(sheet):
        writer.writerow([neutralise(title)])
        writer.writerow([neutralise(h) for h in header])
        for row in rows:
            writer.writerow([_csv_cell(cell) for cell in row])
        writer.writerow([])
    return out.getvalue().encode("utf-8-sig")


def to_xlsx(sheet: Sheet) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for title, header, rows in sections(sheet):
        page = book.create_sheet(title)
        page.append([neutralise(h) for h in header])
        for row in rows:
            page.append(
                [
                    ILLEGAL_CHARACTERS_RE.sub("", neutralise(cell))
                    if isinstance(cell, str)
                    else cell
                    for cell in row
                ]
            )
        for line in page.iter_rows(min_row=2):
            for cell in line:
                if isinstance(cell.value, Decimal):
                    cell.number_format = "#,##0.00"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
