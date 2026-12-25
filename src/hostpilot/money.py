"""Amounts are whole cents (EUR cents or hundredths of a lek), never floats."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MAX_CENTS = 10_000_000_000  # 100 million lek; anything above is a typing mistake


def round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _decimal(text: str) -> Decimal:
    """Accept 1234.56, 1234,56, 1.234,56 and 1,234.56."""
    cleaned = text.strip().replace(" ", "").replace("\u00a0", "")
    if "," in cleaned and "." in cleaned:
        thousands = "," if cleaned.rfind(".") > cleaned.rfind(",") else "."
        cleaned = cleaned.replace(thousands, "")
    cleaned = cleaned.replace(",", ".")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(f"not an amount: {text!r}") from None
    if not value.is_finite():
        raise ValueError(f"not an amount: {text!r}")
    return value


def parse_cents(text: str) -> int:
    """Turn typed text into cents. Refuses negatives and more than 2 decimals."""
    value = _decimal(text)
    cents = value * 100
    if value < 0 or cents != cents.to_integral_value() or cents > MAX_CENTS:
        raise ValueError(f"not an amount: {text!r}")
    return int(cents)


def parse_rate(text: str) -> str:
    """An exchange rate, ALL per 1 EUR, as a plain decimal string."""
    value = _decimal(text)
    if not Decimal(50) <= value <= Decimal(200):
        raise ValueError(f"not a likely ALL per EUR rate: {text!r}")
    return format(value.normalize(), "f")


def to_all(cents: int, currency: str, rate: str | None) -> int:
    """Convert to hundredths of a lek. A EUR amount needs a rate."""
    if currency == "ALL":
        return cents
    if currency != "EUR":
        raise ValueError(f"unknown currency: {currency!r}")
    if not rate:
        raise ValueError("an exchange rate is needed for a EUR amount")
    return round_half_up(Decimal(cents) * Decimal(rate))


def format_cents(cents: int | None, currency: str = "ALL") -> str:
    if cents is None:
        return "-"
    return f"{Decimal(cents) / 100:,.2f} {currency}"
