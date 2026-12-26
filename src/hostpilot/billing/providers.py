"""Where an approved invoice goes. This app never signs or numbers a fiscal invoice itself.

`FakeProvider` sends nothing. `EasyPosProvider` talks to the development address of the
certified provider easyPos and to nothing else: the address is a constant, there is no setting
that opens production.

The easyPos request shape (POST {base}/invoice/register, bearer token, `integration-app`
header, `docId`, `articles`, `payment`, success field `fic`) was taken from the provider's public
Postman collection. It was NOT run against their server, because access has to be requested. The
payment type codes and the article id format are our guess until it is tried with test access.
"""

import json
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

import httpx

from .. import config
from .invoices import Line

EASYPOS_BASE = "https://api.dev.easypos.al/fiscalisation-service/v1"
EASYPOS_VAT_CODES = {0: "A", 20: "B", 10: "D", 6: "E"}
SOLD_IN = "XPP"  # the only unit code seen in the provider's examples
TIMEOUT = httpx.Timeout(15.0)

Outcome = Literal["sent", "failed", "unknown"]


class ProviderConfigError(Exception):
    """The chosen provider cannot be used. The message is a sentence for the host."""


@dataclass(frozen=True)
class InvoiceDoc:
    doc_id: str
    payment_type: str
    total_cents: int
    lines: Sequence[Line]


@dataclass(frozen=True)
class ProviderResult:
    outcome: Outcome
    reference: str | None = None
    message: str = ""


class InvoiceProvider(Protocol):
    name: str

    def validate(self, invoice: InvoiceDoc) -> str | None:
        """A reason why this provider cannot take the invoice, or None. Makes no call."""
        ...

    def register(self, invoice: InvoiceDoc) -> ProviderResult: ...


class FakeProvider:
    name = "fake"

    def validate(self, invoice: InvoiceDoc) -> str | None:
        return None

    def register(self, invoice: InvoiceDoc) -> ProviderResult:
        return ProviderResult("sent", f"TEST-{invoice.doc_id[:8].upper()}", "Test only.")


def _units_and_price(line: Line) -> tuple[int, int]:
    """price x units must equal the line total exactly."""
    if line.quantity > 0 and line.gross_cents % line.quantity == 0:
        return line.quantity, line.gross_cents // line.quantity
    return 1, line.gross_cents


def _amount(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}{whole}.{part:02d}"


def _safe_text(value: object, limit: int = 200) -> str:
    text = value if isinstance(value, str) else ""
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text).split())[:limit]


class EasyPosProvider:
    name = "easypos"

    def __init__(self, token: str, app: str, transport: httpx.BaseTransport | None = None) -> None:
        self._token = token
        self._app = app
        self._transport = transport

    def validate(self, invoice: InvoiceDoc) -> str | None:
        for line in invoice.lines:
            if line.vat_percent not in EASYPOS_VAT_CODES:
                return (
                    f"The line '{line.description}' has {line.vat_percent}% VAT. easyPos has "
                    "published no code for that rate, so nothing was sent. The provider has to "
                    "confirm the code first."
                )
        return None

    def build_body(self, invoice: InvoiceDoc) -> str:
        """The JSON text. Amounts are written from whole cents, never through a float."""
        marker = secrets.token_hex(8)
        amounts: dict[str, str] = {}

        def money(cents: int) -> str:
            key = f"{marker}{len(amounts)}"
            amounts[key] = _amount(cents)
            return key

        articles = []
        for position, line in enumerate(invoice.lines, start=1):
            units, price = _units_and_price(line)
            articles.append(
                {
                    "articleId": str(position),
                    "name": line.description,
                    "vatCode": EASYPOS_VAT_CODES[line.vat_percent],
                    "price": money(price),
                    "units": units,
                    "soldIn": SOLD_IN,
                }
            )
        document = {
            "docId": invoice.doc_id,
            "articles": articles,
            "payment": [{"type": invoice.payment_type, "amount": money(invoice.total_cents)}],
        }
        text = json.dumps(document, ensure_ascii=False)
        for key, value in amounts.items():
            text = text.replace(f'"{key}"', value)
        return text

    def register(self, invoice: InvoiceDoc) -> ProviderResult:
        refusal = self.validate(invoice)
        if refusal:
            return ProviderResult("failed", None, refusal)
        headers = {
            "Authorization": f"Bearer {self._token}",
            "integration-app": self._app,
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(
                timeout=TIMEOUT,
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            ) as client:
                response = client.post(
                    f"{EASYPOS_BASE}/invoice/register",
                    content=self.build_body(invoice).encode("utf-8"),
                    headers=headers,
                )
        except httpx.ConnectError:
            return ProviderResult(
                "failed", None, "Could not connect to the provider. Nothing left."
            )
        except httpx.TimeoutException:
            return ProviderResult("unknown", None, "The provider did not answer in time.")
        except httpx.HTTPError:
            return ProviderResult("unknown", None, "The connection broke during the request.")
        return self._read(response)

    @staticmethod
    def _read(response: httpx.Response) -> ProviderResult:
        code = response.status_code
        try:
            data = response.json()
        except ValueError:
            data = None
        if 200 <= code < 300:
            fic = data.get("fic") if isinstance(data, dict) else None
            if isinstance(fic, str) and fic.strip() and len(fic) <= 200:
                return ProviderResult("sent", fic.strip(), "The provider registered the invoice.")
            return ProviderResult("unknown", None, "The provider's answer could not be read.")
        if 400 <= code < 500 and code != 408:
            detail = _safe_text(data.get("message") if isinstance(data, dict) else None)
            text = f"The provider refused the invoice (HTTP {code})."
            return ProviderResult("failed", None, f"{text} {detail}".strip())
        return ProviderResult(
            "unknown", None, f"The provider answered with HTTP {code}; the result is unclear."
        )


# Tests put a mock transport here; nothing in the app sets it.
http_transport: httpx.BaseTransport | None = None


def get_provider() -> InvoiceProvider:
    chosen = (config.get("HOSTPILOT_PROVIDER") or "fake").lower()
    if chosen == "fake":
        return FakeProvider()
    if chosen == "easypos":
        token, app = config.get("EASYPOS_TOKEN"), config.get("EASYPOS_APP")
        if not token or not app:
            raise ProviderConfigError(
                "easyPos is chosen, but EASYPOS_TOKEN or EASYPOS_APP is not set."
            )
        return EasyPosProvider(token, app, http_transport)
    raise ProviderConfigError("HOSTPILOT_PROVIDER must be 'fake' or 'easypos'.")
