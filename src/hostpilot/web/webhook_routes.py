"""Incoming WhatsApp messages, checked by signature. Everything under /webhooks/ skips the
Host and Origin checks of the dashboard, so only this file may live there."""

import json
import sqlite3

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse

from .. import config
from ..bot import service, whatsapp
from ..db import connect

router = APIRouter()


@router.get("/webhooks/whatsapp")
def verify(request: Request):
    """Meta's one-time check when the webhook is registered."""
    query = request.query_params
    expected = config.get("WHATSAPP_VERIFY_TOKEN")
    challenge = query.get("hub.challenge", "")
    if (
        query.get("hub.mode") == "subscribe"
        and whatsapp.token_ok(expected, query.get("hub.verify_token"))
        and 0 < len(challenge) <= 200
    ):
        return PlainTextResponse(challenge)
    return PlainTextResponse("Refused.", status_code=403)


async def _read_body(request: Request) -> bytes | None:
    """The raw body, or None when it is larger than the limit. Stops reading at the limit."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > whatsapp.MAX_BODY_BYTES:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > whatsapp.MAX_BODY_BYTES:
            return None
    return bytes(body)


def _conversation_for(db: sqlite3.Connection, phone: str) -> tuple[int, bool] | None:
    """The conversation for a phone and whether its property is certain.

    A known phone goes to its most recently active conversation, which stays unanswered until
    the host has placed it if that was a guess. A new phone goes to the only
    property if there is exactly one. With several properties there is nothing to go by (this
    version has no table of business numbers): it goes to the first property and is flagged."""
    row = db.execute(
        """SELECT c.id, (c.needs_host = 1 AND EXISTS (SELECT 1 FROM messages u
                 WHERE u.conversation_id = c.id AND u.reason = ?)) AS unresolved
           FROM conversations c WHERE c.guest_phone = ?
           ORDER BY COALESCE((SELECT MAX(m.id) FROM messages m WHERE m.conversation_id = c.id), 0)
           DESC, c.id DESC LIMIT 1""",
        (service.UNKNOWN_PROPERTY, phone),
    ).fetchone()
    if row:
        return row["id"], not row["unresolved"]
    properties = db.execute("SELECT id FROM properties ORDER BY id").fetchall()
    if not properties:
        return None
    return (
        service.find_or_create_conversation(db, properties[0]["id"], phone),
        len(properties) == 1,
    )


def _store(messages: list[whatsapp.Incoming]) -> list[int]:
    """Store every message. Returns the ids of the ones the bot should answer."""
    db = connect()
    try:
        to_answer = []
        for message in messages:
            target = _conversation_for(db, message.phone)
            if target is None:
                continue
            conversation_id, certain = target
            incoming = service.receive(
                db, conversation_id, message.text or message.label, message.external_id
            )
            if incoming is None:
                continue
            if message.text is None:
                reason = f"The guest sent {message.label}, which the bot cannot read."
                service.flag(db, conversation_id, reason)
            elif not certain:
                service.flag(db, conversation_id, service.UNKNOWN_PROPERTY)
            else:
                to_answer.append(incoming)
        return to_answer
    finally:
        db.close()


def _answer(ids: list[int]) -> None:
    db = connect()
    try:
        for incoming_id in ids:
            service.answer(db, incoming_id)
    finally:
        db.close()


@router.post("/webhooks/whatsapp")
async def receive(request: Request, background: BackgroundTasks):
    secret = config.get("WHATSAPP_APP_SECRET")
    if not secret:
        return PlainTextResponse("Refused.", status_code=403)
    body = await _read_body(request)
    if body is None:
        return PlainTextResponse("Too large.", status_code=413)
    if not whatsapp.signature_ok(secret, body, request.headers.get("x-hub-signature-256")):
        return PlainTextResponse("Refused.", status_code=403)
    try:
        payload = json.loads(body)
    except ValueError:
        return JSONResponse({"ok": True})
    messages = whatsapp.parse(payload)
    if messages:
        ids = await run_in_threadpool(_store, messages)
        if ids:
            background.add_task(_answer, ids)
    return JSONResponse({"ok": True})
