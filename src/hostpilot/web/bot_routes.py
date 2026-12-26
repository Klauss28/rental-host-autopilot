"""Conversations, the simulator and the host's controls. A successful POST redirects with 303."""

import re
import sqlite3

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

from ..bot import responders, service
from ..db import get_db
from .render import page

router = APIRouter()

PHONE = re.compile(r"^\+?\d{6,20}$")
LIST_SQL = """
SELECT c.*, p.name AS property_name, b.guest_name, b.check_in, b.check_out,
  (SELECT text FROM messages m WHERE m.conversation_id = c.id AND m.text != ''
     AND m.status != 'discarded' ORDER BY m.id DESC LIMIT 1) AS last_text,
  (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id
     AND m.status = 'draft') AS drafts,
  COALESCE((SELECT MAX(m.id) FROM messages m WHERE m.conversation_id = c.id), 0) AS last_id
FROM conversations c
JOIN properties p ON p.id = c.property_id
LEFT JOIN bookings b ON b.id = c.booking_id
ORDER BY c.needs_host DESC, (drafts > 0) DESC, last_id DESC
"""


def _see(conversation_id: int) -> RedirectResponse:
    return RedirectResponse(f"/messages/{conversation_id}", status_code=303)


def _list_page(request: Request, db: sqlite3.Connection, error: str | None = None, status=200):
    return page(
        request,
        "bot/messages.html",
        status_code=status,
        conversations=db.execute(LIST_SQL).fetchall(),
        properties=db.execute("SELECT id, name FROM properties ORDER BY id").fetchall(),
        responder=responders.describe(),
        error=error,
    )


def _thread_page(
    request: Request,
    db: sqlite3.Connection,
    conversation_id: int,
    error: str | None = None,
    status=200,
):
    conversation = db.execute(
        "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
    ).fetchone()
    if conversation is None:
        return PlainTextResponse("There is no such conversation.", status_code=404)
    prop = db.execute(
        "SELECT * FROM properties WHERE id = ?", (conversation["property_id"],)
    ).fetchone()
    booking = None
    if conversation["booking_id"]:
        booking = db.execute(
            "SELECT * FROM bookings WHERE id = ?", (conversation["booking_id"],)
        ).fetchone()
    reason = db.execute(
        """SELECT reason FROM messages WHERE conversation_id = ? AND direction = 'out'
           AND reason IS NOT NULL ORDER BY id DESC LIMIT 1""",
        (conversation_id,),
    ).fetchone()
    return page(
        request,
        "bot/thread.html",
        status_code=status,
        conversation=conversation,
        prop=prop,
        booking=booking,
        messages=db.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id", (conversation_id,)
        ).fetchall(),
        flag_reason=reason["reason"] if reason else "",
        bookings=db.execute(
            """SELECT * FROM bookings WHERE property_id = ? AND kind != 'block'
               ORDER BY check_in DESC LIMIT 60""",
            (conversation["property_id"],),
        ).fetchall(),
        properties=db.execute("SELECT id, name FROM properties ORDER BY id").fetchall(),
        access=service.private_access_for(db, conversation),
        has_private=bool(prop["private_info"].strip()),
        responder=responders.describe(),
        error=error,
    )


@router.get("/messages", response_class=HTMLResponse)
def messages(request: Request, db: sqlite3.Connection = Depends(get_db)):
    return _list_page(request, db)


@router.post("/messages/simulate")
def start_test_conversation(
    request: Request,
    property_id: int = Form(...),
    phone: str = Form(...),
    text: str = Form(...),
    db: sqlite3.Connection = Depends(get_db),
):
    phone = phone.strip().replace(" ", "")
    if not PHONE.match(phone):
        return _list_page(request, db, "Use a made-up phone number: digits only.", 400)
    if not text.strip():
        return _list_page(request, db, "Write the guest's message.", 400)
    if not db.execute("SELECT 1 FROM properties WHERE id = ?", (property_id,)).fetchone():
        return _list_page(request, db, "Pick a property.", 400)
    conversation_id = service.find_or_create_conversation(db, property_id, phone)
    service.handle_guest_message(db, conversation_id, text)
    return _see(conversation_id)


@router.get("/messages/{conversation_id}", response_class=HTMLResponse)
def thread(request: Request, conversation_id: int, db: sqlite3.Connection = Depends(get_db)):
    return _thread_page(request, db, conversation_id)


@router.post("/messages/{conversation_id}/simulate")
def simulate(
    request: Request,
    conversation_id: int,
    text: str = Form(...),
    db: sqlite3.Connection = Depends(get_db),
):
    if not text.strip():
        return _thread_page(request, db, conversation_id, "Write the guest's message.", 400)
    if not db.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone():
        return _thread_page(request, db, conversation_id)
    service.handle_guest_message(db, conversation_id, text)
    return _see(conversation_id)


@router.post("/messages/{conversation_id}/draft")
def draft(
    request: Request,
    conversation_id: int,
    message_id: int = Form(...),
    action: str = Form(...),
    text: str = Form(""),
    db: sqlite3.Connection = Depends(get_db),
):
    if action == "send":
        done = service.send_draft(db, conversation_id, message_id, text)
    elif action == "save":
        done = service.save_draft(db, conversation_id, message_id, text)
    elif action == "discard":
        done = service.discard_draft(db, conversation_id, message_id)
    else:
        done = False
    if not done:
        return _thread_page(
            request,
            db,
            conversation_id,
            "That draft could not be changed. Is it still waiting?",
            400,
        )
    return _see(conversation_id)


@router.post("/messages/{conversation_id}/reply")
def reply(
    request: Request,
    conversation_id: int,
    text: str = Form(...),
    db: sqlite3.Connection = Depends(get_db),
):
    if not service.write_reply(db, conversation_id, text):
        return _thread_page(request, db, conversation_id, "Write a reply first.", 400)
    return _see(conversation_id)


@router.post("/messages/{conversation_id}/handled")
def handled(
    request: Request,
    conversation_id: int,
    seen: int = Form(...),
    db: sqlite3.Connection = Depends(get_db),
):
    if not service.mark_handled(db, conversation_id, seen):
        return _thread_page(
            request,
            db,
            conversation_id,
            "The guest wrote again. Read the new message first, then mark it as handled.",
            409,
        )
    return _see(conversation_id)


@router.post("/messages/{conversation_id}/mode")
def mode(
    request: Request,
    conversation_id: int,
    mode: str = Form(...),
    db: sqlite3.Connection = Depends(get_db),
):
    if not service.set_mode(db, conversation_id, mode):
        return _thread_page(request, db, conversation_id, "Pick draft or automatic.", 400)
    return _see(conversation_id)


@router.post("/messages/{conversation_id}/booking")
def booking(
    request: Request,
    conversation_id: int,
    booking_id: str = Form(""),
    db: sqlite3.Connection = Depends(get_db),
):
    wanted = int(booking_id) if booking_id.strip().isdigit() else None
    if (
        booking_id.strip()
        and wanted is None
        or not service.link_booking(db, conversation_id, wanted)
    ):
        return _thread_page(
            request, db, conversation_id, "Pick a booking of this property, or none.", 400
        )
    return _see(conversation_id)


@router.post("/messages/{conversation_id}/property")
def move(
    request: Request,
    conversation_id: int,
    property_id: int = Form(...),
    db: sqlite3.Connection = Depends(get_db),
):
    if not service.move_to_property(db, conversation_id, property_id):
        return _thread_page(
            request,
            db,
            conversation_id,
            "Could not move it. Does this guest already have a conversation for that property?",
            400,
        )
    return _see(conversation_id)
