"""Checking what the host typed. Each function returns clean values or raises FormError with a
plain message that names the field."""

import re
from datetime import date
from decimal import Decimal

from .. import money

CERTIFICATIONS = {
    "none": "No certificate",
    "accommodation": "Certified accommodation structure",
    "agritourism": "Certified agritourism",
}
TAX_MODES = {"individual": "Individual (no business)", "business": "Business (has a NIPT)"}
EXTRA_KINDS = {
    "restaurant": "Restaurant",
    "drinks": "Drinks",
    "sunbed": "Sunbed",
    "minibar": "Minibar",
    "parking": "Parking",
    "transfer": "Transfer",
    "laundry": "Laundry",
    "late_checkout": "Late check-out",
    "spa": "Spa",
    "other": "Other",
}
CURRENCIES = ("ALL", "EUR")
SOURCES = {"airbnb": "Airbnb", "booking": "Booking.com", "manual": "Added by hand"}

MAX_NIGHTS = 366
_NIPT = re.compile(r"[A-Z][0-9]{8}[A-Z]")


class FormError(ValueError):
    pass


def text(value: str, label: str, *, required: bool = False, limit: int = 200) -> str:
    value = " ".join(value.split()) if limit <= 200 else value.strip()
    if required and not value:
        raise FormError(f"{label} is needed.")
    if len(value) > limit:
        raise FormError(f"{label} is too long (at most {limit} characters).")
    return value


def day(value: str, label: str) -> date:
    try:
        parsed = date.fromisoformat(value.strip())
    except ValueError:
        raise FormError(f"{label}: type a date like 2027-03-31.") from None
    if not 2000 <= parsed.year <= 2100:
        raise FormError(f"{label}: the year looks wrong.")
    return parsed


def stay_dates(check_in: str, check_out: str) -> tuple[date, date]:
    start, end = day(check_in, "Check-in"), day(check_out, "Check-out")
    if end <= start:
        raise FormError("Check-out must be after check-in.")
    if (end - start).days > MAX_NIGHTS:
        raise FormError("A stay can be at most 366 nights. Check the dates.")
    return start, end


def host(name: str, tax_mode: str, nipt: str, vat_registered: bool) -> dict:
    name = text(name, "Name", required=True, limit=120)
    if tax_mode not in TAX_MODES:
        raise FormError("Choose individual or business.")
    if tax_mode == "individual":
        if vat_registered:
            raise FormError("An individual cannot be registered for VAT. Choose business.")
        return {"name": name, "tax_mode": tax_mode, "nipt": None, "vat_registered": 0}
    nipt = nipt.strip().upper()
    if not _NIPT.fullmatch(nipt):
        raise FormError("A business needs a NIPT: a letter, 8 digits and a letter.")
    return {"name": name, "tax_mode": tax_mode, "nipt": nipt, "vat_registered": int(vat_registered)}


def property_(name: str, certification: str, guide: str, private_info: str) -> dict:
    if certification not in CERTIFICATIONS:
        raise FormError("Choose a certificate option.")
    return {
        "name": text(name, "Property name", required=True, limit=120),
        "certification": certification,
        "guide": text(guide, "Guest guide", limit=5000),
        "private_info": text(private_info, "Private details", limit=2000),
    }


def plain_amount(cents: int | None) -> str:
    return "" if cents is None else f"{Decimal(cents) / 100:.2f}"


def amount(value: str, label: str) -> int:
    try:
        return money.parse_cents(value)
    except ValueError:
        raise FormError(f"{label}: type an amount like 120 or 120.50.") from None


def booking_money(
    currency: str,
    room_total: str,
    commission: str,
    rate: str,
    paid_on: str,
    guest_name: str,
    notes: str,
) -> dict:
    if currency not in CURRENCIES:
        raise FormError("Choose ALL or EUR.")
    cleaned = {
        "guest_name": text(guest_name, "Guest name", limit=120) or None,
        "currency": currency,
        "room_total_cents": amount(room_total, "Room total") if room_total.strip() else None,
        "commission_cents": amount(commission, "Commission") if commission.strip() else 0,
        "rate_to_all": None,
        "paid_on": day(paid_on, "Paid on").isoformat() if paid_on.strip() else None,
        "notes": text(notes, "Notes", limit=2000),
    }
    if currency == "EUR" and rate.strip():
        try:
            cleaned["rate_to_all"] = money.parse_rate(rate)
        except ValueError:
            raise FormError(
                "Exchange rate: type how many lek one euro is worth, like 96.5."
            ) from None
    if (cleaned["room_total_cents"] or 0) < cleaned["commission_cents"]:
        raise FormError("The commission is more than the room total. Check both amounts.")
    return cleaned


def extra_item(
    kind: str,
    description: str,
    quantity: str,
    unit_price: str,
    service_date: str,
    check_in: str,
    check_out: str,
) -> dict:
    if kind not in EXTRA_KINDS:
        raise FormError("Choose what kind of extra it is.")
    try:
        count = int(quantity.strip())
    except ValueError:
        count = 0
    if not 1 <= count <= 1000:
        raise FormError("Quantity: type a whole number from 1 to 1000.")
    when = day(service_date, "Date")
    if not date.fromisoformat(check_in) <= when <= date.fromisoformat(check_out):
        raise FormError("The date of an extra must be inside the stay (check-out day included).")
    return {
        "kind": kind,
        "description": text(description, "Description", required=True, limit=120),
        "quantity": count,
        "unit_price_cents": amount(unit_price, "Price of one"),
        "service_date": when.isoformat(),
    }
