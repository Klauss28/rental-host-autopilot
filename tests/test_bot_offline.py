import pytest

from hostpilot import demo
from hostpilot.bot.models import Turn
from hostpilot.bot.offline import OfflineResponder, detect_language
from test_bot_support import context


def ask(question, private=None, guide=demo.GUIDE):
    return OfflineResponder().respond(
        context(private=private, history=[Turn("user", question)], guide=guide)
    )


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Buongiorno, a che ora è il check-out?", "it"),
        ("Ciao, c'è un parcheggio vicino?", "it"),
        ("Përshëndetje, a ka parkim afër?", "sq"),
        ("pershendetje a ka plazh afer?", "sq"),
        ("Hello, what time is check-in?", "en"),
        ("Guten Tag, wann ist Check-in?", "en"),  # any other language gets English
        ("", "en"),
    ],
)
def test_language_detection(text, language):
    assert detect_language(text) == language


def test_italian_check_out_from_the_guide():
    reply = ask("Buongiorno, a che ora è il check-out?")
    assert reply.language == "it" and reply.author == "offline"
    assert "10:00" in reply.reply and "check-out" in reply.reply
    assert not reply.needs_host


def test_albanian_check_in_and_parking_have_their_letters():
    reply = ask("Përshëndetje, a ka parkim afër? Dhe sa është check-in?")
    assert reply.language == "sq"
    assert "Përshëndetje" in reply.reply and "14:00" in reply.reply and "22:00" in reply.reply
    assert "parkimin" in reply.reply and "Free parking" in reply.reply
    assert not reply.needs_host


def test_english_beach_and_shop():
    reply = ask("Hi, how far is the beach and is there a shop nearby?")
    assert reply.language == "en"
    assert "5 minutes" in reply.reply and "supermarket" in reply.reply.lower()


@pytest.mark.parametrize(
    ("question", "language"),
    [
        ("What is the wifi password?", "en"),
        ("Qual è il codice della porta?", "it"),
        ("Cili është kodi i derës?", "sq"),
    ],
)
def test_private_details_are_never_given_and_the_host_is_asked(question, language):
    reply = ask(question, private="Door code 0000#. Wifi pass not-a-real-password.")
    assert reply.language == language
    assert reply.needs_host and reply.reason
    assert "0000" not in reply.reply and "not-a-real-password" not in reply.reply
    assert "wifi" in reply.reply.lower()


@pytest.mark.parametrize(
    "question",
    [
        "Can I get a discount?",
        "Posso avere un rimborso?",
        "A mund të kem zbritje?",
        "Can we check in early?",
        "What is the price for two more nights?",
    ],
)
def test_money_and_changes_go_to_the_host(question):
    reply = ask(question)
    assert reply.needs_host
    assert "14:00" not in reply.reply  # no guide answer slips in beside the refusal


def test_unknown_question_says_the_host_replies():
    for question, word in [
        ("Can I bring a dog to the roof?", "personally"),
        ("Posso portare un cane sul tetto?", "persona"),
        ("A mund të sjell një qen?", "vetë"),
    ]:
        reply = ask(question)
        assert reply.needs_host and word in reply.reply, question


def test_a_topic_the_guide_does_not_cover_goes_to_the_host():
    reply = ask("Is there parking?", guide="Quiet hours are 23:00 to 07:00.")
    assert reply.needs_host


def test_it_does_not_match_inside_other_words():
    # "portare" (to bring) contains "porta" (door)
    assert not ask("Posso portare un amico?").reason.startswith("Guest asks for the door")


def test_albanian_wording_uses_est_and_one_form_of_address():
    reply = ask("Përshëndetje, sa është check-in dhe check-out?")
    assert "Check-in është nga ora 14:00 deri në 22:00." in reply.reply
    assert "bëhet" not in reply.reply
    host = ask("A mund të sjell një qen?")
    assert host.reply.endswith("Do t'ju përgjigjem vetë sa më shpejt.")
    assert "që të mundem" not in host.reply


def test_a_guide_sentence_in_another_language_is_introduced():
    albanian = ask("Përshëndetje, a ka parkim afër?")
    assert (
        'në udhëzues shkruhet (anglisht): "Free parking behind the building, one car."'
        in albanian.reply
    )
    italian = ask("Ciao, c'è un parcheggio vicino?")
    assert "nella guida c'è scritto (in inglese): \"Free parking" in italian.reply
    english = ask("Is there parking?")
    assert english.reply.count("the guide says") == 0
    same = ask(
        "Ciao, c'è un parcheggio?", guide="Parcheggio gratuito dietro il palazzo, una macchina."
    )
    assert (
        "nella guida" not in same.reply and "Per il parcheggio: Parcheggio gratuito" in same.reply
    )
