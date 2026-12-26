"""Invoice drafts: lines, VAT split, storage and the steps before sending.

All amounts are whole cents of a lek. A draft is always calculated from the booking again, so
the page can tell when the booking changed after the draft was made.
"""

import sqlite3
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from .. import config
from ..money import to_all
from . import tax_rules

PAYMENT_TYPES = ("CASH", "CARD", "ACCOUNT", "OTHER")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MAX_DESCRIPTION = 120


class NotInvoiceable(Exception):
    """The booking cannot have a draft. The message is a sentence for the host."""


class InvoiceError(Exception):
    """A step was refused. The message is a sentence for the host."""


@dataclass(frozen=True)
class Line:
    category: str  # 'room' or the kind of the extra
    description: str
    quantity: int
    vat_percent: int
    gross_cents: int
    net_cents: int
    vat_cents: int


@dataclass(frozen=True)
class RateTotal:
    vat_percent: int
    gross_cents: int
    net_cents: int
    vat_cents: int


@dataclass
class Draft:
    booking: sqlite3.Row
    lines: list[Line] = field(default_factory=list)
    free_extras: list[str] = field(default_factory=list)  # price 0, left out of the lines

    @property
    def total_cents(self) -> int:
        return sum(line.gross_cents for line in self.lines)

    def rate_totals(self) -> list[RateTotal]:
        return rate_totals(self.lines)


def rate_totals(lines: list[Line]) -> list[RateTotal]:
    by_rate: dict[int, list[int]] = {}
    for line in lines:
        sums = by_rate.setdefault(line.vat_percent, [0, 0, 0])
        sums[0] += line.gross_cents
        sums[1] += line.net_cents
        sums[2] += line.vat_cents
    return [RateTotal(rate, *by_rate[rate]) for rate in sorted(by_rate)]


def split_gross(gross_cents: int, vat_percent: int) -> tuple[int, int]:
    """Prices include VAT: net = gross / (1 + rate), rounded half up; VAT is what is left."""
    denominator = 100 + vat_percent
    net = (2 * gross_cents * 100 + denominator) // (2 * denominator)
    return net, gross_cents - net


def _line(category: str, description: str, quantity: int, percent: int, gross: int) -> Line:
    net, vat = split_gross(gross, percent)
    return Line(category, description, quantity, percent, gross, net, vat)


def format_nights(first: date, last: date) -> str:
    """The dates of the nights: '31 Dec 2026', '30-31 Dec 2026', '30 Jan - 2 Feb 2027'."""
    if first == last:
        return f"{first.day} {MONTHS[first.month - 1]} {first.year}"
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day}-{last.day} {MONTHS[first.month - 1]} {first.year}"
    if first.year == last.year:
        start = f"{first.day} {MONTHS[first.month - 1]}"
    else:
        start = f"{first.day} {MONTHS[first.month - 1]} {first.year}"
    return f"{start} - {last.day} {MONTHS[last.month - 1]} {last.year}"


def clean_description(text: str, fallback: str) -> str:
    """Make a typed description safe for an invoice line.

    Control and invisible characters go, spaces are collapsed, and a text that could pass for a
    room line gets an "Extra - " in front.
    """
    text = unicodedata.normalize("NFKC", text or "")
    chars = []
    for char in text:
        category = unicodedata.category(char)
        if category == "Cf":
            continue
        chars.append(" " if category[0] in ("C", "Z") else char)
    text = " ".join("".join(chars).split())[:MAX_DESCRIPTION].strip() or fallback
    probe = text.casefold()
    while probe and not probe[0].isalnum():
        probe = probe[1:]
    if probe.startswith("room"):
        text = f"Extra - {text}"
    return text


def _parse_day(text: str, what: str) -> date:
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        raise NotInvoiceable(f"{what} has no valid date.") from None


def _room_lines(row: sqlite3.Row, room_all: int) -> list[Line]:
    check_in = _parse_day(row["check_in"], "The stay")
    check_out = _parse_day(row["check_out"], "The stay")
    nights = [check_in + timedelta(days=i) for i in range((check_out - check_in).days)]
    if not nights:
        raise NotInvoiceable("The stay has no nights.")
    base, extra = divmod(room_all, len(nights))
    registered = bool(row["vat_registered"])
    groups: list[list] = []  # [percent, first night, last night, nights, gross]
    for index, night in enumerate(nights):
        share = base + (1 if index < extra else 0)
        percent = tax_rules.room_rate_percent(row["certification"], night, registered)
        if groups and groups[-1][0] == percent:
            groups[-1][2] = night
            groups[-1][3] += 1
            groups[-1][4] += share
        else:
            groups.append([percent, night, night, 1, share])
    lines = []
    for percent, first, last, count, gross in groups:
        text = f"Room - {count} night" + ("" if count == 1 else "s")
        if len(groups) > 1:
            text += f" ({format_nights(first, last)})"
        lines.append(_line("room", text, count, percent, gross))
    return lines


def _check_booking(row: sqlite3.Row | None) -> sqlite3.Row:
    if row is None:
        raise NotInvoiceable("This booking does not exist.")
    if row["tax_mode"] != "business":
        raise NotInvoiceable(
            f"{row['host_name']} is an individual host. A person without a NIPT files the DIVA "
            "return and issues no fiscal invoice, so there is nothing to draft."
        )
    if not (row["nipt"] or "").strip():
        raise NotInvoiceable("The host has no NIPT. Add it before drafting an invoice.")
    if row["kind"] == "block":
        raise NotInvoiceable("This is a block, not a stay, so it has no invoice.")
    if row["kind"] != "stay":
        raise NotInvoiceable(
            "This booking is not yet confirmed as a stay. Confirm it first, then draft the invoice."
        )
    if row["status"] == "cancelled":
        raise NotInvoiceable("This booking is cancelled, so it has no invoice.")
    if row["status"] != "active":
        raise NotInvoiceable(
            "This booking is gone from the calendar. Decide what happened to it first."
        )
    if row["room_total_cents"] is None:
        raise NotInvoiceable("The stay has no price yet. Add the room price first.")
    if row["room_total_cents"] == 0:
        raise NotInvoiceable(
            "The room price is 0. A fiscal invoice for nothing is not drafted; "
            "enter the real price, or leave this stay without an invoice."
        )
    if row["currency"] == "EUR":
        try:
            usable = Decimal(row["rate_to_all"] or "0") > 0
        except InvalidOperation:
            usable = False
        if not usable:
            raise NotInvoiceable(
                "The price is in EUR and there is no exchange rate. "
                "Type the ALL per 1 EUR rate on the booking first."
            )
    return row


def build_draft(db: sqlite3.Connection, booking_id: int) -> Draft:
    """The invoice lines of a booking as they are right now. Raises NotInvoiceable."""
    row = db.execute(
        """SELECT b.*, p.certification, p.name AS property_name, h.id AS host_id,
                  h.name AS host_name, h.tax_mode, h.nipt, h.vat_registered
           FROM bookings b JOIN properties p ON p.id = b.property_id
           JOIN hosts h ON h.id = p.host_id WHERE b.id = ?""",
        (booking_id,),
    ).fetchone()
    row = _check_booking(row)
    currency, rate = row["currency"], row["rate_to_all"]
    registered = bool(row["vat_registered"])
    lines = _room_lines(row, to_all(row["room_total_cents"], currency, rate))
    free: list[str] = []
    extras = db.execute(
        "SELECT * FROM extras WHERE booking_id = ? ORDER BY service_date, id", (booking_id,)
    ).fetchall()
    for extra in extras:
        label = extra["kind"].replace("_", " ").capitalize()
        description = clean_description(extra["description"], label)
        if extra["unit_price_cents"] == 0:
            free.append(description)
            continue
        day = _parse_day(extra["service_date"], f"The extra '{description}'")
        percent = tax_rules.extra_rate_percent(extra["kind"], row["certification"], day, registered)
        gross = to_all(extra["unit_price_cents"] * extra["quantity"], currency, rate)
        lines.append(_line(extra["kind"], description, extra["quantity"], percent, gross))
    return Draft(row, lines, free)


def _stored_lines(db: sqlite3.Connection, invoice_id: int) -> list[Line]:
    rows = db.execute(
        "SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY position", (invoice_id,)
    ).fetchall()
    return [
        Line(
            r["category"],
            r["description"],
            r["quantity"],
            r["vat_percent"],
            r["gross_cents"],
            r["net_cents"],
            r["vat_cents"],
        )
        for r in rows
    ]


def _write_lines(db: sqlite3.Connection, invoice_id: int, lines: list[Line]) -> None:
    db.execute("DELETE FROM invoice_lines WHERE invoice_id = ?", (invoice_id,))
    db.executemany(
        """INSERT INTO invoice_lines (invoice_id, position, category, description, quantity,
           vat_percent, gross_cents, net_cents, vat_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            (
                invoice_id,
                position,
                line.category,
                line.description,
                line.quantity,
                line.vat_percent,
                line.gross_cents,
                line.net_cents,
                line.vat_cents,
            )
            for position, line in enumerate(lines, start=1)
        ],
    )


def _payment_type(value: str) -> str:
    if value not in PAYMENT_TYPES:
        raise InvoiceError("Choose how the guest paid: cash, card, bank account or other.")
    return value


def create_draft(db: sqlite3.Connection, booking_id: int, payment_type: str) -> int:
    payment_type = _payment_type(payment_type)
    existing = db.execute("SELECT id FROM invoices WHERE booking_id = ?", (booking_id,)).fetchone()
    if existing:
        raise InvoiceError("This booking already has an invoice.")
    try:
        draft = build_draft(db, booking_id)
    except NotInvoiceable as refusal:
        raise InvoiceError(str(refusal)) from None
    try:
        with db:
            cursor = db.execute(
                """INSERT INTO invoices (booking_id, status, doc_id, payment_type, total_cents,
                   created_at) VALUES (?, 'draft', ?, ?, ?, ?)""",
                (
                    booking_id,
                    str(uuid.uuid4()),
                    payment_type,
                    draft.total_cents,
                    config.now().isoformat(timespec="seconds"),
                ),
            )
            invoice_id = int(cursor.lastrowid or 0)
            _write_lines(db, invoice_id, draft.lines)
    except sqlite3.IntegrityError:
        raise InvoiceError("This booking already has an invoice.") from None
    return invoice_id


def get_invoice(db: sqlite3.Connection, invoice_id: int) -> sqlite3.Row | None:
    return db.execute(
        """SELECT i.*, b.check_in, b.check_out, b.guest_name, b.currency, b.room_total_cents,
                  b.rate_to_all, p.name AS property_name, h.name AS host_name, h.nipt,
                  h.vat_registered
           FROM invoices i JOIN bookings b ON b.id = i.booking_id
           JOIN properties p ON p.id = b.property_id JOIN hosts h ON h.id = p.host_id
           WHERE i.id = ?""",
        (invoice_id,),
    ).fetchone()


def stored_lines(db: sqlite3.Connection, invoice_id: int) -> list[Line]:
    return _stored_lines(db, invoice_id)


@dataclass(frozen=True)
class Freshness:
    stale: bool
    reason: str = ""  # why the booking cannot be invoiced any more, when it cannot


def freshness(db: sqlite3.Connection, invoice: sqlite3.Row) -> Freshness:
    """Compare freshly calculated lines with the stored ones."""
    try:
        draft = build_draft(db, invoice["booking_id"])
    except NotInvoiceable as refusal:
        return Freshness(True, str(refusal))
    same = draft.lines == _stored_lines(db, invoice["id"]) and (
        draft.total_cents == invoice["total_cents"]
    )
    return Freshness(not same)


def require_fresh(db: sqlite3.Connection, invoice: sqlite3.Row) -> None:
    check = freshness(db, invoice)
    if check.reason:
        raise InvoiceError(check.reason)
    if check.stale:
        raise InvoiceError(
            "The booking changed after this draft was made. Rebuild the draft from the booking "
            "and check it again."
        )


def load(db: sqlite3.Connection, invoice_id: int) -> sqlite3.Row:
    invoice = get_invoice(db, invoice_id)
    if invoice is None:
        raise InvoiceError("This invoice does not exist.")
    return invoice


def rebuild(db: sqlite3.Connection, invoice_id: int, payment_type: str | None = None) -> None:
    """Calculate the lines again. Allowed while draft, and after a clear refusal by the provider."""
    invoice = load(db, invoice_id)
    if invoice["status"] not in ("draft", "failed"):
        raise InvoiceError("Only a draft, or an invoice the provider refused, can be rebuilt.")
    payment = _payment_type(payment_type or invoice["payment_type"])
    try:
        draft = build_draft(db, invoice["booking_id"])
    except NotInvoiceable as refusal:
        raise InvoiceError(str(refusal)) from None
    with db:
        moved = db.execute(
            """UPDATE invoices SET status = 'draft', payment_type = ?, total_cents = ?,
               approved_at = NULL, sent_at = NULL, error = NULL
               WHERE id = ? AND status IN ('draft', 'failed')""",
            (payment, draft.total_cents, invoice_id),
        )
        if moved.rowcount != 1:
            raise InvoiceError("The invoice changed in the meantime. Reload the page.")
        _write_lines(db, invoice_id, draft.lines)


def approve(db: sqlite3.Connection, invoice_id: int) -> None:
    invoice = load(db, invoice_id)
    if invoice["status"] != "draft":
        raise InvoiceError("Only a draft can be approved.")
    require_fresh(db, invoice)
    with db:
        moved = db.execute(
            "UPDATE invoices SET status = 'approved', approved_at = ? "
            "WHERE id = ? AND status = 'draft'",
            (config.now().isoformat(timespec="seconds"), invoice_id),
        )
    if moved.rowcount != 1:
        raise InvoiceError("The invoice changed in the meantime. Reload the page.")


def back_to_draft(db: sqlite3.Connection, invoice_id: int) -> None:
    """Allowed for an approved invoice that was never sent, and after a clear refusal."""
    invoice = load(db, invoice_id)
    if invoice["status"] not in ("approved", "failed"):
        raise InvoiceError("Only an approved invoice that was never sent can go back to draft.")
    with db:
        moved = db.execute(
            """UPDATE invoices SET status = 'draft', approved_at = NULL, sent_at = NULL,
               error = NULL WHERE id = ? AND status IN ('approved', 'failed')""",
            (invoice_id,),
        )
    if moved.rowcount != 1:
        raise InvoiceError("The invoice changed in the meantime. Reload the page.")


@dataclass(frozen=True)
class Candidate:
    booking: sqlite3.Row
    total_cents: int | None  # None when no draft can be made
    reason: str = ""


def candidates(db: sqlite3.Connection, limit: int = 200) -> tuple[list[Candidate], list[str]]:
    """Business-host bookings without an invoice, each with a draft total or the reason why not.

    The second value lists the individual hosts, whose stays never get an invoice.
    """
    rows = db.execute(
        """SELECT b.*, p.name AS property_name, h.name AS host_name FROM bookings b
           JOIN properties p ON p.id = b.property_id JOIN hosts h ON h.id = p.host_id
           WHERE h.tax_mode = 'business' AND b.kind != 'block' AND b.status != 'cancelled'
             AND NOT EXISTS (SELECT 1 FROM invoices i WHERE i.booking_id = b.id)
           ORDER BY b.check_in DESC, b.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()
    found = []
    for row in rows:
        try:
            found.append(Candidate(row, build_draft(db, row["id"]).total_cents))
        except NotInvoiceable as refusal:
            found.append(Candidate(row, None, str(refusal)))
    individuals = [
        r["name"]
        for r in db.execute("SELECT name FROM hosts WHERE tax_mode = 'individual' ORDER BY name")
    ]
    return found, individuals
