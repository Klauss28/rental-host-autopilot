"""Invoice drafts and the income sheet."""

import sqlite3

from fastapi import APIRouter, Depends, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import config
from ..billing import export, income, invoices, sending, tax_rules
from ..billing.providers import ProviderConfigError, get_provider
from ..db import get_db
from .render import page

router = APIRouter()

STATUS_LABELS = {
    "draft": "Draft",
    "approved": "Approved, not sent",
    "sending": "Sending",
    "sent": "Sent",
    "failed": "Refused by the provider",
    "unknown": "Result unclear",
}
LIST_ORDER = ("draft", "approved", "sending", "unknown", "failed", "sent")


def _provider_name() -> str:
    try:
        return get_provider().name
    except ProviderConfigError:
        return "unavailable"


def _list_page(
    request: Request,
    db: sqlite3.Connection,
    focus: int | None = None,
    status_code: int = 200,
    **message: str,
) -> HTMLResponse:
    rows = db.execute(
        """SELECT i.*, b.check_in, b.check_out, b.guest_name, p.name AS property_name
           FROM invoices i JOIN bookings b ON b.id = i.booking_id
           JOIN properties p ON p.id = b.property_id ORDER BY b.check_in DESC, i.id DESC"""
    ).fetchall()
    groups = [(s, [r for r in rows if r["status"] == s]) for s in LIST_ORDER]
    found, individuals = invoices.candidates(db)
    ready = [c for c in found if c.total_cents is not None]
    blocked = [c for c in found if c.total_cents is None]
    existing = focus_total = None
    focus_reason = ""
    if focus is not None:
        existing = next((r for r in rows if r["booking_id"] == focus), None)
        if existing is None:
            try:
                focus_total = invoices.build_draft(db, focus).total_cents
            except invoices.NotInvoiceable as refusal:
                focus_reason = str(refusal)
    return page(
        request,
        "billing/invoices.html",
        status_code=status_code,
        groups=groups,
        labels=STATUS_LABELS,
        ready=ready,
        blocked=blocked,
        individuals=individuals,
        focus=focus,
        focus_total=focus_total,
        focus_reason=focus_reason,
        focus_invoice=existing,
        payment_types=invoices.PAYMENT_TYPES,
        provider=_provider_name(),
        **message,
    )


@router.get("/invoices", response_class=HTMLResponse)
def invoice_list(
    request: Request, booking: int | None = None, db: sqlite3.Connection = Depends(get_db)
):
    return _list_page(request, db, booking)


@router.post("/invoices")
def create_invoice(
    request: Request,
    booking_id: int = Form(...),
    payment_type: str = Form("CASH"),
    db: sqlite3.Connection = Depends(get_db),
):
    try:
        invoice_id = invoices.create_draft(db, booking_id, payment_type)
    except invoices.InvoiceError as refusal:
        return _list_page(request, db, booking_id, 409, error=str(refusal))
    return RedirectResponse(f"/invoices/{invoice_id}", status_code=303)


def _detail(
    request: Request, db: sqlite3.Connection, invoice_id: int, status_code: int = 200, **message
) -> HTMLResponse:
    invoice = invoices.get_invoice(db, invoice_id)
    if invoice is None:
        return page(
            request,
            "billing/invoice_missing.html",
            status_code=404,
            error="This invoice does not exist.",
        )
    lines = invoices.stored_lines(db, invoice_id)
    open_state = invoice["status"] in ("draft", "approved", "failed")
    fresh = invoices.freshness(db, invoice) if open_state else None
    final_state = invoice["status"] in ("sent", "sending", "unknown")
    changed_after = invoices.freshness(db, invoice) if final_state else None
    free_extras: list[str] = []
    if open_state:
        try:
            free_extras = invoices.build_draft(db, invoice["booking_id"]).free_extras
        except invoices.NotInvoiceable:
            pass
    is_test = invoice["provider"] == "fake" or str(invoice["fiscal_ref"] or "").startswith("TEST-")
    return page(
        request,
        "billing/invoice.html",
        status_code=status_code,
        invoice=invoice,
        lines=lines,
        rate_totals=invoices.rate_totals(lines),
        fresh=fresh,
        free_extras=free_extras,
        changed_after=changed_after,
        labels=STATUS_LABELS,
        payment_types=invoices.PAYMENT_TYPES,
        needs_check=sending.needs_check(invoice),
        provider=_provider_name(),
        is_test=is_test,
        **message,
    )


@router.get("/invoices/{invoice_id}", response_class=HTMLResponse)
def invoice_detail(request: Request, invoice_id: int, db: sqlite3.Connection = Depends(get_db)):
    return _detail(request, db, invoice_id)


def _step(request: Request, db: sqlite3.Connection, invoice_id: int, action, *args):
    try:
        action(db, invoice_id, *args)
    except invoices.InvoiceError as refusal:
        return _detail(request, db, invoice_id, 409, error=str(refusal))
    return RedirectResponse(f"/invoices/{invoice_id}", status_code=303)


@router.post("/invoices/{invoice_id}/approve")
def approve(request: Request, invoice_id: int, db: sqlite3.Connection = Depends(get_db)):
    return _step(request, db, invoice_id, invoices.approve)


@router.post("/invoices/{invoice_id}/draft")
def back_to_draft(request: Request, invoice_id: int, db: sqlite3.Connection = Depends(get_db)):
    return _step(request, db, invoice_id, invoices.back_to_draft)


@router.post("/invoices/{invoice_id}/rebuild")
def rebuild(
    request: Request,
    invoice_id: int,
    payment_type: str = Form(""),
    db: sqlite3.Connection = Depends(get_db),
):
    return _step(request, db, invoice_id, invoices.rebuild, payment_type or None)


@router.post("/invoices/{invoice_id}/send")
def send(request: Request, invoice_id: int, db: sqlite3.Connection = Depends(get_db)):
    return _step(request, db, invoice_id, sending.send)


@router.post("/invoices/{invoice_id}/reference")
def record_reference(
    request: Request,
    invoice_id: int,
    reference: str = Form(""),
    db: sqlite3.Connection = Depends(get_db),
):
    return _step(request, db, invoice_id, sending.record_reference, reference)


@router.post("/invoices/{invoice_id}/not-sent")
def mark_not_sent(request: Request, invoice_id: int, db: sqlite3.Connection = Depends(get_db)):
    return _step(request, db, invoice_id, sending.mark_not_sent)


def _choice(db: sqlite3.Connection, host: str | None, year: str | None):
    """The host and year to show; bad or missing values fall back to the first host and year."""
    all_hosts = income.hosts(db)
    chosen = None
    if host and host.isdigit():
        chosen = next((h for h in all_hosts if h["id"] == int(host)), None)
    if chosen is None and all_hosts:
        chosen = all_hosts[0]
    this_year = config.today().year
    chosen_year = this_year
    if year and year.isdigit() and 2000 <= int(year) <= 2100:
        chosen_year = int(year)
    return all_hosts, chosen, chosen_year


@router.get("/income", response_class=HTMLResponse)
def income_page(
    request: Request,
    host: str | None = None,
    year: str | None = None,
    db: sqlite3.Connection = Depends(get_db),
):
    all_hosts, chosen, chosen_year = _choice(db, host, year)
    sheet = income.build_sheet(db, chosen["id"], chosen_year) if chosen else None
    years = income.years_with_data(db, chosen["id"], config.today().year) if chosen else []
    if chosen_year not in years:
        years = sorted({*years, chosen_year}, reverse=True)
    return page(
        request,
        "billing/income.html",
        hosts=all_hosts,
        chosen=chosen,
        year=chosen_year,
        years=years,
        sheet=sheet,
        declaration_line=tax_rules.DIVA_DECLARATION_LINE_CENTS,
        diva_rate=tax_rules.DIVA_RATE_PERCENT,
    )


def _download(db: sqlite3.Connection, host: str | None, year: str | None, kind: str) -> Response:
    _, chosen, chosen_year = _choice(db, host, year)
    if chosen is None:
        return Response("There is no host yet.", status_code=404, media_type="text/plain")
    sheet = income.build_sheet(db, chosen["id"], chosen_year)
    name = f"income-host{chosen['id']}-{chosen_year}.{kind}"
    if kind == "csv":
        body, media = export.to_csv(sheet), "text/csv; charset=utf-8"
    else:
        body = export.to_xlsx(sheet)
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(
        body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


@router.get("/income/export.csv")
def income_csv(
    host: str | None = None, year: str | None = None, db: sqlite3.Connection = Depends(get_db)
):
    return _download(db, host, year, "csv")


@router.get("/income/export.xlsx")
def income_xlsx(
    host: str | None = None, year: str | None = None, db: sqlite3.Connection = Depends(get_db)
):
    return _download(db, host, year, "xlsx")
