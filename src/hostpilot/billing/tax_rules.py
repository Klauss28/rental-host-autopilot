"""Every tax rule of the app, in one file and with dates.

The rate belongs to the date of the night or of the service, never to the date of the invoice.
These rules come from secondary sources (see the design document) and an accountant has to
confirm them before real use.
"""

from datetime import date

RATE_CHANGE = date(2027, 1, 1)

# Each list is (valid from, percent). The last entry that starts on or before the day applies.
ROOM_RATES: dict[str, list[tuple[date, int]]] = {
    "accommodation": [(date.min, 6), (RATE_CHANGE, 10)],
    "agritourism": [(date.min, 6)],
    "none": [(date.min, 20), (RATE_CHANGE, 21)],
}
STANDARD_RATES: list[tuple[date, int]] = [(date.min, 20), (RATE_CHANGE, 21)]
RESTAURANT_AGRITOURISM_RATES: list[tuple[date, int]] = [(date.min, 6)]

# Hundredths of a lek.
VAT_THRESHOLDS: list[tuple[int, int]] = [(0, 1_000_000_000), (2027, 500_000_000)]

DIVA_RATE_PERCENT = 15
DIVA_DECLARATION_LINE_CENTS = 5_000_000  # 50,000 lek a year


def _pick(steps: list[tuple[date, int]], day: date) -> int:
    percent = steps[0][1]
    for start, value in steps:
        if day >= start:
            percent = value
    return percent


def room_rate_percent(certification: str, night: date, vat_registered: bool = True) -> int:
    if not vat_registered:
        return 0
    try:
        steps = ROOM_RATES[certification]
    except KeyError:
        raise ValueError(f"unknown certification: {certification!r}") from None
    return _pick(steps, night)


def extra_rate_percent(
    kind: str, certification: str, service_date: date, vat_registered: bool = True
) -> int:
    if not vat_registered:
        return 0
    if certification not in ROOM_RATES:
        raise ValueError(f"unknown certification: {certification!r}")
    if kind == "restaurant" and certification == "agritourism":
        return _pick(RESTAURANT_AGRITOURISM_RATES, service_date)
    return _pick(STANDARD_RATES, service_date)


def vat_threshold_cents(year: int) -> int:
    amount = VAT_THRESHOLDS[0][1]
    for from_year, value in VAT_THRESHOLDS:
        if year >= from_year:
            amount = value
    return amount


def diva_due_date(year: int) -> date:
    """The return for income of `year` is due on 31 March of the next year."""
    return date(year + 1, 3, 31)
