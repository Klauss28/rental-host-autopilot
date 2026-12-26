import hashlib
import hmac
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from hostpilot.app import create_app
from hostpilot.bot import service, whatsapp
from hostpilot.db import connect
from test_bot_support import new_conversation, rows

SECRET = "app-secret-not-real"
TOKEN = "verify-token-not-real"
URL = "/webhooks/whatsapp"


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", SECRET)
    monkeypatch.setenv("WHATSAPP_VERIFY_TOKEN", TOKEN)


@pytest.fixture
def outside():
    """Meta's server: no Origin header, another Host."""
    with TestClient(
        create_app(), base_url="http://localhost", headers={"host": "graph.example.test"}
    ) as test_client:
        yield test_client


def payload(*messages, statuses=None):
    value = {"messaging_product": "whatsapp", "messages": list(messages)}
    if statuses:
        value = {"statuses": statuses}
    body = {"object": "whatsapp_business_account", "entry": [{"changes": [{"value": value}]}]}
    return json.dumps(body).encode()


def text(external_id="wamid.1", phone="355000000000", body="Hello, what time is check-in?"):
    return {"id": external_id, "from": phone, "type": "text", "text": {"body": body}}


def sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def send(client, body: bytes, signature="auto"):
    headers = {"content-type": "application/json"}
    if signature == "auto":
        signature = sign(body)
    if signature is not None:
        headers["x-hub-signature-256"] = signature
    return client.post(URL, content=body, headers=headers)


def count(sql="SELECT COUNT(*) FROM messages", *args):
    db = connect()
    try:
        return db.execute(sql, args).fetchone()[0]
    finally:
        db.close()


# Verification


def test_verification_returns_the_challenge(outside):
    query = {"hub.mode": "subscribe", "hub.verify_token": TOKEN, "hub.challenge": "12345"}
    response = outside.get(URL, params=query)
    assert (response.status_code, response.text) == (200, "12345")


@pytest.mark.parametrize(
    "query",
    [
        {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"},
        {"hub.mode": "subscribe", "hub.challenge": "1"},
        {"hub.mode": "unsubscribe", "hub.verify_token": TOKEN, "hub.challenge": "1"},
        {"hub.mode": "subscribe", "hub.verify_token": TOKEN},
    ],
)
def test_verification_refuses_the_wrong_token_mode_or_no_challenge(outside, query):
    assert outside.get(URL, params=query).status_code == 403


def test_nothing_is_accepted_without_a_configured_secret_or_token(outside, monkeypatch):
    monkeypatch.delenv("WHATSAPP_APP_SECRET")
    monkeypatch.delenv("WHATSAPP_VERIFY_TOKEN")
    body = payload(text())
    assert send(outside, body, signature=sign(body, "")).status_code == 403
    assert send(outside, body, signature="sha256=").status_code == 403
    query = {"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "1"}
    assert outside.get(URL, params=query).status_code == 403
    assert count() == 0


# Signature


def test_a_valid_signature_is_accepted_without_the_dashboard_headers(demo_db, outside):
    assert send(outside, payload(text())).status_code == 200


@pytest.mark.parametrize(
    "signature",
    [None, "", "sha256=", "sha256=abc", "sha1=" + "0" * 40, sign(b"other body"), sign(b"x", "no")],
)
def test_a_bad_or_missing_signature_is_refused_and_nothing_is_stored(demo_db, outside, signature):
    before = count()
    assert send(outside, payload(text()), signature=signature).status_code == 403
    assert count() == before


def test_the_signature_covers_the_raw_bytes(demo_db, outside):
    body = payload(text())
    spaced = body.replace(b",", b", ")
    assert send(outside, spaced, signature=sign(body)).status_code == 403


def test_signature_check_is_constant_time_compare():
    assert whatsapp.signature_ok("s", b"b", sign(b"b", "s"))
    assert not whatsapp.signature_ok("", b"b", sign(b"b", ""))
    assert not whatsapp.signature_ok("s", b"b", None)


def test_an_oversized_body_is_refused_before_parsing(demo_db, outside):
    body = b"x" * (whatsapp.MAX_BODY_BYTES + 10)
    assert send(outside, body).status_code == 413


def test_an_oversized_body_without_a_length_header_is_cut_off(demo_db, outside):
    def chunks():
        for _ in range(5):
            yield b"x" * (whatsapp.MAX_BODY_BYTES // 2)

    response = outside.post(URL, content=chunks(), headers={"x-hub-signature-256": "sha256=0"})
    assert response.status_code == 413


# Messages


def test_a_text_message_is_stored_and_answered_in_the_background(demo_db, outside):
    send(outside, payload(text("wamid.A", "355000000000", "Përshëndetje, a ka parkim afër?")))
    thread = rows(demo_db, 2)  # the demo's conversation for this phone
    texts = [(m["direction"], m["status"], m["author"]) for m in thread]
    assert ("in", "received", "guest") in texts and ("out", "draft", "offline") in texts
    assert "Për parkimin" in thread[-1]["text"]


def test_a_known_phone_goes_to_its_latest_conversation(demo_db, outside):
    newer = new_conversation(demo_db, property_id=3, phone="355000000000")
    service.receive(demo_db, newer, "earlier hello")
    send(outside, payload(text("wamid.B", "355000000000", "hi")))
    assert [m["text"] for m in rows(demo_db, newer, direction="in")][-1] == "hi"
    assert count("SELECT COUNT(*) FROM messages WHERE conversation_id = 2 AND text = 'hi'") == 0


def test_an_unknown_phone_uses_the_only_property(db, outside):
    with db:
        db.execute("INSERT INTO hosts (id, name, tax_mode) VALUES (1, 'Demo', 'individual')")
        db.execute(
            """INSERT INTO properties (id, host_id, name, guide)
               VALUES (1, 1, 'Demo flat', 'Check-out is by 10:00.')"""
        )
    send(outside, payload(text("wamid.C", "355000000321", "What time is check-out?")))
    row = db.execute("SELECT * FROM conversations").fetchone()
    assert (row["property_id"], row["guest_phone"], row["needs_host"]) == (1, "355000000321", 0)
    assert "10:00" in rows(db, row["id"], direction="out")[0]["text"]


def test_an_unknown_phone_with_several_properties_is_kept_flagged_and_not_answered(
    demo_db, outside
):
    send(outside, payload(text("wamid.D", "355000000999", "Is there parking?")))
    row = demo_db.execute(
        "SELECT * FROM conversations WHERE guest_phone = '355000000999'"
    ).fetchone()
    assert row["property_id"] == 1 and row["needs_host"] == 1 and row["booking_id"] is None
    thread = rows(demo_db, row["id"])
    assert [m["direction"] for m in thread if m["text"]] == ["in"]
    assert "several properties" in thread[-1]["reason"]
    # a second message from the same number stays unanswered until the host has placed it
    send(outside, payload(text("wamid.E", "355000000999", "Hello?")))
    assert not [m for m in rows(demo_db, row["id"], direction="out") if m["text"]]
    # after the host moves it, the bot answers again
    assert service.move_to_property(demo_db, row["id"], 2)
    send(outside, payload(text("wamid.F", "355000000999", "Is there parking?")))
    assert [m for m in rows(demo_db, row["id"], direction="out") if m["text"]]


def test_a_booking_is_never_linked_automatically(demo_db, outside):
    send(outside, payload(text("wamid.G", "390000000102", "hi")))
    assert demo_db.execute("SELECT booking_id FROM conversations WHERE id = 1").fetchone()[0] == 2
    send(outside, payload(text("wamid.H", "355000000998", "hi")))
    new = demo_db.execute(
        "SELECT booking_id FROM conversations WHERE guest_phone = '355000000998'"
    ).fetchone()
    assert new[0] is None


def test_a_repeated_message_id_is_ignored(demo_db, outside):
    body = payload(text("wamid.dup", "355000000000", "Is there parking?"))
    send(outside, body)
    after_first = count()
    assert send(outside, body).status_code == 200
    assert count() == after_first


def test_two_copies_arriving_at_once_are_stored_once(demo_db):
    def store(_):
        db = connect()
        try:
            return service.receive(db, 1, "same", "wamid.race")
        finally:
            db.close()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(store, range(2)))
    assert sorted(r is None for r in results) == [False, True]
    assert count("SELECT COUNT(*) FROM messages WHERE external_id = 'wamid.race'") == 1


def test_a_batch_of_messages_is_all_handled(demo_db, outside):
    body = payload(
        text("wamid.1a", "355000000000", "hi"), text("wamid.1b", "355000000000", "hi again")
    )
    send(outside, body)
    assert count("SELECT COUNT(*) FROM messages WHERE external_id LIKE 'wamid.1_'") == 2


@pytest.mark.parametrize(
    ("kind", "label"),
    [
        ("image", "[photo]"),
        ("audio", "[voice note]"),
        ("video", "[video]"),
        ("weird", "[unsupported message]"),
    ],
)
def test_other_message_types_are_stored_and_flagged_without_a_reply(demo_db, outside, kind, label):
    message = {"id": f"wamid.{kind}", "from": "355000000000", "type": kind, kind: {"id": "media"}}
    send(outside, payload(message))
    thread = rows(demo_db, 2)
    assert thread[-2]["text"] == label and thread[-2]["direction"] == "in"
    assert (
        thread[-1]["status"] == "discarded"
        and thread[-1]["text"] == ""
        and label in thread[-1]["reason"]
    )
    assert demo_db.execute("SELECT needs_host FROM conversations WHERE id = 2").fetchone()[0] == 1
    assert not [m for m in thread if m["direction"] == "out" and m["text"]]


def test_status_updates_and_unknown_payloads_are_ignored(demo_db, outside):
    before = count()
    status = payload(statuses=[{"id": "wamid.x", "status": "delivered"}])
    assert send(outside, status).status_code == 200
    for raw in (
        b"not json",
        b"[]",
        b"null",
        b"{}",
        json.dumps({"object": "page"}).encode(),
        json.dumps({"object": "whatsapp_business_account", "entry": "x"}).encode(),
        payload({"id": 5, "from": "abc", "type": "text"}),
        payload({"id": "w", "from": "355000000000", "type": "text", "text": "oops"}),
    ):
        assert send(outside, raw).status_code == 200, raw
    assert count() == before + 2  # the last one: no readable body, stored and flagged


def test_the_answer_to_meta_says_nothing_about_the_guest(demo_db, outside):
    response = send(outside, payload(text("wamid.fast", "355000000000", "hi")))
    assert response.status_code == 200 and response.json() == {"ok": True}
