"""What a responder gets and what it gives back. Responders never touch the database."""

from dataclasses import dataclass, field
from typing import Protocol

LANGUAGES = ("sq", "it", "en")


@dataclass(frozen=True)
class Turn:
    role: str  # "user" (the guest) or "assistant" (the host side)
    text: str


@dataclass(frozen=True)
class BookingFacts:
    guest_name: str | None
    check_in: str
    check_out: str


@dataclass(frozen=True)
class ReplyContext:
    property_name: str
    guide: str
    booking: BookingFacts | None
    # None when the guest may not have them. The decision is made before this object exists.
    private_info: str | None
    history: list[Turn] = field(default_factory=list)


@dataclass(frozen=True)
class Reply:
    language: str
    reply: str  # empty when there is nothing to say to the guest
    needs_host: bool
    reason: str
    author: str  # "claude" or "offline"


class Responder(Protocol):
    author: str

    def respond(self, context: ReplyContext) -> Reply: ...


def failure(author: str, reason: str) -> Reply:
    """No text for the guest, only a flag for the host."""
    return Reply(language="en", reply="", needs_host=True, reason=reason, author=author)
