"""Messages only the host may answer: price, discount, refund, cancellation, date changes, early
check-in. Checked in code for every responder, so it does not depend on the model flagging them.
A false match only costs a draft, so the list is wide on purpose."""

import re
import unicodedata

REASON = (
    "The guest writes about price, payment, a refund, a cancellation or a change of dates. "
    "Only you can agree to that."
)

# Normalised words (no accents, lower case). A word of the list may start a word of the text.
WORDS = (
    # English
    "discount",
    "refund",
    "cancel",
    "price",
    "pricing",
    "cost",
    "cheap",
    "money back",
    "money",
    "pay",
    "fee",
    "charge",
    "deposit",
    "reimburs",
    "compensat",
    "reduc",
    "lower the",
    "less money",
    "free of charge",
    "change the date",
    "change date",
    "change my date",
    "change our date",
    "change the booking",
    "change my booking",
    "change my reservation",
    "reschedul",
    "postpone",
    "extend",
    "extra night",
    "early",
    "earlier",
    "late check",
    "late arrival",
    "stay longer",
    "leave later",
    "move my",
    "move our",
    "shorten",
    "another date",
    "other dates",
    "different date",
    # Italian
    "sconto",
    "scontar",
    "rimbors",
    "annull",
    "disdire",
    "disdett",
    "prezzo",
    "prezzi",
    "costo",
    "costi",
    "costa",
    "tariffa",
    "pagare",
    "pagamento",
    "pago",
    "paghiamo",
    "caparra",
    "penale",
    "compens",
    "restitu",
    "soldi",
    "meno",
    "economic",
    "anticip",
    "posticip",
    "prolung",
    "spostare",
    "spostiamo",
    "cambiare la data",
    "cambiare data",
    "cambio data",
    "cambio la data",
    "cambiare la prenot",
    "modificare la prenot",
    "modifica la prenot",
    "prima delle",
    "prima del check",
    "piu tardi",
    "piu presto",
    "arrivare prima",
    "partire dopo",
    "restare di piu",
    "notte in piu",
    "notti in piu",
    # Albanian
    "zbritje",
    "zbrit",
    "ulje",
    "ulet",
    "uli",
    "me lire",
    "me te lire",
    "lire",
    "cmim",
    "kosto",
    "tarif",
    "paguaj",
    "pagoj",
    "pagese",
    "pages",
    "para ",
    "paret",
    "parat",
    "depozit",
    "kompensim",
    "demshperblim",
    "rimburs",
    "kthim",
    "kthe",
    "anulim",
    "anuloj",
    "anulo",
    "anulohet",
    "refuzoj",
    "ndrysho",
    "ndryshoj",
    "ndryshim",
    "shtyj",
    "shtyrje",
    "zgjat",
    "zgjatje",
    "me heret",
    "heret",
    "me vone",
    "vone",
    "nje nate",
    "nate shtese",
    "ndrysh",
)


def normalise(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(char for char in plain if not unicodedata.combining(char))
    return " " + re.sub(r"\s+", " ", plain) + " "


def mentions(plain: str, words: tuple[str, ...]) -> bool:
    """A word of the list starts a word of the text (stems like "parkim" match "parkimi")."""
    return any(re.search(rf"\b{re.escape(word)}", plain) for word in words)


def needs_owner(text: str) -> bool:
    return mentions(normalise(text), WORDS)
