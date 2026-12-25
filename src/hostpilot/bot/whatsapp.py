"""WhatsApp Cloud API pieces that need no web framework: the signature and the payload shape."""

import hashlib
import hmac
from dataclasses import dataclass

MAX_BODY_BYTES = 256 * 1024
MAX_MESSAGES = 50

# What a guest sent that the bot cannot read, as the host sees it.
NON_TEXT = {
    "image": "[photo]",
    "audio": "[voice note]",
    "voice": "[voice note]",
    "video": "[video]",
    "document": "[document]",
    "sticker": "[sticker]",
    "location": "[location]",
    "contacts": "[contact]",
}


@dataclass(frozen=True)
class Incoming:
    external_id: str
    phone: str
    text: str | None  # None for anything that is not a text message
    label: str  # "[photo]" and the like, for non-text


def signature_ok(secret: str, body: bytes, header: str | None) -> bool:
    if not secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256=").strip().lower())


def token_ok(expected: str, given: str | None) -> bool:
    return (
        bool(expected)
        and given is not None
        and hmac.compare_digest(expected.encode(), given.encode())
    )


def parse(payload) -> list[Incoming]:
    """Guest messages in a payload. Status updates and anything unexpected give an empty list."""
    found: list[Incoming] = []
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return found
    for entry in _list(payload.get("entry")):
        for change in _list(entry.get("changes") if isinstance(entry, dict) else None):
            value = change.get("value") if isinstance(change, dict) else None
            if not isinstance(value, dict):
                continue
            for message in _list(value.get("messages")):
                incoming = _message(message)
                if incoming:
                    found.append(incoming)
    return found[:MAX_MESSAGES]


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _message(message) -> Incoming | None:
    if not isinstance(message, dict):
        return None
    external_id, phone, kind = message.get("id"), message.get("from"), message.get("type")
    if not isinstance(external_id, str) or not isinstance(phone, str) or not isinstance(kind, str):
        return None
    if not (1 <= len(external_id) <= 200) or not phone.isdigit() or not 5 <= len(phone) <= 20:
        return None
    if kind == "text":
        body = message.get("text")
        text = body.get("body") if isinstance(body, dict) else None
        if isinstance(text, str) and text.strip():
            return Incoming(external_id, phone, text, "")
        return Incoming(external_id, phone, None, "[empty message]")
    return Incoming(external_id, phone, None, NON_TEXT.get(kind, "[unsupported message]"))
