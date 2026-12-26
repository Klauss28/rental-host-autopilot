import pytest

from hostpilot.bot import guard, service
from hostpilot.bot.claude import ClaudeResponder
from hostpilot.bot.offline import OfflineResponder
from test_bot_support import FakeClient, answer_json, new_conversation, response, rows

ASKS = [
    "Can I get a refund?",
    "Can you give us a discount?",
    "Is there something cheaper?",
    "I want my money back",
    "We need to cancel",
    "Can we change the dates?",
    "Could we check in early?",
    "Can we leave later on Sunday?",
    "What is the price for an extra night?",
    "Ulje në çmim?",
    "A ka zbritje?",
    "Mund ta bëni më lirë?",
    "Dua të anuloj rezervimin",
    "Dua rimbursim",
    "Po të anuloj, ma ktheni paratë?",
    "A mund të vij më herët?",
    "Mund ta ndryshojmë datën?",
    "A mund të shtyjmë një ditë?",
    "A mund të bëjmë anulim?",
    "Posso avere uno sconto?",
    "Vorrei un rimborso",
    "Devo disdire la prenotazione",
    "Possiamo anticipare l'arrivo?",
    "Possiamo cambiare data?",
    "Quanto costa una notte in più?",
    "Possiamo spostare la prenotazione?",
    "How much is it?",
    "Sa kushton nata?",
    "Sa bën një natë?",
    "Quanto viene una notte?",
    "Can we check in at 11am?",
    "Possiamo fare il check-in alle 11?",
    "A mund të vijmë në orën 11?",
    "Can we stay one more night?",
    "Can we arrive a day before?",
    "We would like to leave a day later",
    "Posso arrivare un giorno prima?",
    "Mund të vijmë një ditë më parë?",
    "Can we switch to next week?",
    "Vorremmo cambiare settimana",
    "Could you give us a better rate?",
    "Is there a deal for 7 nights?",
    "Is there a surcharge?",
]
HARMLESS = [
    "What time is check-out?",
    "A ka parkim afër?",
    "Buongiorno, c'è un supermercato vicino?",
    "Thank you, see you tomorrow!",
    "What time is check-in?",
    "A che ora è il check-in?",
    "Në çfarë ore është check-in?",
    "What is the wifi password?",
]


@pytest.mark.parametrize("text", ASKS)
def test_money_and_changes_are_recognised(text):
    assert guard.needs_owner(text), text


@pytest.mark.parametrize("text", HARMLESS)
def test_ordinary_questions_are_not(text):
    assert not guard.needs_owner(text), text


def claude(client):
    return ClaudeResponder(client=client)


def refund_client():
    # The model is wrong: it does not flag a refund question.
    return FakeClient(response(answer_json(reply="Sure, we can refund you.", needs_host=False)))


def last_id(db):
    return db.execute("SELECT MAX(id) FROM messages").fetchone()[0]


def flagged(db, conversation):
    sql = "SELECT needs_host FROM conversations WHERE id = ?"
    return db.execute(sql, (conversation,)).fetchone()[0]


@pytest.mark.parametrize("text", ["Can I get a refund?", "Dua rimbursim", "Vorrei un rimborso"])
def test_auto_mode_keeps_a_money_question_as_a_draft_even_if_claude_does_not_flag(demo_db, text):
    conversation = new_conversation(demo_db, mode="auto")
    result = service.handle_guest_message(
        demo_db, conversation, text, responder=claude(refund_client())
    )
    assert result == "draft"
    assert rows(demo_db, conversation, status="sent", direction="out") == []
    assert rows(demo_db, conversation, status="draft")[0]["reason"] == guard.REASON
    assert flagged(demo_db, conversation) == 1


def test_an_earlier_unanswered_message_counts_too(demo_db):
    conversation = new_conversation(demo_db, mode="auto")
    service.receive(demo_db, conversation, "Can we get a discount?")
    service.handle_guest_message(
        demo_db, conversation, "And is there parking?", responder=claude(FakeClient())
    )
    assert rows(demo_db, conversation, status="sent", direction="out") == []
    assert flagged(demo_db, conversation) == 1


def test_an_old_question_does_not_block_later_replies_after_a_sent_one(demo_db):
    conversation = new_conversation(demo_db, mode="auto")
    service.handle_guest_message(
        demo_db, conversation, "Refund?", responder=claude(refund_client())
    )
    draft = rows(demo_db, conversation, status="draft")[0]
    service.send_draft(demo_db, conversation, draft["id"], "No refund, sorry.")
    outcome = service.handle_guest_message(
        demo_db, conversation, "Where is parking?", responder=claude(FakeClient())
    )
    assert outcome == "sent"


def test_the_guard_applies_to_the_offline_responder_in_auto_mode(demo_db):
    conversation = new_conversation(demo_db, mode="auto")
    result = service.handle_guest_message(
        demo_db, conversation, "Can I get a discount?", responder=OfflineResponder()
    )
    assert result == "draft" and flagged(demo_db, conversation) == 1


def test_a_waiting_conversation_gets_drafts_only_in_auto_mode(demo_db, client):
    conversation = new_conversation(demo_db, mode="auto")
    service.flag(demo_db, conversation, "Photo.")
    result = service.handle_guest_message(
        demo_db, conversation, "Where is parking?", responder=claude(FakeClient())
    )
    assert result == "draft"
    assert rows(demo_db, conversation, status="sent", direction="out") == []
    assert "Automatic replies are paused" in client.get(f"/messages/{conversation}").text
    assert service.mark_handled(demo_db, conversation, last_id(demo_db))
    again = service.handle_guest_message(
        demo_db, conversation, "Where is parking again?", responder=claude(FakeClient())
    )
    assert again == "sent"


def test_the_pause_note_is_not_shown_for_a_conversation_that_is_not_waiting(demo_db, client):
    conversation = new_conversation(demo_db, mode="auto")
    assert "Automatic replies are paused" not in client.get(f"/messages/{conversation}").text


def test_a_handled_price_question_does_not_block_the_next_harmless_one(demo_db, client):
    conversation = new_conversation(demo_db, mode="auto")
    service.handle_guest_message(
        demo_db, conversation, "Can I get a refund?", responder=claude(refund_client())
    )
    path = f"/messages/{conversation}"
    assert f'name="seen" value="{last_id(demo_db)}"' in client.get(path).text
    client.post(f"{path}/handled", data={"seen": last_id(demo_db)})
    assert flagged(demo_db, conversation) == 0
    after = service.handle_guest_message(
        demo_db, conversation, "Where is parking?", responder=claude(FakeClient())
    )
    assert after == "sent"
    new_ask = service.handle_guest_message(
        demo_db, conversation, "And a discount?", responder=claude(refund_client())
    )
    assert new_ask == "draft" and flagged(demo_db, conversation) == 1


def test_a_message_the_host_has_not_seen_cannot_be_marked_as_handled(demo_db, client):
    conversation = new_conversation(demo_db, mode="auto")
    service.handle_guest_message(
        demo_db, conversation, "Can I get a refund?", responder=claude(refund_client())
    )
    seen = last_id(demo_db)
    service.receive(demo_db, conversation, "And please cancel Sunday.")
    answer = client.post(f"/messages/{conversation}/handled", data={"seen": seen})
    assert answer.status_code == 409 and "wrote again" in answer.text
    assert flagged(demo_db, conversation) == 1
