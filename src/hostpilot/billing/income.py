"""The income sheet of one host and one year, in hundredths of a lek.

Only stays that are active count. A stay without a price, or priced in EUR without an exchange
rate, is left out of the totals and listed as missing, so a total is never silently low.
"""

import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from ..money import format_cents, round_half_up, to_all
from . import tax_rules


@dataclass(frozen=True)
class IncomeRow:
    booking_id: int
    property_name: str
    guest: str
    check_in: str
    check_out: str
    day: str  # paid_on, or the check-out day when it is not paid yet
    expected: bool  # True when `day` is the check-out day
    month: str  # YYYY-MM
    gross: int
    commission: int
    net: int
    running_gross: int
    running_net: int
    note: str = ""


@dataclass(frozen=True)
class MonthTotal:
    month: str
    stays: int
    gross: int
    commission: int
    net: int
    running_gross: int
    running_net: int


@dataclass(frozen=True)
class MissingStay:
    booking_id: int
    property_name: str
    guest: str
    check_in: str
    check_out: str
    reason: str


@dataclass
class Sheet:
    host: sqlite3.Row
    year: int
    rows: list[IncomeRow] = field(default_factory=list)
    months: list[MonthTotal] = field(default_factory=list)
    missing: list[MissingStay] = field(default_factory=list)
    gross: int = 0
    commission: int = 0
    net: int = 0

    @property
    def is_individual(self) -> bool:
        return self.host["tax_mode"] == "individual"

    @property
    def diva_estimate(self) -> int:
        """15% of the income after commission. An estimate, never the declared amount."""
        return round_half_up(Decimal(self.net) * tax_rules.DIVA_RATE_PERCENT / 100)

    @property
    def over_declaration_line(self) -> bool:
        return self.net > tax_rules.DIVA_DECLARATION_LINE_CENTS

    @property
    def diva_due(self) -> date:
        return tax_rules.diva_due_date(self.year)

    @property
    def vat_threshold(self) -> int:
        return tax_rules.vat_threshold_cents(self.year)

    @property
    def vat_threshold_reached(self) -> bool:
        return self.gross > self.vat_threshold


def _usable_rate(rate: str | None) -> bool:
    try:
        return Decimal(rate or "0") > 0
    except InvalidOperation:
        return False


def _record_day(paid_on: str | None, check_out: str) -> tuple[date, bool]:
    try:
        if paid_on:
            return date.fromisoformat(paid_on), False
    except ValueError:
        pass
    return date.fromisoformat(check_out), True


SENT_STATES = ("sending", "sent", "unknown")
INVOICE_STATES = ("approved", *SENT_STATES)


def _skipped_reason(booking: sqlite3.Row, invoice: sqlite3.Row | None) -> str | None:
    """None: an active stay, goes on to the normal checks. "": left out quietly."""
    cancelled_or_block = booking["status"] == "cancelled" or booking["kind"] == "block"
    if invoice and invoice["status"] in INVOICE_STATES and cancelled_or_block:
        return (
            f"This {'block' if booking['kind'] == 'block' else 'cancelled booking'} has an "
            f"invoice ({invoice['status']}). Correct it with the provider or your accountant."
        )
    if cancelled_or_block:
        return ""
    if booking["kind"] == "unconfirmed":
        return "Not confirmed as a stay or a block yet. Confirm it, then it can count."
    if booking["status"] == "missing":
        return "Gone from the calendar. Decide what happened to it."
    return None


def _add_missing(sheet: "Sheet", booking: sqlite3.Row, guest: str, reason: str) -> None:
    sheet.missing.append(
        MissingStay(
            booking["id"],
            booking["property_name"],
            guest,
            booking["check_in"],
            booking["check_out"],
            reason,
        )
    )


def hosts(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM hosts ORDER BY name, id").fetchall()


def years_with_data(db: sqlite3.Connection, host_id: int, this_year: int) -> list[int]:
    found = {this_year}
    for row in db.execute(
        """SELECT b.check_out, b.paid_on FROM bookings b JOIN properties p ON p.id = b.property_id
           WHERE p.host_id = ? AND b.kind = 'stay' AND b.status = 'active'""",
        (host_id,),
    ):
        day, _ = _record_day(row["paid_on"], row["check_out"])
        found.add(day.year)
    return sorted(found, reverse=True)


def build_sheet(db: sqlite3.Connection, host_id: int, year: int) -> Sheet:
    host = db.execute("SELECT * FROM hosts WHERE id = ?", (host_id,)).fetchone()
    if host is None:
        raise LookupError("no such host")
    sheet = Sheet(host, year)
    bookings = db.execute(
        """SELECT b.*, p.name AS property_name FROM bookings b
           JOIN properties p ON p.id = b.property_id
           WHERE p.host_id = ?""",
        (host_id,),
    ).fetchall()
    invoice_of = {
        r["booking_id"]: r
        for r in db.execute(
            """SELECT i.booking_id, i.status, i.total_cents FROM invoices i
               JOIN bookings b ON b.id = i.booking_id JOIN properties p ON p.id = b.property_id
               WHERE p.host_id = ?""",
            (host_id,),
        )
    }
    extras: dict[int, list[sqlite3.Row]] = {}
    for extra in db.execute(
        """SELECT e.* FROM extras e JOIN bookings b ON b.id = e.booking_id
           JOIN properties p ON p.id = b.property_id WHERE p.host_id = ?""",
        (host_id,),
    ):
        extras.setdefault(extra["booking_id"], []).append(extra)

    counted = []
    for booking in bookings:
        day, expected = _record_day(booking["paid_on"], booking["check_out"])
        if day.year != year:
            continue
        guest = booking["guest_name"] or ""
        reason = _skipped_reason(booking, invoice_of.get(booking["id"]))
        if reason is not None and reason != "":
            _add_missing(sheet, booking, guest, reason)
            continue
        if reason == "":
            continue
        if booking["room_total_cents"] is None:
            reason = "no price"
        elif booking["currency"] == "EUR" and not _usable_rate(booking["rate_to_all"]):
            reason = "price in EUR and no exchange rate"
        if reason:
            _add_missing(sheet, booking, guest, reason)
            continue
        currency, rate = booking["currency"], booking["rate_to_all"]
        gross = to_all(booking["room_total_cents"], currency, rate)
        for extra in extras.get(booking["id"], []):
            gross += to_all(extra["unit_price_cents"] * extra["quantity"], currency, rate)
        commission = to_all(booking["commission_cents"], currency, rate)
        net = max(gross - commission, 0)
        note = ""
        if commission > gross:
            note = "Commission is higher than the income; counted as 0 net. Check the booking."
        invoice = invoice_of.get(booking["id"])
        if invoice and invoice["status"] in SENT_STATES and invoice["total_cents"] != gross:
            note = (f"{note} " if note else "") + (
                f"The amounts changed after the invoice: this sheet {format_cents(gross)}, "
                f"invoice {format_cents(invoice['total_cents'])}. Correct it with the provider "
                "or your accountant."
            )
        counted.append((day, booking, expected, gross, commission, net, note))

    counted.sort(key=lambda item: (item[0], item[1]["id"]))
    sheet.missing.sort(key=lambda m: (m.check_out, m.booking_id))
    running_gross = running_net = 0
    months: dict[str, list[int]] = {}
    for day, booking, expected, gross, commission, net, note in counted:
        running_gross += gross
        running_net += net
        month = f"{day.year:04d}-{day.month:02d}"
        sheet.rows.append(
            IncomeRow(
                booking["id"],
                booking["property_name"],
                booking["guest_name"] or "",
                booking["check_in"],
                booking["check_out"],
                day.isoformat(),
                expected,
                month,
                gross,
                commission,
                net,
                running_gross,
                running_net,
                note,
            )
        )
        sums = months.setdefault(month, [0, 0, 0, 0])
        sums[0] += 1
        sums[1] += gross
        sums[2] += commission
        sums[3] += net
    gross_so_far = net_so_far = 0
    for month, (stays, gross, commission, net) in months.items():
        gross_so_far += gross
        net_so_far += net
        sheet.months.append(
            MonthTotal(month, stays, gross, commission, net, gross_so_far, net_so_far)
        )
    sheet.gross = gross_so_far
    sheet.commission = sum(m.commission for m in sheet.months)
    sheet.net = net_so_far
    return sheet
