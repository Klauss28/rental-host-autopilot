"""Properties, feeds, bookings and extras."""

import secrets
import sqlite3
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from .. import config
from ..calendar import clashes, sync, urlcheck, validate
from ..calendar.sync import LOCKED_INVOICE_STATES, transaction
from ..db import get_db
from .render import page

router = APIRouter()

UPLOAD_LIMIT = 2 * 1024 * 1024
SOURCES = ("airbnb", "booking")

# A message that survives one redirect. Kept here, not in the address, so nobody can make the
# dashboard show a text of their choosing by sending a link.
_FLASH: dict[str, tuple[str, str]] = {}


def _redirect(path: str, notice: str | None = None, error: str | None = None) -> RedirectResponse:
    if notice or error:
        token = secrets.token_urlsafe(9)
        if len(_FLASH) > 50:
            _FLASH.pop(next(iter(_FLASH)))
        _FLASH[token] = ("error", error) if error else ("notice", notice or "")
        path += ("&" if "?" in path else "?") + "msg=" + token
    return RedirectResponse(path, status_code=303)


def _flash(request: Request) -> dict[str, str]:
    kind_text = _FLASH.pop(request.query_params.get("msg", ""), None)
    return {kind_text[0]: kind_text[1]} if kind_text else {}


def _int(value: str) -> int | None:
    return int(value) if value.strip().isdigit() and len(value.strip()) < 10 else None


# ---------------------------------------------------------------- hosts and properties


class HostForm(BaseModel):
    name: str = ""
    tax_mode: str = "individual"
    nipt: str = ""
    vat_registered: str = ""


class PropertyForm(BaseModel):
    host_id: str = ""
    name: str = ""
    certification: str = "none"
    guide: str = ""
    private_info: str = ""


class AddressForm(BaseModel):
    url: str = ""


def _hosts(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM hosts ORDER BY name").fetchall()


def _properties_page(
    request: Request,
    db: sqlite3.Connection,
    *,
    host_values: dict | None = None,
    property_values: dict | None = None,
    error: str | None = None,
    status_code: int = 200,
):
    properties = []
    for row in db.execute(
        """SELECT p.*, h.name AS host_name FROM properties p
           JOIN hosts h ON h.id = p.host_id ORDER BY h.name, p.name"""
    ):
        feeds = {
            f["source"]: f
            for f in db.execute("SELECT * FROM feeds WHERE property_id = ?", (row["id"],))
        }
        waiting = db.execute(
            """SELECT COUNT(*) FROM bookings WHERE property_id = ? AND status = 'active'
               AND kind = 'unconfirmed'""",
            (row["id"],),
        ).fetchone()[0]
        properties.append({"row": row, "feeds": feeds, "waiting": waiting})
    context = {
        "hosts": _hosts(db),
        "properties": properties,
        "host_values": host_values or {"tax_mode": "individual"},
        "property_values": property_values or {"certification": "none"},
        "tax_modes": validate.TAX_MODES,
        "certifications": validate.CERTIFICATIONS,
        "sources": validate.SOURCES,
        "mask": urlcheck.mask_feed_url,
    }
    if error:
        context["error"] = error
    else:
        context.update(_flash(request))
    return page(request, "calendar/properties.html", status_code=status_code, **context)


@router.get("/properties")
def properties(request: Request, db: sqlite3.Connection = Depends(get_db)):
    return _properties_page(request, db)


@router.post("/hosts")
def add_host(
    request: Request, form: Annotated[HostForm, Form()], db: sqlite3.Connection = Depends(get_db)
):
    try:
        values = validate.host(form.name, form.tax_mode, form.nipt, bool(form.vat_registered))
    except validate.FormError as exc:
        return _properties_page(
            request, db, host_values=form.model_dump(), error=str(exc), status_code=422
        )
    with db:
        db.execute(
            "INSERT INTO hosts (name, tax_mode, nipt, vat_registered) VALUES (?, ?, ?, ?)",
            (values["name"], values["tax_mode"], values["nipt"], values["vat_registered"]),
        )
    return _redirect("/properties", notice=f"Host {values['name']} added.")


def _host_or_404(db: sqlite3.Connection, host_id: int) -> sqlite3.Row:
    row = db.execute("SELECT * FROM hosts WHERE id = ?", (host_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such host.")
    return row


def _host_page(request, db, host_id, *, values=None, error=None, status_code=200):
    row = _host_or_404(db, host_id)
    context = {
        "host": row,
        "values": values
        or {
            "name": row["name"],
            "tax_mode": row["tax_mode"],
            "nipt": row["nipt"] or "",
            "vat_registered": "1" if row["vat_registered"] else "",
        },
        "tax_modes": validate.TAX_MODES,
    }
    if error:
        context["error"] = error
    else:
        context.update(_flash(request))
    return page(request, "calendar/host.html", status_code=status_code, **context)


@router.get("/hosts/{host_id}")
def host_page(host_id: int, request: Request, db: sqlite3.Connection = Depends(get_db)):
    return _host_page(request, db, host_id)


@router.post("/hosts/{host_id}")
def edit_host(
    host_id: int,
    request: Request,
    form: Annotated[HostForm, Form()],
    db: sqlite3.Connection = Depends(get_db),
):
    old = _host_or_404(db, host_id)
    try:
        values = validate.host(form.name, form.tax_mode, form.nipt, bool(form.vat_registered))
    except validate.FormError as exc:
        return _host_page(
            request, db, host_id, values=form.model_dump(), error=str(exc), status_code=422
        )
    with db:
        db.execute(
            "UPDATE hosts SET name = ?, tax_mode = ?, nipt = ?, vat_registered = ? WHERE id = ?",
            (values["name"], values["tax_mode"], values["nipt"], values["vat_registered"], host_id),
        )
    message = "Host saved."
    if (old["tax_mode"], old["vat_registered"]) != (values["tax_mode"], values["vat_registered"]):
        used = db.execute(
            """SELECT
                 (SELECT COUNT(*) FROM invoices i JOIN bookings b ON b.id = i.booking_id
                    JOIN properties p ON p.id = b.property_id WHERE p.host_id = ?),
                 (SELECT COUNT(*) FROM bookings b JOIN properties p ON p.id = b.property_id
                    WHERE p.host_id = ? AND b.kind = 'stay' AND b.room_total_cents IS NOT NULL)""",
            (host_id, host_id),
        ).fetchone()
        if used[0] or used[1]:
            message += (
                " Existing invoices stay as they are and must be checked. The income sheet"
                " now follows the new kind of host for every year."
            )
    return _redirect(f"/hosts/{host_id}", notice=message)


def _host_exists(db: sqlite3.Connection, host_id: int | None) -> bool:
    return (
        host_id is not None
        and db.execute("SELECT 1 FROM hosts WHERE id = ?", (host_id,)).fetchone() is not None
    )


@router.post("/properties")
def add_property(
    request: Request,
    form: Annotated[PropertyForm, Form()],
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        host_id = _int(form.host_id)
        if not _host_exists(db, host_id):
            raise validate.FormError(
                "Choose the host this property belongs to. Add the host first if needed."
            )
        values = validate.property_(form.name, form.certification, form.guide, form.private_info)
    except validate.FormError as exc:
        return _properties_page(
            request, db, property_values=form.model_dump(), error=str(exc), status_code=422
        )
    with db:
        cursor = db.execute(
            """INSERT INTO properties (host_id, name, certification, guide, private_info)
               VALUES (?, ?, ?, ?, ?)""",
            (
                host_id,
                values["name"],
                values["certification"],
                values["guide"],
                values["private_info"],
            ),
        )
    return _redirect(
        f"/properties/{cursor.lastrowid}", notice="Property added. Now add its calendars."
    )


def _property_or_404(db: sqlite3.Connection, property_id: int) -> sqlite3.Row:
    row = db.execute(
        """SELECT p.*, h.name AS host_name FROM properties p JOIN hosts h ON h.id = p.host_id
           WHERE p.id = ?""",
        (property_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such property.")
    return row


def _property_page(
    request: Request,
    db: sqlite3.Connection,
    property_id: int,
    *,
    values: dict | None = None,
    typed_address: tuple[str, str] | None = None,
    error: str | None = None,
    status_code: int = 200,
):
    row = _property_or_404(db, property_id)
    feeds = {
        f["source"]: f
        for f in db.execute("SELECT * FROM feeds WHERE property_id = ?", (property_id,))
    }
    context = {
        "property": row,
        "values": values
        or {
            "name": row["name"],
            "certification": row["certification"],
            "guide": row["guide"],
            "private_info": row["private_info"],
        },
        "feeds": feeds,
        "typed_address": typed_address,
        "certifications": validate.CERTIFICATIONS,
        "sources": {key: validate.SOURCES[key] for key in SOURCES},
        "mask": urlcheck.mask_feed_url,
    }
    if error:
        context["error"] = error
    else:
        context.update(_flash(request))
    return page(request, "calendar/property.html", status_code=status_code, **context)


@router.get("/properties/{property_id}")
def property_page(property_id: int, request: Request, db: sqlite3.Connection = Depends(get_db)):
    return _property_page(request, db, property_id)


@router.post("/properties/{property_id}")
def edit_property(
    property_id: int,
    request: Request,
    form: Annotated[PropertyForm, Form()],
    db: sqlite3.Connection = Depends(get_db),
):
    _property_or_404(db, property_id)
    try:
        values = validate.property_(form.name, form.certification, form.guide, form.private_info)
    except validate.FormError as exc:
        return _property_page(
            request, db, property_id, values=form.model_dump(), error=str(exc), status_code=422
        )
    with db:
        db.execute(
            """UPDATE properties SET name = ?, certification = ?, guide = ?, private_info = ?
               WHERE id = ?""",
            (
                values["name"],
                values["certification"],
                values["guide"],
                values["private_info"],
                property_id,
            ),
        )
    return _redirect(f"/properties/{property_id}", notice="Property saved.")


def _source_or_404(source: str) -> str:
    if source not in SOURCES:
        raise HTTPException(404, "No such calendar source.")
    return source


@router.post("/properties/{property_id}/feeds/{source}")
def set_feed_address(
    property_id: int,
    source: str,
    request: Request,
    form: Annotated[AddressForm, Form()],
    db: sqlite3.Connection = Depends(get_db),
):
    _property_or_404(db, property_id)
    _source_or_404(source)
    try:
        url = urlcheck.check_feed_url(form.url, source)
    except urlcheck.FeedAddressError as exc:
        return _property_page(
            request,
            db,
            property_id,
            typed_address=(source, form.url),
            error=str(exc),
            status_code=422,
        )
    with db:
        db.execute(
            """INSERT INTO feeds (property_id, source, url) VALUES (?, ?, ?)
               ON CONFLICT (property_id, source) DO UPDATE SET url = excluded.url,
               last_error = NULL""",
            (property_id, source, url),
        )
    return _redirect(f"/properties/{property_id}", notice="Calendar address saved. Press Sync now.")


@router.post("/properties/{property_id}/feeds/{source}/remove")
def remove_feed_address(property_id: int, source: str, db: sqlite3.Connection = Depends(get_db)):
    _property_or_404(db, property_id)
    _source_or_404(source)
    with db:
        db.execute("DELETE FROM feeds WHERE property_id = ? AND source = ?", (property_id, source))
    return _redirect(
        f"/properties/{property_id}", notice="Calendar address removed. Bookings were kept."
    )


@router.post("/properties/{property_id}/feeds/{source}/sync")
def sync_now(property_id: int, source: str, db: sqlite3.Connection = Depends(get_db)):
    _property_or_404(db, property_id)
    _source_or_404(source)
    result = sync.sync_feed(db, property_id, source)
    target = f"/properties/{property_id}"
    if result.ok:
        return _redirect(target, notice=result.message)
    return _redirect(target, error=result.message)


@router.post("/properties/{property_id}/upload")
def upload_calendar(
    property_id: int,
    request: Request,
    source: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
    db: sqlite3.Connection = Depends(get_db),
):
    _property_or_404(db, property_id)

    def refuse(message: str):
        return _property_page(request, db, property_id, error=message, status_code=422)

    if source not in SOURCES:
        return refuse("Choose which calendar this file comes from: Airbnb or Booking.com.")
    if file is None or not file.filename:
        return refuse("Choose an .ics file to upload.")
    data = file.file.read(UPLOAD_LIMIT + 1)
    if len(data) > UPLOAD_LIMIT:
        return refuse("The file is too large (the limit is 2 MB). Is it really a calendar?")
    result = sync.import_calendar(db, property_id, source, data, record=False)
    if not result.ok:
        return refuse(result.message)
    return _redirect(f"/properties/{property_id}", notice=result.message)


# ---------------------------------------------------------------- bookings

STATES = {
    "": "All",
    "confirm": "To confirm (stay or block?)",
    "missing": "Gone from the calendar",
    "unpriced": "Stays without a price",
    "clashes": "Clashes (double bookings)",
    "cancelled": "Cancelled",
}
WHEN = {"upcoming": "Current and coming", "past": "Past", "all": "All dates"}
KIND_NAMES = {"stay": "stay", "block": "block", "unconfirmed": "to confirm"}


def _label(row: sqlite3.Row | dict) -> tuple[str, str]:
    if row["status"] == "cancelled":
        return "cancelled", ""
    if row["status"] == "missing":
        return "gone from the calendar", "bad"
    if row["kind"] == "unconfirmed":
        return "to confirm", "warn"
    if row["kind"] == "block":
        return "block", ""
    return "stay", "good"


def _nights(row: sqlite3.Row | dict) -> int:
    return (date.fromisoformat(row["check_out"]) - date.fromisoformat(row["check_in"])).days


@router.get("/bookings")
def bookings(request: Request, db: sqlite3.Connection = Depends(get_db)):
    params = request.query_params
    property_id = _int(params.get("property", ""))
    state = params.get("state", "")
    state = state if state in STATES else ""
    when = params.get("when", "upcoming")
    when = when if when in WHEN else "upcoming"

    where, args = [], []
    if property_id is not None:
        where.append("b.property_id = ?")
        args.append(property_id)
    today = config.today().isoformat()
    if when == "upcoming":
        where.append("b.check_out >= ?")
        args.append(today)
    elif when == "past":
        where.append("b.check_out < ?")
        args.append(today)
    where.append(
        {
            "confirm": "b.kind = 'unconfirmed' AND b.status = 'active'",
            "missing": "b.status = 'missing'",
            "unpriced": "b.kind = 'stay' AND b.status = 'active' AND b.room_total_cents IS NULL",
            "cancelled": "b.status = 'cancelled'",
        }.get(state, "1 = 1")
    )
    clash_map = clashes.find_clashes(db)
    rows = []
    for row in db.execute(
        f"""SELECT b.*, p.name AS property_name, i.status AS invoice_status
            FROM bookings b JOIN properties p ON p.id = b.property_id
            LEFT JOIN invoices i ON i.booking_id = b.id
            WHERE {" AND ".join(where)} ORDER BY b.check_in, b.id""",  # noqa: S608
        args,
    ):
        if state == "clashes" and row["id"] not in clash_map:
            continue
        text, css = _label(row)
        rows.append(
            {
                "row": row,
                "nights": _nights(row),
                "label": text,
                "css": css,
                "clash": row["id"] in clash_map,
            }
        )
    return page(
        request,
        "calendar/bookings.html",
        rows=rows,
        properties=db.execute("SELECT id, name FROM properties ORDER BY name").fetchall(),
        states=STATES,
        whens=WHEN,
        chosen={"property": property_id, "state": state, "when": when},
        sources=validate.SOURCES,
        **_flash(request),
    )


class BookingForm(BaseModel):
    property_id: str = ""
    check_in: str = ""
    check_out: str = ""
    guest_name: str = ""
    currency: str = "EUR"
    room_total: str = ""
    commission: str = ""
    rate_to_all: str = ""
    paid_on: str = ""
    notes: str = ""
    confirm_invoice: str = ""


class ExtraForm(BaseModel):
    kind: str = "other"
    description: str = ""
    quantity: str = "1"
    unit_price: str = ""
    service_date: str = ""
    confirm_invoice: str = ""


def _booking_values(row: sqlite3.Row) -> dict:
    return {
        "check_in": row["check_in"],
        "check_out": row["check_out"],
        "guest_name": row["guest_name"] or "",
        "currency": row["currency"],
        "room_total": validate.plain_amount(row["room_total_cents"]),
        "commission": validate.plain_amount(row["commission_cents"]),
        "rate_to_all": row["rate_to_all"] or "",
        "paid_on": row["paid_on"] or "",
        "notes": row["notes"],
    }


def _clean_booking(form: BookingForm) -> dict:
    return validate.booking_money(
        form.currency,
        form.room_total,
        form.commission,
        form.rate_to_all,
        form.paid_on,
        form.guest_name,
        form.notes,
    )


@router.get("/bookings/new")
def new_booking_page(request: Request, db: sqlite3.Connection = Depends(get_db)):
    values = {"currency": "EUR", "property_id": request.query_params.get("property", "")}
    return _new_booking_page(request, db, values)


def _new_booking_page(request, db, values, error=None, status_code=200):
    context = {
        "values": values,
        "properties": db.execute("SELECT id, name FROM properties ORDER BY name").fetchall(),
        "currencies": validate.CURRENCIES,
    }
    if error:
        context["error"] = error
    return page(request, "calendar/booking_new.html", status_code=status_code, **context)


@router.post("/bookings/new")
def add_booking(
    request: Request, form: Annotated[BookingForm, Form()], db: sqlite3.Connection = Depends(get_db)
):
    try:
        property_id = _int(form.property_id)
        if (
            property_id is None
            or not db.execute("SELECT 1 FROM properties WHERE id = ?", (property_id,)).fetchone()
        ):
            raise validate.FormError(
                "Choose the property. Add it under Properties first if needed."
            )
        start, end = validate.stay_dates(form.check_in, form.check_out)
        values = _clean_booking(form)
    except validate.FormError as exc:
        return _new_booking_page(request, db, form.model_dump(), str(exc), 422)
    uid = "manual-" + secrets.token_hex(8)
    with db:
        cursor = db.execute(
            """INSERT INTO bookings (property_id, source, uid, check_in, check_out, kind,
               guest_name,
               currency, room_total_cents, commission_cents, rate_to_all, paid_on, notes)
               VALUES (?, 'manual', ?, ?, ?, 'stay', ?, ?, ?, ?, ?, ?, ?)""",
            (
                property_id,
                uid,
                start.isoformat(),
                end.isoformat(),
                values["guest_name"],
                values["currency"],
                values["room_total_cents"],
                values["commission_cents"],
                values["rate_to_all"],
                values["paid_on"],
                values["notes"],
            ),
        )
    return _redirect(f"/bookings/{cursor.lastrowid}", notice="Booking added.")


class InvoiceLocked(Exception):
    def __init__(self, state: str):
        self.state = state


def _check_invoice(
    db: sqlite3.Connection, booking_id: int, confirm: str, needed: bool = True
) -> str | None:
    """Call inside the transaction that writes. Raises unless the host ticked the box."""
    row = db.execute("SELECT status FROM invoices WHERE booking_id = ?", (booking_id,)).fetchone()
    state = row["status"] if row else None
    if needed and state in LOCKED_INVOICE_STATES and confirm != "yes":
        raise InvoiceLocked(state)
    return state


def _refusal(state: str) -> str:
    return (
        f"Nothing was changed. This booking already has an invoice ({state}). "
        "Tick the box to say that you know, and that you will correct the invoice "
        "with the provider or your accountant."
    )


def _after(state: str | None) -> str:
    if state in LOCKED_INVOICE_STATES:
        return " Correct the invoice with the provider or your accountant."
    if state in ("draft", "failed"):
        return " The invoice draft must be rebuilt."
    return ""


def _booking_or_404(db: sqlite3.Connection, booking_id: int) -> sqlite3.Row:
    row = db.execute(
        """SELECT b.*, p.name AS property_name, i.status AS invoice_status
           FROM bookings b JOIN properties p ON p.id = b.property_id
           LEFT JOIN invoices i ON i.booking_id = b.id WHERE b.id = ?""",
        (booking_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such booking.")
    return row


def _booking_page(
    request: Request,
    db: sqlite3.Connection,
    booking_id: int,
    *,
    values: dict | None = None,
    extra_values: dict | None = None,
    error: str | None = None,
    status_code: int = 200,
):
    row = _booking_or_404(db, booking_id)
    others = clashes.find_clashes(db, row["property_id"]).get(booking_id, set())
    clash_rows = [_booking_or_404(db, other) for other in sorted(others)]
    extras = db.execute(
        "SELECT * FROM extras WHERE booking_id = ? ORDER BY service_date, id", (booking_id,)
    ).fetchall()
    text, css = _label(row)
    context = {
        "b": row,
        "label": text,
        "css": css,
        "nights": _nights(row),
        "values": values or _booking_values(row),
        "extra_values": extra_values
        or {"kind": "other", "quantity": "1", "service_date": row["check_in"]},
        "extras": extras,
        "clash_rows": clash_rows,
        "currencies": validate.CURRENCIES,
        "extra_kinds": validate.EXTRA_KINDS,
        "sources": validate.SOURCES,
        "editable_dates": row["source"] == "manual",
        "locked": row["invoice_status"] if row["invoice_status"] in LOCKED_INVOICE_STATES else None,
    }
    if error:
        context["error"] = error
    else:
        context.update(_flash(request))
    return page(request, "calendar/booking.html", status_code=status_code, **context)


@router.get("/bookings/{booking_id}")
def booking_page(booking_id: int, request: Request, db: sqlite3.Connection = Depends(get_db)):
    return _booking_page(request, db, booking_id)


@router.post("/bookings/{booking_id}")
def edit_booking(
    booking_id: int,
    request: Request,
    form: Annotated[BookingForm, Form()],
    db: sqlite3.Connection = Depends(get_db),
):
    row = _booking_or_404(db, booking_id)
    try:
        values = _clean_booking(form)
        check_in, check_out = row["check_in"], row["check_out"]
        if row["source"] == "manual":
            start, end = validate.stay_dates(form.check_in, form.check_out)
            check_in, check_out = start.isoformat(), end.isoformat()
            outside = db.execute(
                """SELECT 1 FROM extras WHERE booking_id = ?
                   AND (service_date < ? OR service_date > ?)""",
                (booking_id, check_in, check_out),
            ).fetchone()
            if outside:
                raise validate.FormError(
                    "An extra of this booking would fall outside the new dates."
                )
    except validate.FormError as exc:
        typed = form.model_dump() | {
            "check_in": form.check_in or row["check_in"],
            "check_out": form.check_out or row["check_out"],
        }
        return _booking_page(request, db, booking_id, values=typed, error=str(exc), status_code=422)
    try:
        with transaction(db):
            current = db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
            changes_invoice = (
                current["currency"],
                current["room_total_cents"],
                current["rate_to_all"],
                current["check_in"],
                current["check_out"],
            ) != (
                values["currency"],
                values["room_total_cents"],
                values["rate_to_all"],
                check_in,
                check_out,
            )
            state = _check_invoice(db, booking_id, form.confirm_invoice, changes_invoice)
            _save_booking(db, booking_id, check_in, check_out, values)
    except InvoiceLocked as locked:
        return _booking_page(
            request,
            db,
            booking_id,
            values=form.model_dump() | {"check_in": check_in, "check_out": check_out},
            error=_refusal(locked.state),
            status_code=409,
        )
    return _redirect(
        f"/bookings/{booking_id}",
        notice="Booking saved." + (_after(state) if changes_invoice else ""),
    )


def _save_booking(db, booking_id, check_in, check_out, values) -> None:
    db.execute(
        """UPDATE bookings SET check_in = ?, check_out = ?, guest_name = ?, currency = ?,
           room_total_cents = ?, commission_cents = ?, rate_to_all = ?, paid_on = ?, notes = ?
           WHERE id = ?""",
        (
            check_in,
            check_out,
            values["guest_name"],
            values["currency"],
            values["room_total_cents"],
            values["commission_cents"],
            values["rate_to_all"],
            values["paid_on"],
            values["notes"],
            booking_id,
        ),
    )


@router.post("/bookings/{booking_id}/kind")
def set_kind(
    booking_id: int,
    request: Request,
    kind: Annotated[str, Form()] = "",
    confirm_invoice: Annotated[str, Form()] = "",
    db: sqlite3.Connection = Depends(get_db),
):
    _booking_or_404(db, booking_id)
    if kind not in ("stay", "block"):
        raise HTTPException(422, "Choose stay or block.")
    try:
        with transaction(db):
            state = _check_invoice(db, booking_id, confirm_invoice)
            db.execute("UPDATE bookings SET kind = ? WHERE id = ?", (kind, booking_id))
    except InvoiceLocked as locked:
        return _booking_page(request, db, booking_id, error=_refusal(locked.state), status_code=409)
    note = "Marked as a stay." if kind == "stay" else "Marked as a block (nobody stays)."
    return _redirect(f"/bookings/{booking_id}", notice=note + _after(state))


@router.post("/bookings/{booking_id}/cancel")
def cancel_booking(
    booking_id: int,
    request: Request,
    confirm_invoice: Annotated[str, Form()] = "",
    db: sqlite3.Connection = Depends(get_db),
):
    _booking_or_404(db, booking_id)
    try:
        with transaction(db):
            state = _check_invoice(db, booking_id, confirm_invoice)
            db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
    except InvoiceLocked as locked:
        return _booking_page(request, db, booking_id, error=_refusal(locked.state), status_code=409)
    return _redirect(f"/bookings/{booking_id}", notice="Booking cancelled." + _after(state))


@router.post("/bookings/{booking_id}/restore")
def restore_booking(
    booking_id: int,
    request: Request,
    confirm_invoice: Annotated[str, Form()] = "",
    db: sqlite3.Connection = Depends(get_db),
):
    _booking_or_404(db, booking_id)
    try:
        with transaction(db):
            state = _check_invoice(db, booking_id, confirm_invoice)
            db.execute(
                "UPDATE bookings SET status = 'active' WHERE id = ? AND status != 'active'",
                (booking_id,),
            )
    except InvoiceLocked as locked:
        return _booking_page(request, db, booking_id, error=_refusal(locked.state), status_code=409)
    return _redirect(f"/bookings/{booking_id}", notice="Booking is active again." + _after(state))


@router.post("/bookings/{booking_id}/extras")
def add_extra(
    booking_id: int,
    request: Request,
    form: Annotated[ExtraForm, Form()],
    db: sqlite3.Connection = Depends(get_db),
):
    row = _booking_or_404(db, booking_id)
    try:
        values = validate.extra_item(
            form.kind,
            form.description,
            form.quantity,
            form.unit_price,
            form.service_date,
            row["check_in"],
            row["check_out"],
        )
    except validate.FormError as exc:
        return _booking_page(
            request, db, booking_id, extra_values=form.model_dump(), error=str(exc), status_code=422
        )
    try:
        with transaction(db):
            state = _check_invoice(db, booking_id, form.confirm_invoice)
            _insert_extra(db, booking_id, values)
    except InvoiceLocked as locked:
        return _booking_page(
            request,
            db,
            booking_id,
            extra_values=form.model_dump(),
            error=_refusal(locked.state),
            status_code=409,
        )
    return _redirect(f"/bookings/{booking_id}", notice="Extra added." + _after(state))


def _insert_extra(db, booking_id, values) -> None:
    db.execute(
        """INSERT INTO extras (booking_id, kind, description, quantity, unit_price_cents,
           service_date) VALUES (?, ?, ?, ?, ?, ?)""",
        (
            booking_id,
            values["kind"],
            values["description"],
            values["quantity"],
            values["unit_price_cents"],
            values["service_date"],
        ),
    )


@router.post("/bookings/{booking_id}/extras/{extra_id}/delete")
def delete_extra(
    booking_id: int,
    extra_id: int,
    request: Request,
    confirm_invoice: Annotated[str, Form()] = "",
    db: sqlite3.Connection = Depends(get_db),
):
    _booking_or_404(db, booking_id)
    try:
        with transaction(db):
            state = _check_invoice(db, booking_id, confirm_invoice)
            deleted = db.execute(
                "DELETE FROM extras WHERE id = ? AND booking_id = ?", (extra_id, booking_id)
            ).rowcount
    except InvoiceLocked as locked:
        return _booking_page(request, db, booking_id, error=_refusal(locked.state), status_code=409)
    if not deleted:
        raise HTTPException(404, "No such extra.")
    return _redirect(f"/bookings/{booking_id}", notice="Extra deleted." + _after(state))
