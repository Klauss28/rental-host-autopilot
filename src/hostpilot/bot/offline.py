"""The offline responder: no network, no key. Canned answers from the property guide.

It never uses the private details, even when the guest may have them. For those it says that
the host will send them and flags the conversation."""

import re

from .guard import REASON, mentions, needs_owner, normalise
from .models import Reply, ReplyContext

AUTHOR = "offline"

# Words are written without accents: guests often type without them, and text is normalised.
WORDS = {
    "sq": {
        "pershendetje",
        "tung",
        "mirdita",
        "mireserdhet",
        "faleminderit",
        "ju lutem",
        "si",
        "a",
        "ka",
        "kam",
        "dua",
        "ora",
        "cfare",
        "ku",
        "nuk",
        "eshte",
        "mund",
        "te",
        "per",
        "me",
        "dhe",
        "jam",
        "do",
        "ne",
        "nga",
        "parkim",
        "plazh",
        "dyqan",
        "kodi",
        "dera",
        "dyer",
        "mbrritje",
        "mberritje",
        "largim",
        "shume",
        "mire",
        "natyrisht",
        "po",
        "jo",
    },
    "it": {
        "buongiorno",
        "buonasera",
        "ciao",
        "grazie",
        "per",
        "favore",
        "che",
        "ora",
        "dove",
        "quando",
        "posso",
        "possiamo",
        "vorrei",
        "siamo",
        "sono",
        "il",
        "la",
        "lo",
        "gli",
        "un",
        "una",
        "di",
        "con",
        "non",
        "c",
        "e",
        "ce",
        "arrivo",
        "partenza",
        "parcheggio",
        "spiaggia",
        "negozio",
        "supermercato",
        "chiave",
        "codice",
        "prezzo",
        "camera",
        "appartamento",
    },
    "en": {
        "hello",
        "hi",
        "hey",
        "thanks",
        "thank",
        "you",
        "the",
        "what",
        "is",
        "are",
        "there",
        "where",
        "when",
        "can",
        "could",
        "we",
        "i",
        "a",
        "to",
        "of",
        "for",
        "do",
        "does",
        "how",
        "please",
        "check",
        "in",
        "out",
        "time",
        "parking",
        "beach",
        "shop",
        "near",
        "any",
    },
}

# Each topic: words in a guest message (substring of the normalised text) that bring it up.
# Whole words only: "porta" must not match "portare".
PRIVATE = (
    "wifi",
    "wi-fi",
    "password",
    "door code",
    "access code",
    "the code",
    "key",
    "keys",
    "lockbox",
    "codice",
    "chiave",
    "chiavi",
    "porta",
    "fjalekalim",
    "fjalekalimi",
    "kodi",
    "kodin",
    "dera",
    "deren",
    "dyert",
    "celes",
    "celesi",
)
TOPICS = {
    "checkout": (
        "check-out",
        "check out",
        "checkout",
        "partenza",
        "lasciare",
        "dalja",
        "dalje",
        "largohem",
        "lirimi",
        "lirojme",
        "liroj",
    ),
    "checkin": (
        "check-in",
        "check in",
        "checkin",
        "arrivo",
        "arrivare",
        "arrival",
        "arrive",
        "mberrit",
        "hyrja",
        "hyrje",
        "regjistrim",
    ),
    "parking": ("parking", "parkim", "parcheggio", "parcheg", "makin"),
    "beach": ("beach", "plazh", "spiagg"),
    "shop": (
        "supermarket",
        "shop",
        "store",
        "grocer",
        "dyqan",
        "market",
        "negozio",
        "negozi",
        "supermerc",
        "alimentar",
    ),
}
# What to look for in the guide for each topic.
GUIDE_WORDS = {
    "checkout": ("check-out", "check out", "checkout", "partenza", "dalja", "largimi"),
    "checkin": ("check-in", "check in", "checkin", "arrivo", "mberritja", "hyrja"),
    "parking": ("parking", "parkim", "parcheggio"),
    "beach": ("beach", "plazh", "spiagg"),
    "shop": ("supermarket", "shop", "store", "dyqan", "market", "negozio", "supermerc"),
}

TEXT = {
    "en": {
        "hello": "Hi!",
        "bye": "Anything else, just ask.",
        "checkin_times": "Check-in is from {a} to {b}.",
        "checkin_time": "Check-in is from {a}.",
        "checkout_time": "Check-out is by {a}.",
        "private": "I'll send you the door code and the wifi details before you arrive.",
        "labels": {
            "checkin": "About check-in",
            "checkout": "About check-out",
            "parking": "About parking",
            "beach": "About the beach",
            "shop": "About shops",
        },
        "quoted": '{label}, the guide says (in {language}): "{line}"',
        "names": {"en": "English", "it": "Italian", "sq": "Albanian"},
        "host": "I'll get back to you personally as soon as I can.",
    },
    "it": {
        "hello": "Ciao!",
        "bye": "Per qualsiasi altra cosa, scrivimi pure.",
        "checkin_times": "Il check-in è dalle {a} alle {b}.",
        "checkin_time": "Il check-in è dalle {a}.",
        "checkout_time": "Il check-out è entro le {a}.",
        "private": "Il codice della porta e i dati del wifi te li mando io prima dell'arrivo.",
        "labels": {
            "checkin": "Per il check-in",
            "checkout": "Per il check-out",
            "parking": "Per il parcheggio",
            "beach": "Per la spiaggia",
            "shop": "Per i negozi",
        },
        "quoted": '{label}, nella guida c\'è scritto (in {language}): "{line}"',
        "names": {"en": "inglese", "it": "italiano", "sq": "albanese"},
        "host": "Ti rispondo di persona appena posso.",
    },
    "sq": {
        "hello": "Përshëndetje!",
        "bye": "Për çdo gjë tjetër, më shkruani.",
        "checkin_times": "Check-in është nga ora {a} deri në {b}.",
        "checkin_time": "Check-in është nga ora {a}.",
        "checkout_time": "Check-out është deri në orën {a}.",
        "private": "Kodin e derës dhe të wifi-t do t'jua dërgoj para se të mbërrini.",
        "labels": {
            "checkin": "Për check-in",
            "checkout": "Për check-out",
            "parking": "Për parkimin",
            "beach": "Për plazhin",
            "shop": "Për dyqanet",
        },
        "quoted": '{label}, në udhëzues shkruhet ({language}): "{line}"',
        "names": {"en": "anglisht", "it": "italisht", "sq": "shqip"},
        "host": "Do t'ju përgjigjem vetë sa më shpejt.",
    },
}

TIME = re.compile(r"\b(\d{1,2}[:.]\d{2})\b")


def guess_language(text: str) -> str | None:
    """Count words from each list. None when there is no clue at all."""
    plain = normalise(text)
    words = set(re.findall(r"[a-z]+", plain))
    scores = {code: len(words & vocabulary) for code, vocabulary in WORDS.items()}
    if "ë" in text.lower() or "ç" in text.lower():
        scores["sq"] += 2
    if re.search(r"[èàòù]", text.lower()):
        scores["it"] += 2
    best = max(scores.values())
    if best == 0:
        return None
    leaders = [code for code, score in scores.items() if score == best]
    return "en" if "en" in leaders else leaders[0]


def detect_language(text: str) -> str:
    """The guest's language; ties and no clue give English."""
    return guess_language(text) or "en"


def _mentions_whole(plain: str, words: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", plain) for word in words)


def _sentences(guide: str) -> list[str]:
    pieces = []
    for line in guide.splitlines():
        pieces.extend(part.strip() for part in re.split(r"(?<=[.!?])\s+", line))
    return [piece for piece in pieces if piece]


def _guide_lines(guide: str, topic: str) -> list[str]:
    wanted = GUIDE_WORDS[topic]
    return [s for s in _sentences(guide) if mentions(normalise(s), wanted)][:2]


def _answer(topic: str, guide: str, text: dict) -> str | None:
    lines = _guide_lines(guide, topic)
    if not lines:
        return None
    if topic in ("checkin", "checkout"):
        times = TIME.findall(lines[0])
        if topic == "checkin" and len(times) >= 2:
            return text["checkin_times"].format(a=times[0], b=times[1])
        if topic == "checkin" and times:
            return text["checkin_time"].format(a=times[0])
        if topic == "checkout" and times:
            return text["checkout_time"].format(a=times[0])
    label = text["labels"][topic]
    line = " ".join(lines)
    found = guess_language(line)
    if found is None or text is TEXT[found]:
        return f"{label}: {line}"
    return text["quoted"].format(label=label, language=text["names"][found], line=line)


class OfflineResponder:
    author = AUTHOR

    def respond(self, context: ReplyContext) -> Reply:
        guest = [turn.text for turn in context.history if turn.role == "user"]
        question = guest[-1] if guest else ""
        language = detect_language(question)
        text = TEXT[language]
        plain = normalise(question)

        if needs_owner(question):
            return self._host(language, REASON)
        asked_private = _mentions_whole(plain, PRIVATE)
        answers = []
        for topic, words in TOPICS.items():
            if mentions(plain, words):
                answer = _answer(topic, context.guide, text)
                if answer:
                    answers.append(answer)
        if asked_private:
            answers.append(text["private"])
        if not answers:
            return self._host(language, "The offline answers do not cover this question.")
        reason = (
            "Guest asks for the door code or wifi; offline answers never send them."
            if asked_private
            else ""
        )
        reply = " ".join([text["hello"], *answers, "" if asked_private else text["bye"]]).strip()
        return Reply(language, reply, asked_private, reason, AUTHOR)

    def _host(self, language: str, reason: str) -> Reply:
        text = TEXT[language]
        return Reply(language, f"{text['hello']} {text['host']}", True, reason, AUTHOR)
