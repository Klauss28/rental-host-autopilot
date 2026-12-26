import re

import httpx
import pytest

from hostpilot.billing import providers
from test_billing_support import add_booking, add_host, add_property, seeded_file  # noqa: F401

LINE = "Check the tax rules with your accountant before you use this."

pytestmark = pytest.mark.usefixtures("seeded_file")


def make_invoice(client, booking_id=5, approve=False):
    response = client.post(
        "/invoices",
        data={"booking_id": booking_id, "payment_type": "CASH"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    path = response.headers["location"]
    if approve:
        assert client.post(f"{path}/approve", follow_redirects=False).status_code == 303
    return path


def assert_page_is_safe(html):
    assert "<script" not in html.lower()
    assert " style=" not in html.lower()
    assert not re.search(r"\son[a-z]+=", html.lower())


def test_list_shows_ready_blocked_and_individuals(demo_db, client):
    html = client.get("/invoices").text
    assert LINE in html
    assert "Test mode" in html and "not fiscal invoices" in html
    assert "Demo Elira" in html and "Review and draft" in html
    assert "no price" in html
    assert "Demo Mira (individual)" in html and "DIVA" in html
    assert_page_is_safe(html)


def test_booking_parameter_offers_a_draft_or_the_reason(demo_db, client):
    html = client.get("/invoices?booking=5").text
    assert "27,200.00 ALL" in html and "Draft the invoice" in html
    assert 'for="payment_type"' in html
    assert "no price" in client.get("/invoices?booking=7").text
    assert "individual host" in client.get("/invoices?booking=1").text
    assert "does not exist" in client.get("/invoices?booking=999").text


def test_draft_page_shows_lines_totals_sender_and_test_mode(demo_db, client):
    path = make_invoice(client)
    html = client.get(path).text
    assert LINE in html
    assert "Room - 2 nights (30-31 Dec 2026)" in html and "Room - 2 nights (1-2 Jan 2027)" in html
    assert "9,433.96 ALL" in html and "909.09 ALL" in html  # net 6%, VAT 10%
    assert "27,200.00 ALL" in html
    assert "Demo Guesthouse shpk" in html and "L00000000X" in html
    assert "Test mode" in html and "not a fiscal invoice" in html
    assert_page_is_safe(html)


def test_eur_reference_is_shown(demo_db, client):
    html = client.get(make_invoice(client, 4)).text
    assert "150.00 EUR" in html and "96.8 ALL per EUR" in html


def test_the_whole_path_with_redirects_and_a_test_reference(demo_db, client):
    path = make_invoice(client, approve=True)
    sent = client.post(f"{path}/send", follow_redirects=False)
    assert sent.status_code == 303 and sent.headers["location"] == path
    html = client.get(path).text
    assert "TEST-" in html and "not a fiscal invoice" in html
    again = client.post(f"{path}/send")
    assert again.status_code == 409 and "never sent twice" in again.text
    assert client.post(f"{path}/draft").status_code == 409


def test_back_to_draft_and_rebuild_redirect(demo_db, client):
    path = make_invoice(client, approve=True)
    assert client.post(f"{path}/draft", follow_redirects=False).status_code == 303
    rebuilt = client.post(f"{path}/rebuild", data={"payment_type": "CARD"}, follow_redirects=False)
    assert rebuilt.status_code == 303
    assert "Card" in client.get(path).text


def test_a_stale_invoice_says_so_and_cannot_be_approved_or_sent(demo_db, client):
    path = make_invoice(client)
    with demo_db:
        demo_db.execute("UPDATE bookings SET room_total_cents = 2100000 WHERE id = 5")
    html = client.get(path).text
    assert "booking changed after this draft" in html
    assert re.search(r"<button type=\"submit\" disabled>Approve", html)
    refused = client.post(f"{path}/approve")
    assert refused.status_code == 409 and "changed after this draft" in refused.text
    assert client.post(f"{path}/rebuild", follow_redirects=False).status_code == 303
    assert "booking changed after this draft" not in client.get(path).text
    assert client.post(f"{path}/approve", follow_redirects=False).status_code == 303


def test_creating_a_second_invoice_or_one_for_an_individual_is_refused(demo_db, client):
    make_invoice(client)
    second = client.post("/invoices", data={"booking_id": 5, "payment_type": "CASH"})
    assert second.status_code == 409 and "already has an invoice" in second.text
    individual = client.post("/invoices", data={"booking_id": 1, "payment_type": "CASH"})
    assert individual.status_code == 409 and "DIVA" in individual.text


def test_missing_invoice_is_a_404(client):
    assert client.get("/invoices/99").status_code == 404
    assert client.post("/invoices/99/approve").status_code == 404


def test_descriptions_are_escaped(db, client):
    host = add_host(db)
    prop = add_property(db, host)
    booking = add_booking(db, prop, "2026-08-10", "2026-08-12", guest="<b>Bold</b>")
    from test_billing_support import add_extra

    add_extra(db, booking, "other", "<script>alert(1)</script>", 1, 500, "2026-08-11")
    html = client.get(make_invoice(client, booking)).text
    assert "<script>alert" not in html and "&lt;script&gt;alert(1)" in html
    assert "<b>Bold</b>" not in html


@pytest.fixture
def easypos(monkeypatch):
    monkeypatch.setenv("HOSTPILOT_PROVIDER", "easypos")
    monkeypatch.setenv("EASYPOS_TOKEN", "SECRET-TOKEN-0000")
    monkeypatch.setenv("EASYPOS_APP", "demo-app")

    def install(handler):
        monkeypatch.setattr(providers, "http_transport", httpx.MockTransport(handler))

    return install


def test_unclear_answer_shows_the_check_page_and_the_manual_ways_out(demo_db, client, easypos):
    easypos(lambda request: httpx.Response(503, json={}))
    path = make_invoice(client, 4, approve=True)
    assert client.post(f"{path}/send", follow_redirects=False).status_code == 303
    html = client.get(path).text
    assert "Check with the provider" in html and "will <b>not</b> be sent again" in html
    assert "Record the reference" in html and "Mark as not sent" in html
    assert 'for="reference"' in html
    assert "Test mode" not in html
    assert "SECRET-TOKEN" not in html
    assert client.post(f"{path}/send").status_code == 409
    done = client.post(f"{path}/reference", data={"reference": "FIC-9"}, follow_redirects=False)
    assert done.status_code == 303
    assert "FIC-9" in client.get(path).text


def test_refused_invoice_can_be_corrected_and_sent_again(demo_db, client, easypos):
    answers = iter(
        [httpx.Response(400, json={"message": "no"}), httpx.Response(200, json={"fic": "F1"})]
    )
    easypos(lambda request: next(answers))
    path = make_invoice(client, 4, approve=True)
    client.post(f"{path}/send")
    assert "The provider refused it" in client.get(path).text
    client.post(f"{path}/draft")
    client.post(f"{path}/approve")
    client.post(f"{path}/send")
    html = client.get(path).text
    assert "F1" in html and "Test mode" not in html


def test_21_percent_is_refused_with_a_message_and_stays_approved(demo_db, client, easypos):
    easypos(lambda request: pytest.fail("no call may be made"))
    path = make_invoice(client, 5, approve=True)
    refused = client.post(f"{path}/send")
    assert refused.status_code == 409 and "21% VAT" in refused.text
    assert "Approved, not sent" in client.get(path).text


def test_income_page_for_an_individual(demo_db, client):
    html = client.get("/income?host=1&year=2026").text
    assert LINE in html
    assert "Demo Anna" in html and "21,230.00 ALL" in html
    assert "Estimated DIVA tax: <b>2,706.83 ALL</b>" in html and "an estimate" in html
    assert "50,000.00 ALL" in html and "31 Mar 2027" in html
    assert "1 entry not counted" in html and "Demo Luca" in html
    assert 'for="host"' in html and 'for="year"' in html
    assert_page_is_safe(html)


def test_income_page_for_a_business_never_mentions_diva(demo_db, client):
    html = client.get("/income?host=2&year=2026").text
    assert "DIVA" not in html
    assert "29,256.00 ALL" in html  # gross turnover
    assert "10,000,000.00 ALL" in html  # threshold of 2026
    assert "5,000,000.00 ALL" in client.get("/income?host=2&year=2027").text
    assert "expected date" not in html


def test_expected_dates_are_marked(demo_db, client):
    add_booking(demo_db, 2, "2026-06-01", "2026-06-04", room=30_000)
    assert "expected date" in client.get("/income?host=2&year=2026").text


def test_income_defaults_and_bad_input(demo_db, client):
    assert client.get("/income").status_code == 200
    assert client.get("/income?host=abc&year=zzz").status_code == 200
    assert client.get("/income?host=999&year=1").status_code == 200


def test_income_without_hosts(client):
    assert "no host yet" in client.get("/income").text
    assert client.get("/income/export.csv").status_code == 404


def test_export_downloads(demo_db, client):
    csv_response = client.get("/income/export.csv?host=2&year=2026")
    assert csv_response.status_code == 200
    assert csv_response.content.startswith(b"\xef\xbb\xbf")
    assert "attachment" in csv_response.headers["content-disposition"]
    xlsx = client.get("/income/export.xlsx?host=2&year=2026")
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    assert "spreadsheetml" in xlsx.headers["content-type"]


def test_draft_page_names_the_free_extras_left_out(demo_db, client):
    from test_billing_support import add_extra

    add_extra(demo_db, 5, "drinks", "Welcome drink", 1, 0, "2026-12-31")
    html = client.get(make_invoice(client)).text
    assert "Left out because the price is 0: Welcome drink" in html
    assert "27,200.00 ALL" in html


def test_income_page_counts_the_entries_left_out(demo_db, client):
    html = client.get("/income?host=1&year=2026").text
    assert "1 entry not counted" in html and "Year (1 not counted)" in html
    assert 'href="/bookings/2"' in html
