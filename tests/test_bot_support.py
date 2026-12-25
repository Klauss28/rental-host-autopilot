"""Helpers for the bot tests: a fake SDK client that records the request, and test data."""

import json
from types import SimpleNamespace

import httpx2

from hostpilot.bot.models import BookingFacts, ReplyContext, Turn

TODAY = "2026-12-26"
SECRETS = ("0000#", "not-a-real-password", "Door code", "private_details")


def answer_json(**changes) -> str:
    data = {
        "language": "en",
        "reply": "Check-out is by 10:00.",
        "needs_host": False,
        "reason": "",
    }
    return json.dumps(data | changes)


def response(text: str | None = None, stop: str = "end_turn", blocks=None):
    content = blocks if blocks is not None else [SimpleNamespace(type="text", text=text)]
    return SimpleNamespace(stop_reason=stop, content=content)


class FakeClient:
    """Stands in for anthropic.Anthropic. `outcome` is a response, an exception or a function."""

    def __init__(self, outcome=None, hook=None):
        self.calls: list[dict] = []
        self.outcome = outcome if outcome is not None else response(answer_json())
        self.hook = hook
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **request):
        self.calls.append(request)
        if self.hook:
            self.hook()
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    @property
    def request(self) -> dict:
        return self.calls[-1]

    def sent_everything(self) -> str:
        """The whole request as text, for checking what the model could have seen."""
        return json.dumps(self.request, ensure_ascii=False)


def api_error(cls, status: int):
    request = httpx2.Request("POST", "https://api.example.test/v1/messages")
    return cls("boom", response=httpx2.Response(status, request=request), body=None)


def context(
    private: str | None = None, history=None, booking=True, guide="Check-out is by 10:00."
) -> ReplyContext:
    return ReplyContext(
        property_name="Demo flat",
        guide=guide,
        booking=BookingFacts("Demo Anna", "2026-12-25", "2026-12-29") if booking else None,
        private_info=private,
        history=history if history is not None else [Turn("user", "Hi, when is check-out?")],
    )


def add_booking(db, property_id, check_in, check_out, kind="stay", status="active", uid="x1"):
    with db:
        cursor = db.execute(
            """INSERT INTO bookings (property_id, source, uid, check_in, check_out, kind, status,
               guest_name) VALUES (?, 'manual', ?, ?, ?, ?, ?, 'Demo Guest')""",
            (property_id, uid, check_in, check_out, kind, status),
        )
    return cursor.lastrowid


def new_conversation(db, property_id=1, booking_id=None, phone="355000000111", mode="draft"):
    with db:
        cursor = db.execute(
            """INSERT INTO conversations (property_id, guest_phone, booking_id, mode)
               VALUES (?, ?, ?, ?)""",
            (property_id, phone, booking_id, mode),
        )
    return cursor.lastrowid


def rows(db, conversation_id, **where):
    sql = "SELECT * FROM messages WHERE conversation_id = ?"
    args = [conversation_id]
    for column, value in where.items():
        sql += f" AND {column} = ?"
        args.append(value)
    return db.execute(sql + " ORDER BY id", args).fetchall()
