"""The conversation flow, used by the webhook, the simulator and the pages.

"Sent" means the reply is in the outbox of this database. Nothing here calls WhatsApp.
A database transaction is never open while a responder runs."""

import logging
import sqlite3
from dataclasses import replace

from .. import config
from . import guard
from .access import Access, private_access
from .models import BookingFacts, Reply, ReplyContext, Responder, Turn, failure
from .responders import get_responder

log = logging.getLogger(__name__)

UNKNOWN_PROPERTY = (
    "A new number wrote and there are several properties, so the property is a guess. "
    "Check it and move the conversation if needed. The bot did not answer."
)
MAX_GUEST_CHARS = 2000
HISTORY_ROWS = 12


def _now() -> str:
    return config.now().isoformat(timespec="seconds")


def find_or_create_conversation(db: sqlite3.Connection, property_id: int, phone: str) -> int:
    with db:
        db.execute(
            "INSERT OR IGNORE INTO conversations (property_id, guest_phone) VALUES (?, ?)",
            (property_id, phone),
        )
    row = db.execute(
        "SELECT id FROM conversations WHERE property_id = ? AND guest_phone = ?",
        (property_id, phone),
    ).fetchone()
    return row["id"]


def receive(
    db: sqlite3.Connection, conversation_id: int, text: str, external_id: str | None = None
) -> int | None:
    """Store a guest message. A draft that still waits is replaced, so it becomes discarded.
    Returns None when this external id was stored before (also if two arrive at once)."""
    text = text.strip()[:MAX_GUEST_CHARS] or "[empty message]"
    try:
        with db:
            cursor = db.execute(
                """INSERT INTO messages (conversation_id, direction, text, status, author,
                   external_id, created_at) VALUES (?, 'in', ?, 'received', 'guest', ?, ?)""",
                (conversation_id, text, external_id, _now()),
            )
            db.execute(
                """UPDATE messages SET status = 'discarded'
                   WHERE conversation_id = ? AND status = 'draft'""",
                (conversation_id,),
            )
    except sqlite3.IntegrityError:
        return None
    return cursor.lastrowid


def flag(
    db: sqlite3.Connection, conversation_id: int, reason: str, author: str = "offline"
) -> None:
    """Set the flag and keep the reason as a note: an empty discarded message, never shown to
    the guest."""
    with db:
        db.execute("UPDATE conversations SET needs_host = 1 WHERE id = ?", (conversation_id,))
        db.execute(
            """INSERT INTO messages (conversation_id, direction, text, status, author, reason,
               created_at) VALUES (?, 'out', '', 'discarded', ?, ?, ?)""",
            (conversation_id, author, reason, _now()),
        )


def private_access_for(db: sqlite3.Connection, conversation: sqlite3.Row) -> Access:
    booking = None
    if conversation["booking_id"]:
        booking = db.execute(
            "SELECT * FROM bookings WHERE id = ?", (conversation["booking_id"],)
        ).fetchone()
    return private_access(booking, conversation["property_id"], config.today())


def build_context(db: sqlite3.Connection, conversation_id: int) -> ReplyContext:
    conversation = db.execute(
        "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
    ).fetchone()
    prop = db.execute(
        "SELECT * FROM properties WHERE id = ?", (conversation["property_id"],)
    ).fetchone()
    booking = None
    if conversation["booking_id"]:
        row = db.execute(
            "SELECT * FROM bookings WHERE id = ? AND property_id = ?",
            (conversation["booking_id"], conversation["property_id"]),
        ).fetchone()
        if row:
            booking = BookingFacts(row["guest_name"], row["check_in"], row["check_out"])
    access = private_access_for(db, conversation)
    private = prop["private_info"] if access.allowed and prop["private_info"].strip() else None
    rows = db.execute(
        """SELECT direction, text FROM messages WHERE conversation_id = ?
           AND status IN ('received', 'sent') AND text != ''
           ORDER BY id DESC LIMIT ?""",
        (conversation_id, HISTORY_ROWS),
    ).fetchall()
    history = [
        Turn("user" if row["direction"] == "in" else "assistant", row["text"])
        for row in reversed(rows)
    ]
    return ReplyContext(prop["name"], prop["guide"], booking, private, history)


def _latest_incoming(db: sqlite3.Connection, conversation_id: int) -> int | None:
    row = db.execute(
        "SELECT MAX(id) AS id FROM messages WHERE conversation_id = ? AND direction = 'in'",
        (conversation_id,),
    ).fetchone()
    return row["id"]


def answer(db: sqlite3.Connection, incoming_id: int, responder: Responder | None = None) -> str:
    """Make and save the reply to one guest message. Returns "sent", "draft", "flagged"
    (nothing for the guest, the host is asked) or "stale" (a newer message came in)."""
    row = db.execute(
        "SELECT conversation_id FROM messages WHERE id = ? AND direction = 'in'", (incoming_id,)
    ).fetchone()
    if row is None:
        return "stale"
    conversation_id = row["conversation_id"]
    if _latest_incoming(db, conversation_id) != incoming_id:
        return "stale"
    context = build_context(db, conversation_id)
    responder = responder or get_responder()
    try:
        reply = responder.respond(context)
    except Exception as error:  # a broken responder must never lose the guest's message
        log.warning("The responder failed: %s", type(error).__name__)
        reply = failure(getattr(responder, "author", "offline"), "The bot failed on this message.")
    return _save_reply(db, conversation_id, incoming_id, reply)


def _guest_asked_for_the_host(db: sqlite3.Connection, conversation_id: int) -> bool:
    """Any guest message is about money or a change, since the last reply that went out or since
    the host marked the conversation as handled."""
    last = db.execute(
        """SELECT COALESCE(MAX(id), 0) AS id FROM messages
           WHERE conversation_id = ? AND direction = 'out' AND status = 'sent'""",
        (conversation_id,),
    ).fetchone()["id"]
    handled = db.execute(
        "SELECT handled_until FROM conversations WHERE id = ?", (conversation_id,)
    ).fetchone()["handled_until"]
    texts = db.execute(
        "SELECT text FROM messages WHERE conversation_id = ? AND direction = 'in' AND id > ?",
        (conversation_id, max(last, handled)),
    ).fetchall()
    return any(guard.needs_owner(row["text"]) for row in texts)


def _save_reply(
    db: sqlite3.Connection, conversation_id: int, incoming_id: int, reply: Reply
) -> str:
    with db:
        db.execute("BEGIN IMMEDIATE")
        if _latest_incoming(db, conversation_id) != incoming_id:
            return "stale"
        state = db.execute(
            "SELECT mode, needs_host FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        mode = state["mode"]
        if not reply.reply:
            db.execute(
                """INSERT INTO messages (conversation_id, direction, text, status, author,
                   language, reason, created_at) VALUES (?, 'out', '', 'discarded', ?, ?, ?, ?)""",
                (conversation_id, reply.author, reply.language, reply.reason, _now()),
            )
            db.execute("UPDATE conversations SET needs_host = 1 WHERE id = ?", (conversation_id,))
            return "flagged"
        if not reply.needs_host and _guest_asked_for_the_host(db, conversation_id):
            reply = replace(reply, needs_host=True, reason=guard.REASON)
        # A guest who already waits for the host gets drafts only, whatever the mode.
        waiting = bool(state["needs_host"])
        status = "sent" if mode == "auto" and not reply.needs_host and not waiting else "draft"
        db.execute(
            """INSERT INTO messages (conversation_id, direction, text, status, author, language,
               reason, created_at) VALUES (?, 'out', ?, ?, ?, ?, ?, ?)""",
            (
                conversation_id,
                reply.reply,
                status,
                reply.author,
                reply.language,
                reply.reason or None,
                _now(),
            ),
        )
        if reply.needs_host:
            db.execute("UPDATE conversations SET needs_host = 1 WHERE id = ?", (conversation_id,))
        return status


def handle_guest_message(
    db: sqlite3.Connection,
    conversation_id: int,
    text: str,
    external_id: str | None = None,
    responder: Responder | None = None,
) -> str:
    """Store a guest message and answer it. Used by the simulator and the webhook task."""
    incoming = receive(db, conversation_id, text, external_id)
    if incoming is None:
        return "duplicate"
    return answer(db, incoming, responder)


# What the host does on the pages. The flag is cleared only here, never by the bot.


def save_draft(db, conversation_id: int, message_id: int, text: str) -> bool:
    text = text.strip()
    if not text:
        return False
    with db:
        cursor = db.execute(
            """UPDATE messages SET text = ?, author = CASE WHEN text = ? THEN author ELSE 'host' END
               WHERE id = ? AND conversation_id = ? AND direction = 'out' AND status = 'draft'""",
            (text, text, message_id, conversation_id),
        )
    return cursor.rowcount == 1


def send_draft(db, conversation_id: int, message_id: int, text: str) -> bool:
    """Put the draft, as edited by the host, in the outbox."""
    if not save_draft(db, conversation_id, message_id, text):
        return False
    with db:
        db.execute("UPDATE messages SET status = 'sent' WHERE id = ?", (message_id,))
        db.execute("UPDATE conversations SET needs_host = 0 WHERE id = ?", (conversation_id,))
    return True


def discard_draft(db, conversation_id: int, message_id: int) -> bool:
    with db:
        cursor = db.execute(
            """UPDATE messages SET status = 'discarded'
               WHERE id = ? AND conversation_id = ? AND status = 'draft'""",
            (message_id, conversation_id),
        )
    return cursor.rowcount == 1


def write_reply(db, conversation_id: int, text: str) -> bool:
    text = text.strip()[:MAX_GUEST_CHARS]
    if not text:
        return False
    with db:
        db.execute(
            """UPDATE messages SET status = 'discarded'
               WHERE conversation_id = ? AND status = 'draft'""",
            (conversation_id,),
        )
        db.execute(
            """INSERT INTO messages (conversation_id, direction, text, status, author, created_at)
               VALUES (?, 'out', ?, 'sent', 'host', ?)""",
            (conversation_id, text, _now()),
        )
        db.execute("UPDATE conversations SET needs_host = 0 WHERE id = ?", (conversation_id,))
    return True


def mark_handled(db, conversation_id: int, seen: int) -> bool:
    """The host has dealt with everything up to the message `seen`. If the guest wrote again after
    that, the conversation keeps waiting, because the host has not seen the new message."""
    with db:
        cursor = db.execute(
            """UPDATE conversations SET needs_host = 0, handled_until = ?
               WHERE id = ? AND NOT EXISTS (SELECT 1 FROM messages
                 WHERE conversation_id = conversations.id AND direction = 'in' AND id > ?)""",
            (seen, conversation_id, seen),
        )
    return cursor.rowcount == 1


def set_mode(db, conversation_id: int, mode: str) -> bool:
    if mode not in ("draft", "auto"):
        return False
    with db:
        db.execute("UPDATE conversations SET mode = ? WHERE id = ?", (mode, conversation_id))
    return True


def link_booking(db, conversation_id: int, booking_id: int | None) -> bool:
    """Link a booking of the same property, or unlink with None."""
    with db:
        if booking_id is None:
            db.execute(
                "UPDATE conversations SET booking_id = NULL WHERE id = ?", (conversation_id,)
            )
            return True
        cursor = db.execute(
            """UPDATE conversations SET booking_id = ? WHERE id = ? AND EXISTS (
                 SELECT 1 FROM bookings b WHERE b.id = ?
                 AND b.property_id = conversations.property_id)""",
            (booking_id, conversation_id, booking_id),
        )
    return cursor.rowcount == 1


def move_to_property(db, conversation_id: int, property_id: int) -> bool:
    """For a message that arrived with no way to tell the property. Unlinks the booking."""
    try:
        with db:
            cursor = db.execute(
                """UPDATE conversations SET property_id = ?, booking_id = NULL, needs_host = 0
                   WHERE id = ? AND EXISTS (SELECT 1 FROM properties WHERE id = ?)""",
                (property_id, conversation_id, property_id),
            )
            db.execute(
                """UPDATE messages SET reason = 'Placed by the host.'
                   WHERE conversation_id = ? AND reason = ?""",
                (conversation_id, UNKNOWN_PROPERTY),
            )
    except sqlite3.IntegrityError:
        return False
    return cursor.rowcount == 1
