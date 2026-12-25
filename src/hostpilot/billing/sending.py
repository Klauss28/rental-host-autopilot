"""Sending an approved invoice, and what the host does when the answer is unclear.

The invoice moves to 'sending' in its own committed step before the provider is called. A second
click, or a second tab, finds it already moved and is refused. A crash leaves 'sending' behind;
after a short time that is treated like 'unknown'. Nothing here is ever sent twice by itself.
"""

import re
import sqlite3
from datetime import datetime, timedelta

from .. import config
from .invoices import InvoiceError, load, require_fresh, stored_lines
from .providers import InvoiceDoc, InvoiceProvider, ProviderConfigError, ProviderResult
from .providers import get_provider as default_provider

SENDING_GRACE = timedelta(minutes=2)
MAX_REFERENCE = 100


def _now() -> str:
    return config.now().isoformat(timespec="seconds")


def needs_check(invoice: sqlite3.Row) -> bool:
    """True when the host has to ask the provider what happened to this invoice."""
    if invoice["status"] == "unknown":
        return True
    if invoice["status"] != "sending":
        return False
    try:
        started = datetime.fromisoformat(invoice["sent_at"])
    except (TypeError, ValueError):
        return True
    return config.now() - started > SENDING_GRACE


def send(db: sqlite3.Connection, invoice_id: int, provider: InvoiceProvider | None = None) -> str:
    """Send an approved invoice once. Returns the new status; refusals raise InvoiceError."""
    invoice = load(db, invoice_id)
    if invoice["status"] != "approved":
        if invoice["status"] in ("sending", "sent", "unknown"):
            raise InvoiceError(
                "This invoice was already sent, or a send is in progress. It is never sent twice."
            )
        raise InvoiceError("Only an approved invoice can be sent.")
    require_fresh(db, invoice)
    if provider is None:
        try:
            provider = default_provider()
        except ProviderConfigError as problem:
            raise InvoiceError(str(problem)) from None
    doc = InvoiceDoc(
        invoice["doc_id"],
        invoice["payment_type"],
        invoice["total_cents"],
        stored_lines(db, invoice_id),
    )
    reason = provider.validate(doc)
    if reason:
        raise InvoiceError(reason)

    with db:
        moved = db.execute(
            "UPDATE invoices SET status = 'sending', sent_at = ?, provider = ?, error = NULL "
            "WHERE id = ? AND status = 'approved'",
            (_now(), provider.name, invoice_id),
        )
    if moved.rowcount != 1:
        raise InvoiceError("This invoice is already being sent. It is never sent twice.")

    try:
        result = provider.register(doc)
    except Exception:
        result = ProviderResult("unknown", None, "The send ended in an unexpected error.")
    return _finish(db, invoice_id, result)


def _finish(db: sqlite3.Connection, invoice_id: int, result: ProviderResult) -> str:
    with db:
        if result.outcome == "sent" and result.reference:
            db.execute(
                "UPDATE invoices SET status = 'sent', fiscal_ref = ?, sent_at = ?, error = NULL "
                "WHERE id = ? AND status = 'sending'",
                (result.reference, _now(), invoice_id),
            )
            return "sent"
        if result.outcome == "failed":
            db.execute(
                "UPDATE invoices SET status = 'failed', error = ? "
                "WHERE id = ? AND status = 'sending'",
                (result.message or "The provider refused the invoice.", invoice_id),
            )
            return "failed"
        db.execute(
            "UPDATE invoices SET status = 'unknown', error = ? WHERE id = ? AND status = 'sending'",
            (result.message or "The result is unclear.", invoice_id),
        )
    return "unknown"


def _check_needed(db: sqlite3.Connection, invoice_id: int) -> sqlite3.Row:
    invoice = load(db, invoice_id)
    if not needs_check(invoice):
        raise InvoiceError("This invoice does not wait for a check with the provider.")
    return invoice


def record_reference(db: sqlite3.Connection, invoice_id: int, reference: str) -> None:
    """The host asked the provider and typed the fiscal reference it gave."""
    reference = (reference or "").strip()
    if not reference or len(reference) > MAX_REFERENCE or re.search(r"[\x00-\x1f\x7f]", reference):
        raise InvoiceError("Type the reference exactly as the provider shows it.")
    invoice = _check_needed(db, invoice_id)
    with db:
        moved = db.execute(
            "UPDATE invoices SET status = 'sent', fiscal_ref = ?, sent_at = ?, "
            "provider = 'manual', "
            "error = NULL WHERE id = ? AND status = ?",
            (reference, _now(), invoice_id, invoice["status"]),
        )
    if moved.rowcount != 1:
        raise InvoiceError("The invoice changed in the meantime. Reload the page.")


def mark_not_sent(db: sqlite3.Connection, invoice_id: int) -> None:
    """The host asked the provider and it has no such invoice."""
    invoice = _check_needed(db, invoice_id)
    with db:
        moved = db.execute(
            "UPDATE invoices SET status = 'failed', error = ? WHERE id = ? AND status = ?",
            (
                "You checked with the provider: it has no such invoice.",
                invoice_id,
                invoice["status"],
            ),
        )
    if moved.rowcount != 1:
        raise InvoiceError("The invoice changed in the meantime. Reload the page.")
