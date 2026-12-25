"""Who may see the private details (door code, wifi). One small rule, tested on its own."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class Access:
    allowed: bool
    reason: str  # plain words for the host


def private_access(booking: Mapping | None, property_id: int, today: date) -> Access:
    """Private details are for a linked, active stay of the same property, from the day before
    check-in to the check-out day, both included."""
    if booking is None:
        return Access(False, "No booking is linked to this conversation.")
    if booking["property_id"] != property_id:
        return Access(False, "The linked booking belongs to another property.")
    if booking["kind"] != "stay":
        return Access(False, "The linked booking is not confirmed as a stay.")
    if booking["status"] != "active":
        return Access(False, f"The linked booking is {booking['status']}.")
    opens = date.fromisoformat(booking["check_in"]) - timedelta(days=1)
    closes = date.fromisoformat(booking["check_out"])
    if today < opens:
        return Access(False, f"Too early: the details open on {opens.isoformat()}.")
    if today > closes:
        return Access(False, f"Too late: the stay ended on {closes.isoformat()}.")
    return Access(True, f"Open until the check-out day, {closes.isoformat()}.")
