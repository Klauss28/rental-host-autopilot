"""Reading an iCal file into plain events. Nothing here touches the database."""

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from icalendar import Calendar

from .. import config
from .urlcheck import is_airbnb_host

AIRBNB_STAY = "reserved"
AIRBNB_BLOCKS = {"airbnb (not available)", "not available"}

_URL = re.compile(r"https?://[^\s<>\"']+")
_PHONE = re.compile(r"last\s*4\s*digits\)?\s*:?\s*(\d{4})(?!\d)", re.IGNORECASE)


class CalendarError(ValueError):
    """The text is not a calendar this app can read. The message is safe to show."""


@dataclass(frozen=True)
class Event:
    uid: str
    check_in: date
    check_out: date
    kind: str
    reservation_url: str | None = None
    phone_last4: str | None = None


@dataclass
class ParsedCalendar:
    events: list[Event] = field(default_factory=list)
    recurring: int = 0
    cancelled: int = 0
    unusable: int = 0
    duplicates: int = 0
    without_uid: int = 0


def classify(source: str, summary: str) -> str:
    """Stay, block or unconfirmed. Booking uses one summary for both, so it is never a guess."""
    text = " ".join(summary.split()).casefold()
    if source == "airbnb":
        if text == AIRBNB_STAY:
            return "stay"
        if text in AIRBNB_BLOCKS:
            return "block"
    return "unconfirmed"


def _day(value: date | datetime) -> date:
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(config.TIMEZONE)
        return value.date()
    return value


def _end_day(component, start_value: date | datetime) -> date:
    """The check-out day. Without an end, a whole-day event is one day long."""
    end = component.get("DTEND")
    if end is not None:
        return _day(end.dt)
    duration = component.get("DURATION")
    if duration is not None:
        value = start_value + duration.dt
        return _day(value)
    if isinstance(start_value, datetime):
        return _day(start_value)
    return start_value + timedelta(days=1)


def _airbnb_details(description: str) -> tuple[str | None, str | None]:
    link = None
    for candidate in _URL.findall(description):
        candidate = candidate.rstrip(".,;)")
        try:
            parts = urlsplit(candidate)
            ok = (
                parts.scheme == "https"
                and parts.username is None
                and parts.port in (None, 443)
                and "\\" not in candidate
                and is_airbnb_host(parts.hostname or "")
            )
        except ValueError:
            ok = False
        if ok:
            link = candidate
            break
    phone = _PHONE.search(description)
    return link, phone.group(1) if phone else None


def _fallback_uid(start: date, end: date) -> str:
    return "noid-" + hashlib.sha256(f"{start}|{end}".encode()).hexdigest()[:16]


def parse_calendar(data: bytes | str, source: str) -> ParsedCalendar:
    if isinstance(data, str):
        data = data.encode("utf-8", "replace")
    data = data.removeprefix(b"\xef\xbb\xbf")
    try:
        calendar = Calendar.from_ical(data)
    except Exception:  # the parser raises many kinds of error; its text can contain the input
        raise CalendarError("This is not a calendar file (iCal).") from None
    if not isinstance(calendar, Calendar) or calendar.name != "VCALENDAR":
        raise CalendarError("This is not a calendar file (iCal).")

    result = ParsedCalendar()
    found: dict[str, tuple[int, Event]] = {}
    for component in calendar.walk("VEVENT"):
        if component.get("RRULE") is not None or component.get("RDATE") is not None:
            result.recurring += 1
            continue
        if component.get("RECURRENCE-ID") is not None:
            result.recurring += 1
            continue
        if str(component.get("STATUS", "")).upper() == "CANCELLED":
            result.cancelled += 1
            continue
        try:
            start_prop = component.get("DTSTART")
            if start_prop is None:
                raise ValueError("no start")
            start = _day(start_prop.dt)
            end = _end_day(component, start_prop.dt)
            if end <= start:
                raise ValueError("no nights")
            sequence = int(component.get("SEQUENCE", 0))
        except (ValueError, TypeError, AttributeError, OverflowError):
            result.unusable += 1
            continue

        uid = str(component.get("UID", "")).strip()
        if not uid:
            uid = _fallback_uid(start, end)
            result.without_uid += 1
        link, phone = _airbnb_details(str(component.get("DESCRIPTION", "") or ""))
        kind = classify(source, str(component.get("SUMMARY", "")))
        event = Event(uid[:300], start, end, kind, link, phone)
        earlier = found.get(event.uid)
        if earlier is not None:
            result.duplicates += 1
            if sequence < earlier[0]:
                continue
        found[event.uid] = (sequence, event)
    result.events = [event for _, event in found.values()]
    return result
