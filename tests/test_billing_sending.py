import inspect
import json
import logging

import httpx
import pytest

from hostpilot.billing import invoices as inv
from hostpilot.billing import providers, sending
from hostpilot.billing.providers import (
    EasyPosProvider,
    FakeProvider,
    InvoiceDoc,
    ProviderResult,
)
from test_billing_support import add_booking, add_extra, add_host, add_property, seeded_file  # noqa: F401

TOKEN = "SECRET-TOKEN-0000"

pytestmark = pytest.mark.usefixtures("seeded_file")


def make_provider(handler):
    return EasyPosProvider(TOKEN, "demo-app", httpx.MockTransport(handler))


def reply(status, body=None, raw=None):
    def handler(request):
        if raw is not None:
            return httpx.Response(status, content=raw)
        return httpx.Response(status, json=body)

    return handler


@pytest.fixture
def approved(db):
    """An approved invoice: 3 nights in August 2026, 1,452,000 room and a 2 x 968.00 sunbed."""
    host = add_host(db)
    prop = add_property(db, host, "accommodation")
    booking = add_booking(
        db, prop, "2026-08-10", "2026-08-13", currency="EUR", room=15000, rate="96.8"
    )
    add_extra(db, booking, "sunbed", "Sunbed", 2, 1000, "2026-08-11")
    invoice_id = inv.create_draft(db, booking, "CARD")
    inv.approve(db, invoice_id)
    return invoice_id


def status(db, invoice_id):
    return inv.get_invoice(db, invoice_id)


def test_fake_provider_sends_nothing_and_returns_a_test_reference(db, approved):
    assert sending.send(db, approved, FakeProvider()) == "sent"
    row = status(db, approved)
    assert row["status"] == "sent"
    assert row["fiscal_ref"].startswith("TEST-")
    assert row["provider"] == "fake"


def test_default_provider_is_the_fake_one(db, approved):
    assert sending.send(db, approved) == "sent"
    assert status(db, approved)["fiscal_ref"].startswith("TEST-")


def test_only_an_approved_invoice_is_sent(db):
    host = add_host(db)
    booking = add_booking(db, add_property(db, host), "2026-08-10", "2026-08-12")
    draft = inv.create_draft(db, booking, "CASH")
    with pytest.raises(inv.InvoiceError, match="approved"):
        sending.send(db, draft, FakeProvider())


def test_sending_twice_calls_the_provider_once(db, approved):
    calls = []

    class Counting(FakeProvider):
        def register(self, invoice):
            calls.append(invoice.doc_id)
            return super().register(invoice)

    sending.send(db, approved, Counting())
    with pytest.raises(inv.InvoiceError, match="never sent twice"):
        sending.send(db, approved, Counting())
    assert len(calls) == 1


def test_a_second_tab_during_the_call_is_refused(db, approved):
    """The invoice is already 'sending' and committed while the provider is being called."""
    from hostpilot.db import connect

    calls, second = [], []

    class Reentrant(FakeProvider):
        def register(self, invoice):
            calls.append(1)
            other = connect()
            try:
                sending.send(other, approved, FakeProvider())
            except inv.InvoiceError as refusal:
                second.append(str(refusal))
            finally:
                other.close()
            return super().register(invoice)

    sending.send(db, approved, Reentrant())
    assert len(calls) == 1
    assert second and "never sent twice" in second[0]


def test_a_stale_invoice_is_not_sent(db, approved):
    booking = status(db, approved)["booking_id"]
    with db:
        db.execute("UPDATE bookings SET room_total_cents = 16000 WHERE id = ?", (booking,))
    with pytest.raises(inv.InvoiceError, match="changed after this draft"):
        sending.send(db, approved, FakeProvider())
    assert status(db, approved)["status"] == "approved"


def test_easypos_request_shape_and_success(db, approved):
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"fic": "FIC-123"})

    assert sending.send(db, approved, make_provider(handler)) == "sent"
    (request,) = seen
    assert (
        str(request.url) == "https://api.dev.easypos.al/fiscalisation-service/v1/invoice/register"
    )
    assert request.method == "POST"
    assert request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["integration-app"] == "demo-app"
    body = request.content.decode()
    row = status(db, approved)
    assert json.loads(body) == {
        "docId": row["doc_id"],
        "articles": [
            {
                "articleId": "1",
                "name": "Room - 3 nights",
                "vatCode": "E",
                "price": 4840.0,
                "units": 3,
                "soldIn": "XPP",
            },
            {
                "articleId": "2",
                "name": "Sunbed",
                "vatCode": "B",
                "price": 968.0,
                "units": 2,
                "soldIn": "XPP",
            },
        ],
        "payment": [{"type": "CARD", "amount": 16456.0}],
    }
    # Written with two decimals, not through a float.
    assert '"price": 4840.00,' in body and '"price": 968.00,' in body
    assert '"amount": 16456.00}' in body
    assert (row["status"], row["fiscal_ref"], row["provider"]) == ("sent", "FIC-123", "easypos")


def test_units_and_price_when_the_quantity_does_not_divide():
    doc = InvoiceDoc(
        "doc-1",
        "CASH",
        10000,
        [inv.Line("room", "Room - 3 nights", 3, 20, 10000, 8333, 1667)],
    )
    article = json.loads(EasyPosProvider(TOKEN, "a").build_body(doc))["articles"][0]
    assert (article["units"], article["price"]) == (1, 100.0)
    assert '"price": 100.00,' in EasyPosProvider(TOKEN, "a").build_body(doc)


def test_amounts_with_odd_cents_have_no_float_noise():
    doc = InvoiceDoc("d", "CASH", 1_000_005, [inv.Line("x", "A", 1, 0, 1_000_005, 1_000_005, 0)])
    body = EasyPosProvider(TOKEN, "a").build_body(doc)
    assert '"price": 10000.05,' in body and '"amount": 10000.05}' in body


def test_a_description_that_looks_like_a_marker_is_left_alone():
    doc = InvoiceDoc("d", "CASH", 100, [inv.Line("x", '"0"', 1, 0, 100, 100, 0)])
    assert json.loads(EasyPosProvider(TOKEN, "a").build_body(doc))["articles"][0]["name"] == '"0"'


@pytest.mark.parametrize("code", [400, 401, 403, 422])
def test_a_clear_refusal_is_failed_and_can_be_sent_again_with_the_same_doc_id(db, approved, code):
    docs = []

    def handler(request):
        docs.append(json.loads(request.content)["docId"])
        if len(docs) == 1:
            return httpx.Response(code, json={"message": "VAT code not accepted"})
        return httpx.Response(200, json={"fic": "FIC-2"})

    assert sending.send(db, approved, make_provider(handler)) == "failed"
    row = status(db, approved)
    assert row["status"] == "failed"
    assert f"HTTP {code}" in row["error"] and "VAT code not accepted" in row["error"]
    inv.back_to_draft(db, approved)
    inv.approve(db, approved)
    assert sending.send(db, approved, make_provider(handler)) == "sent"
    assert docs[0] == docs[1] == row["doc_id"]


@pytest.mark.parametrize(
    "handler",
    [
        reply(500, {"message": "boom"}),
        reply(503, {}),
        reply(408, {}),
        reply(302, {}),
        reply(200, {}),
        reply(200, {"fic": ""}),
        reply(200, {"fic": "   "}),
        reply(200, {"fic": 12345}),
        reply(200, {"fic": None}),
        reply(200, ["fic"]),
        reply(200, raw=b"<html>not json</html>"),
        reply(200, raw=b""),
    ],
)
def test_anything_unclear_is_unknown(db, approved, handler):
    assert sending.send(db, approved, make_provider(handler)) == "unknown"
    row = status(db, approved)
    assert row["status"] == "unknown" and row["fiscal_ref"] is None
    assert sending.needs_check(row)


@pytest.mark.parametrize(
    "error",
    [
        httpx.ReadTimeout("slow"),
        httpx.WriteTimeout("slow"),
        httpx.RemoteProtocolError("closed"),
        httpx.ReadError("reset"),
    ],
)
def test_timeout_and_broken_connection_are_unknown(db, approved, error):
    def handler(request):
        raise error

    assert sending.send(db, approved, make_provider(handler)) == "unknown"


def test_a_connection_that_never_opened_is_a_clear_failure(db, approved):
    def handler(request):
        raise httpx.ConnectError("no route")

    assert sending.send(db, approved, make_provider(handler)) == "failed"


def test_an_unexpected_exception_in_a_provider_is_unknown(db, approved):
    class Broken(FakeProvider):
        def register(self, invoice):
            raise RuntimeError("bug")

    assert sending.send(db, approved, Broken()) == "unknown"


def test_redirects_are_not_followed(db, approved):
    hits = []

    def handler(request):
        hits.append(str(request.url))
        return httpx.Response(307, headers={"location": "https://evil.example/steal"})

    assert sending.send(db, approved, make_provider(handler)) == "unknown"
    assert len(hits) == 1


def test_no_code_for_21_percent_is_refused_before_any_call(demo_db):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"fic": "x"})

    invoice_id = inv.create_draft(demo_db, 5, "CASH")
    inv.approve(demo_db, invoice_id)
    with pytest.raises(inv.InvoiceError, match="21% VAT.*has to confirm|no code"):
        sending.send(demo_db, invoice_id, make_provider(handler))
    assert calls == []
    assert status(demo_db, invoice_id)["status"] == "approved"


def test_token_and_body_never_reach_logs_or_the_page_data(db, approved, caplog):
    caplog.set_level(logging.DEBUG)

    def handler(request):
        return httpx.Response(500, content=f"echo {TOKEN} Room - 3 nights".encode())

    sending.send(db, approved, make_provider(handler))
    row = status(db, approved)
    assert TOKEN not in (row["error"] or "")
    assert TOKEN not in caplog.text and "Room - 3 nights" not in caplog.text
    assert "Room - 3 nights" not in (row["error"] or "")


def test_the_provider_address_cannot_be_changed(monkeypatch):
    assert list(inspect.signature(EasyPosProvider).parameters) == ["token", "app", "transport"]
    for name in ("EASYPOS_BASE", "EASYPOS_URL", "EASYPOS_BASE_URL", "HOSTPILOT_PROVIDER_URL"):
        monkeypatch.setenv(name, "https://api.easypos.al/prod")
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(200, json={"fic": "x"})

    doc = InvoiceDoc("d", "CASH", 100, [inv.Line("x", "A", 1, 0, 100, 100, 0)])
    make_provider(handler).register(doc)
    assert seen == ["api.dev.easypos.al"]
    assert providers.EASYPOS_BASE == "https://api.dev.easypos.al/fiscalisation-service/v1"


def test_provider_choice_from_the_environment(monkeypatch):
    assert providers.get_provider().name == "fake"
    monkeypatch.setenv("HOSTPILOT_PROVIDER", "easypos")
    with pytest.raises(providers.ProviderConfigError, match="EASYPOS_TOKEN"):
        providers.get_provider()
    monkeypatch.setenv("EASYPOS_TOKEN", TOKEN)
    monkeypatch.setenv("EASYPOS_APP", "demo-app")
    assert providers.get_provider().name == "easypos"
    monkeypatch.setenv("HOSTPILOT_PROVIDER", "production")
    with pytest.raises(providers.ProviderConfigError):
        providers.get_provider()


def test_a_provider_that_is_not_set_up_refuses_before_sending(db, approved, monkeypatch):
    monkeypatch.setenv("HOSTPILOT_PROVIDER", "easypos")
    with pytest.raises(inv.InvoiceError, match="EASYPOS_TOKEN"):
        sending.send(db, approved)
    assert status(db, approved)["status"] == "approved"


def test_unknown_can_be_settled_with_a_typed_reference(db, approved):
    sending.send(db, approved, make_provider(reply(500, {})))
    sending.record_reference(db, approved, "  FIC-777 ")
    row = status(db, approved)
    assert (row["status"], row["fiscal_ref"], row["provider"]) == ("sent", "FIC-777", "manual")
    with pytest.raises(inv.InvoiceError):
        sending.record_reference(db, approved, "FIC-778")


def test_unknown_can_be_marked_as_not_sent_and_then_sent_again(db, approved):
    sending.send(db, approved, make_provider(reply(500, {})))
    sending.mark_not_sent(db, approved)
    assert status(db, approved)["status"] == "failed"
    inv.back_to_draft(db, approved)
    inv.approve(db, approved)
    assert sending.send(db, approved, FakeProvider()) == "sent"


@pytest.mark.parametrize("reference", ["", "   ", "x" * 101, "a\nb"])
def test_a_bad_reference_is_refused(db, approved, reference):
    sending.send(db, approved, make_provider(reply(500, {})))
    with pytest.raises(inv.InvoiceError, match="reference"):
        sending.record_reference(db, approved, reference)
    assert status(db, approved)["status"] == "unknown"


def test_a_crash_left_in_sending_is_treated_as_unknown(db, approved):
    with db:
        db.execute(
            "UPDATE invoices SET status = 'sending', sent_at = '2020-01-01T00:00:00+01:00' "
            "WHERE id = ?",
            (approved,),
        )
    assert sending.needs_check(status(db, approved))
    with pytest.raises(inv.InvoiceError, match="never sent twice"):
        sending.send(db, approved, FakeProvider())
    sending.mark_not_sent(db, approved)
    assert status(db, approved)["status"] == "failed"


def test_a_send_in_progress_cannot_be_settled_by_hand(db, approved):
    with db:
        db.execute(
            "UPDATE invoices SET status = 'sending', sent_at = ? WHERE id = ?",
            (sending._now(), approved),
        )
    assert not sending.needs_check(status(db, approved))
    with pytest.raises(inv.InvoiceError, match="does not wait"):
        sending.record_reference(db, approved, "FIC-1")
    with pytest.raises(inv.InvoiceError, match="does not wait"):
        sending.mark_not_sent(db, approved)


def test_result_that_arrives_after_a_manual_settlement_changes_nothing(db, approved):
    with db:
        db.execute(
            "UPDATE invoices SET status = 'sent', fiscal_ref = 'BY-HAND' WHERE id = ?", (approved,)
        )
    sending._finish(db, approved, ProviderResult("failed", None, "late"))
    row = status(db, approved)
    assert (row["status"], row["fiscal_ref"]) == ("sent", "BY-HAND")


def test_the_client_ignores_proxy_settings_from_the_environment(db, approved, monkeypatch):
    seen = {}
    real = httpx.Client

    def spy(**kwargs):
        seen.update(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(providers.httpx, "Client", spy)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example.test:3128")
    sending.send(db, approved, make_provider(reply(200, {"fic": "F"})))
    assert seen["trust_env"] is False and seen["follow_redirects"] is False
