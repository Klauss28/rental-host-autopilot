"""Bringing a parsed calendar into the bookings table.

Rules: the key is property + source + UID; an import changes dates and the links the calendar
gives, and nothing the host typed or decided; a future booking that left the calendar becomes
"missing" and comes back when it returns; a calendar that is broken or empty changes nothing."""

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date

import httpx

from .. import config
from .fetch import FeedFetchError, fetch_feed
from .ical import CalendarError, Event, ParsedCalendar, parse_calendar

# An invoice in one of these states is already out of the app's hands.
LOCKED_INVOICE_STATES = ("approved", "sending", "sent", "unknown")


@dataclass
class SyncResult:
    ok: bool
    message: str
    created: int = 0
    updated: int = 0
    gone: int = 0
    returned: int = 0
    warnings: list[str] = field(default_factory=list)


@contextmanager
def transaction(db: sqlite3.Connection):
    """All or nothing. Inside a transaction someone else opened, that caller commits."""
    if db.in_transaction:
        yield
        return
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        db.rollback()
        raise
    else:
        db.commit()


def _span(check_in: str, check_out: str) -> str:
    a, b = date.fromisoformat(check_in), date.fromisoformat(check_out)
    return f"{a:%d %b %Y} to {b:%d %b %Y}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _skipped_notes(parsed: ParsedCalendar, *, applied: bool = True) -> list[str]:
    notes = []
    if parsed.recurring:
        notes.append(
            f"{_count(parsed.recurring, 'repeating entry was', 'repeating entries were')} "
            "skipped, because this app does not read repeating entries. Add those dates by hand."
        )
    if parsed.cancelled:
        notes.append(
            f"{_count(parsed.cancelled, 'cancelled entry was', 'cancelled entries were')} "
            + (
                "left out; if it was already here it is now marked as gone from the calendar."
                if applied
                else "left out."
            )
        )
    if parsed.unusable:
        notes.append(
            f"{_count(parsed.unusable, 'entry was', 'entries were')} skipped "
            "because it has no usable dates."
        )
    if parsed.duplicates:
        notes.append(f"{_count(parsed.duplicates, 'repeated entry', 'repeated entries')} merged.")
    if parsed.without_uid:
        notes.append(
            f"{_count(parsed.without_uid, 'entry has', 'entries have')} no ID in the calendar. "
            "It is recognised by its dates, so if its dates change it shows up as a new booking."
        )
    return notes


def record_error(db: sqlite3.Connection, property_id: int, source: str, message: str) -> None:
    with transaction(db):
        db.execute(
            "UPDATE feeds SET last_error = ? WHERE property_id = ? AND source = ?",
            (message, property_id, source),
        )


def import_calendar(
    db: sqlite3.Connection,
    property_id: int,
    source: str,
    data: bytes | str,
    *,
    record: bool = True,
) -> SyncResult:
    """Parse and store. `record` writes the outcome on the feed row (not for an uploaded file)."""
    try:
        parsed = parse_calendar(data, source)
    except CalendarError as exc:
        return _failed(db, property_id, source, str(exc), record)
    if not parsed.events:
        reason = " ".join(
            [
                "The calendar has no bookings in it, so nothing was changed.",
                *_skipped_notes(parsed, applied=False),
            ]
        )
        return _failed(db, property_id, source, reason, record)

    today = config.today().isoformat()
    result = SyncResult(ok=True, message="")
    seen = {event.uid for event in parsed.events}
    frozen: list[str] = []
    vanished: list[str] = []
    changed_kind = 0
    with transaction(db):
        for event in parsed.events:
            row = db.execute(
                "SELECT * FROM bookings WHERE property_id = ? AND source = ? AND uid = ?",
                (property_id, source, event.uid),
            ).fetchone()
            if row is None:
                _insert(db, property_id, source, event)
                result.created += 1
                continue
            returned, dates_changed = _update(db, row, event)
            result.returned += returned
            result.updated += dates_changed
            if dates_changed and _invoice_is_locked(db, row["id"]):
                frozen.append(_span(event.check_in.isoformat(), event.check_out.isoformat()))
            if event.kind != "unconfirmed" and row["kind"] not in ("unconfirmed", event.kind):
                changed_kind += 1
        gone = db.execute(
            """SELECT id, uid, check_in, check_out FROM bookings
               WHERE property_id = ? AND source = ?
               AND status = 'active' AND check_out > ?""",
            (property_id, source, today),
        ).fetchall()
        for row in gone:
            if row["uid"] not in seen:
                db.execute("UPDATE bookings SET status = 'missing' WHERE id = ?", (row["id"],))
                result.gone += 1
                if _invoice_is_locked(db, row["id"]):
                    vanished.append(_span(row["check_in"], row["check_out"]))
        if record:
            db.execute(
                """UPDATE feeds SET last_sync_at = ?, last_error = NULL
                   WHERE property_id = ? AND source = ?""",
                (config.now().isoformat(timespec="seconds"), property_id, source),
            )

    parts = [
        f"{result.created} new, {result.updated} with changed dates, "
        f"{result.gone} gone from the calendar, {result.returned} back in the calendar."
    ]
    result.warnings.extend(_skipped_notes(parsed))
    for span in frozen:
        result.warnings.append(
            f"The dates of a booking changed ({span}) and it already has an invoice that was "
            "approved or sent. The invoice was not changed. Check it with your accountant."
        )
    for span in vanished:
        result.warnings.append(
            f"A booking ({span}) is gone from the calendar and already has an invoice that was "
            "approved or sent. The invoice was not changed. Check whether it was cancelled."
        )
    if changed_kind:
        result.warnings.append(
            f"{_count(changed_kind, 'booking looks', 'bookings look')} different in the calendar "
            "than what is kept here (stay or block). Nothing was changed; please check."
        )
    result.message = " ".join([*parts, *result.warnings])
    return result


def _failed(db, property_id: int, source: str, message: str, record: bool) -> SyncResult:
    if record:
        record_error(db, property_id, source, message)
    return SyncResult(ok=False, message=message)


def _insert(db: sqlite3.Connection, property_id: int, source: str, event: Event) -> None:
    db.execute(
        """INSERT INTO bookings (property_id, source, uid, check_in, check_out, kind,
           reservation_url, phone_last4) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            property_id,
            source,
            event.uid,
            event.check_in.isoformat(),
            event.check_out.isoformat(),
            event.kind,
            event.reservation_url,
            event.phone_last4,
        ),
    )


def _update(db: sqlite3.Connection, row: sqlite3.Row, event: Event) -> tuple[int, int]:
    """Returns (came back, dates changed). Never touches what the host typed or decided."""
    check_in, check_out = event.check_in.isoformat(), event.check_out.isoformat()
    dates_changed = int((row["check_in"], row["check_out"]) != (check_in, check_out))
    returned = int(row["status"] == "missing")
    status = "active" if returned else row["status"]
    db.execute(
        """UPDATE bookings SET check_in = ?, check_out = ?, status = ?,
           reservation_url = COALESCE(?, reservation_url),
           phone_last4 = COALESCE(?, phone_last4) WHERE id = ?""",
        (check_in, check_out, status, event.reservation_url, event.phone_last4, row["id"]),
    )
    return returned, dates_changed


def _invoice_is_locked(db: sqlite3.Connection, booking_id: int) -> bool:
    invoice = db.execute(
        "SELECT status FROM invoices WHERE booking_id = ?", (booking_id,)
    ).fetchone()
    return invoice is not None and invoice["status"] in LOCKED_INVOICE_STATES


def sync_feed(
    db: sqlite3.Connection,
    property_id: int,
    source: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> SyncResult:
    """Fetch the saved address of one feed and import it."""
    feed = db.execute(
        "SELECT url FROM feeds WHERE property_id = ? AND source = ?", (property_id, source)
    ).fetchone()
    if feed is None:
        return SyncResult(ok=False, message="There is no calendar address for this source yet.")
    try:
        data = fetch_feed(feed["url"], source, transport=transport)
    except FeedFetchError as exc:
        record_error(db, property_id, source, str(exc))
        return SyncResult(ok=False, message=str(exc))
    return import_calendar(db, property_id, source, data)
