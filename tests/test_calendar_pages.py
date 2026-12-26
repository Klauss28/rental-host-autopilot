import re

import httpx
import pytest

from hostpilot.calendar import fetch
from test_calendar_helpers import FIXTURES, event, ics, make_property

AIRBNB = "https://www.airbnb.com/calendar/ical/1.ics?s=topsecret"


@pytest.fixture
def prop(db):
    return make_property(db)


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()


def add_booking(db, prop, uid="a1", start="2027-01-10", end="2027-01-14", kind="stay", **more):
    columns = {
        "property_id": prop,
        "source": "airbnb",
        "uid": uid,
        "check_in": start,
        "check_out": end,
        "kind": kind,
    } | more
    with db:
        return db.execute(
            f"INSERT INTO bookings ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",  # noqa: S608
            tuple(columns.values()),
        ).lastrowid


def serve(monkeypatch, body=None, status=200, seen=None):
    def handler(request):
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(status, content=body if body is not None else ics(event()))

    monkeypatch.setattr(fetch, "TRANSPORT", httpx.MockTransport(handler))


# ---------------------------------------------------------------- hosts and properties


def test_properties_page_empty(client):
    response = client.get("/properties")
    assert response.status_code == 200 and "No properties yet" in response.text


def test_add_host_then_property_with_redirects(client, db):
    response = client.post(
        "/hosts",
        data={
            "name": "Demo Guesthouse",
            "tax_mode": "business",
            "nipt": "l00000000x",
            "vat_registered": "1",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303 and response.headers["location"].startswith("/properties")
    host = one(db, "SELECT * FROM hosts")
    assert (host["nipt"], host["vat_registered"], host["tax_mode"]) == ("L00000000X", 1, "business")

    response = client.post(
        "/properties",
        data={
            "host_id": host["id"],
            "name": "Demo room",
            "certification": "agritourism",
            "guide": "Parking behind.",
            "private_info": "Door 0000#",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    row = one(db, "SELECT * FROM properties")
    assert row["certification"] == "agritourism" and row["private_info"] == "Door 0000#"
    page = client.get(response.headers["location"])
    assert "Property added" in page.text and "Demo room" in page.text


def test_individual_host_drops_nipt(client, db):
    client.post(
        "/hosts",
        data={
            "name": "Demo Mira",
            "tax_mode": "individual",
            "nipt": "L00000000X",
        },
    )
    host = one(db, "SELECT * FROM hosts")
    assert host["nipt"] is None and host["vat_registered"] == 0


def test_individual_cannot_be_vat_registered(client, db):
    response = client.post(
        "/hosts", data={"name": "Demo Mira", "tax_mode": "individual", "vat_registered": "1"}
    )
    assert response.status_code == 422 and "cannot be registered for VAT" in response.text
    assert one(db, "SELECT COUNT(*) FROM hosts")[0] == 0


def test_bad_host_shows_the_form_again_with_what_was_typed(client, db):
    response = client.post(
        "/hosts", data={"name": "Demo <b>X</b>", "tax_mode": "business", "nipt": "123"}
    )
    assert response.status_code == 422
    assert "needs a NIPT" in response.text
    assert "Demo &lt;b&gt;X&lt;/b&gt;" in response.text and "<b>X</b>" not in response.text
    assert one(db, "SELECT COUNT(*) FROM hosts")[0] == 0


def test_bad_property_keeps_input(client, db, prop):
    response = client.post(
        "/properties",
        data={"host_id": "1", "name": "", "certification": "none", "guide": "kept text"},
    )
    assert (
        response.status_code == 422
        and "kept text" in response.text
        and "Property name is needed" in response.text
    )
    response = client.post(
        "/properties", data={"host_id": "99", "name": "X", "certification": "none"}
    )
    assert response.status_code == 422 and "Choose the host" in response.text
    response = client.post(
        "/properties", data={"host_id": "1", "name": "X", "certification": "palace"}
    )
    assert response.status_code == 422


def test_edit_property(client, db, prop):
    response = client.post(
        f"/properties/{prop}",
        data={
            "name": "Renamed",
            "certification": "accommodation",
            "guide": "g",
            "private_info": "p",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert (
        one(db, "SELECT name, certification FROM properties").keys()
        and one(db, "SELECT certification FROM properties")[0] == "accommodation"
    )
    assert client.get(f"/properties/{prop}").status_code == 200
    assert client.get("/properties/999").status_code == 404


# ---------------------------------------------------------------- feed address


def test_save_address_masks_it_everywhere(client, db, prop):
    response = client.post(
        f"/properties/{prop}/feeds/airbnb", data={"url": AIRBNB}, follow_redirects=True
    )
    assert response.status_code == 200
    assert one(db, "SELECT url FROM feeds")[0] == AIRBNB
    assert "topsecret" not in response.text
    assert "www.airbnb.com" in response.text
    assert "topsecret" not in client.get("/properties").text
    assert "topsecret" not in client.get(f"/properties/{prop}").text


def test_replace_address(client, db, prop):
    client.post(f"/properties/{prop}/feeds/airbnb", data={"url": AIRBNB})
    client.post(
        f"/properties/{prop}/feeds/airbnb",
        data={"url": "https://www.airbnb.it/calendar/ical/2.ics?s=new"},
    )
    assert one(db, "SELECT COUNT(*), MAX(url) FROM feeds")[:] == (
        1,
        "https://www.airbnb.it/calendar/ical/2.ics?s=new",
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://www.airbnb.com/x",
        "https://airbnb.com.evil.example/x",
        "https://evil.example/x",
        "https://ical.booking.com/x",
    ],
)
def test_bad_address_is_refused(client, db, prop, url):
    response = client.post(f"/properties/{prop}/feeds/airbnb", data={"url": url})
    assert response.status_code == 422
    assert one(db, "SELECT COUNT(*) FROM feeds")[0] == 0


def test_unknown_source_is_404(client, prop):
    assert client.post(f"/properties/{prop}/feeds/manual", data={"url": AIRBNB}).status_code == 404


def test_remove_address_keeps_the_bookings(client, db, prop):
    client.post(f"/properties/{prop}/feeds/airbnb", data={"url": AIRBNB})
    add_booking(db, prop)
    client.post(f"/properties/{prop}/feeds/airbnb/remove")
    assert one(db, "SELECT COUNT(*) FROM feeds")[0] == 0
    assert one(db, "SELECT COUNT(*) FROM bookings")[0] == 1


def test_sync_now_imports_through_the_mock_and_shows_the_result(client, db, prop, monkeypatch):
    client.post(f"/properties/{prop}/feeds/airbnb", data={"url": AIRBNB})
    seen = []
    serve(monkeypatch, (FIXTURES / "airbnb.ics").read_bytes(), seen=seen)
    response = client.post(f"/properties/{prop}/feeds/airbnb/sync", follow_redirects=False)
    assert response.status_code == 303
    assert seen == [AIRBNB]
    page = client.get(response.headers["location"])
    assert "4 new" in page.text and "topsecret" not in page.text
    assert one(db, "SELECT COUNT(*) FROM bookings")[0] == 4
    assert one(db, "SELECT last_sync_at FROM feeds")[0]
    assert "4 new" not in client.get(f"/properties/{prop}").text  # shown once


def test_sync_now_failure_shows_an_error_without_the_address(client, db, prop, monkeypatch):
    client.post(f"/properties/{prop}/feeds/airbnb", data={"url": AIRBNB})
    serve(monkeypatch, status=500)
    page = client.post(f"/properties/{prop}/feeds/airbnb/sync", follow_redirects=True)
    assert "refused the request" in page.text and "topsecret" not in page.text
    assert "Your bookings were not changed" in page.text
    assert one(db, "SELECT last_error FROM feeds")[0]


def test_sync_now_with_a_broken_calendar_keeps_old_data(client, db, prop, monkeypatch):
    client.post(f"/properties/{prop}/feeds/airbnb", data={"url": AIRBNB})
    serve(monkeypatch, ics(event()))
    client.post(f"/properties/{prop}/feeds/airbnb/sync")
    serve(monkeypatch, b"<html>login</html>")
    page = client.post(f"/properties/{prop}/feeds/airbnb/sync", follow_redirects=True)
    assert "not a calendar" in page.text
    assert one(db, "SELECT status FROM bookings")[0] == "active"


def test_the_real_network_is_never_touched(client, prop):
    assert fetch.TRANSPORT is None  # tests that sync set a mock; this one asserts the default
    response = client.post(f"/properties/{prop}/feeds/airbnb/sync", follow_redirects=True)
    assert "no calendar address" in response.text.lower()


# ---------------------------------------------------------------- upload


def upload(client, prop, data, source="airbnb", name="cal.ics"):
    return client.post(
        f"/properties/{prop}/upload",
        data={"source": source},
        files={"file": (name, data, "text/calendar")},
        follow_redirects=False,
    )


def test_upload_imports_without_an_address(client, db, prop):
    response = upload(client, prop, (FIXTURES / "booking.ics").read_bytes(), source="booking")
    assert response.status_code == 303
    assert one(db, "SELECT COUNT(*) FROM bookings WHERE kind = 'unconfirmed'")[0] == 2
    assert "2 new" in client.get(response.headers["location"]).text
    assert (
        upload(client, prop, (FIXTURES / "booking.ics").read_bytes(), source="booking").status_code
        == 303
    )
    assert one(db, "SELECT COUNT(*) FROM bookings")[0] == 2


def test_upload_refusals(client, db, prop):
    assert upload(client, prop, b"hello").status_code == 422
    assert upload(client, prop, ics(event()), source="manual").status_code == 422
    big = upload(client, prop, b"x" * (2 * 1024 * 1024 + 1))
    assert big.status_code == 422 and "too large" in big.text
    missing = client.post(f"/properties/{prop}/upload", data={"source": "airbnb"})
    assert missing.status_code == 422
    assert one(db, "SELECT COUNT(*) FROM bookings")[0] == 0


# ---------------------------------------------------------------- bookings list


def test_bookings_list_and_filters(client, db, prop):
    other = make_property(db, "Other flat")
    add_booking(db, prop, "u-confirm", kind="unconfirmed", source="booking")
    add_booking(db, prop, "u-missing", "2027-02-01", "2027-02-03", status="missing")
    add_booking(db, prop, "u-unpriced", "2027-03-01", "2027-03-03")
    add_booking(db, prop, "u-priced", "2027-04-01", "2027-04-03", room_total_cents=10000)
    add_booking(db, other, "u-other", "2027-05-01", "2027-05-03", guest_name="Demo Elsewhere")
    add_booking(db, prop, "u-past", "2026-10-01", "2026-10-03", guest_name="Demo Past")
    add_booking(
        db,
        prop,
        "u-gone",
        "2027-06-01",
        "2027-06-03",
        status="cancelled",
        guest_name="Demo Cancelled",
    )

    def listed(query):
        text = client.get("/bookings" + query).text
        return set(re.findall(r'href="/bookings/(\d+)"', text))

    ids = {r["uid"]: str(r["id"]) for r in db.execute("SELECT id, uid FROM bookings")}
    assert ids["u-past"] not in listed("")
    assert ids["u-past"] in listed("?when=past") and ids["u-confirm"] not in listed("?when=past")
    assert listed("?state=confirm") == {ids["u-confirm"]}
    assert listed("?state=missing") == {ids["u-missing"]}
    assert listed("?state=unpriced") >= {ids["u-unpriced"]}
    assert ids["u-priced"] not in listed("?state=unpriced") and ids["u-missing"] not in listed(
        "?state=unpriced"
    )
    assert listed("?state=cancelled") == {ids["u-gone"]}
    assert listed(f"?property={other}") == {ids["u-other"]}
    assert ids["u-past"] in listed("?when=all")
    assert client.get("/bookings?state=nonsense&property=abc&when=zzz").status_code == 200


def test_clash_filter_and_marker(client, db, prop):
    a = add_booking(db, prop, "a", "2027-01-10", "2027-01-14")
    b = add_booking(db, prop, "b", "2027-01-13", "2027-01-16", source="booking")
    add_booking(db, prop, "c", "2027-01-16", "2027-01-18")
    text = client.get("/bookings?state=clashes").text
    assert set(re.findall(r'href="/bookings/(\d+)"', text)) == {str(a), str(b)}
    assert text.count(">clash<") == 2
    detail = client.get(f"/bookings/{a}").text
    assert "Double booking" in detail and f"/bookings/{b}" in detail


def test_block_overlapping_a_stay_is_not_a_clash_on_the_pages(client, db, prop):
    add_booking(db, prop, "a", "2027-01-10", "2027-01-14")
    add_booking(db, prop, "b", "2027-01-10", "2027-01-14", kind="block", source="booking")
    assert ">clash<" not in client.get("/bookings").text
    assert "No bookings match" in client.get("/bookings?state=clashes").text


# ---------------------------------------------------------------- one booking


def test_booking_page_explains_and_links_to_invoices(client, db, prop):
    booking = add_booking(
        db,
        prop,
        reservation_url="https://www.airbnb.com/hosting/reservations/details/X",
        phone_last4="0001",
    )
    text = client.get(f"/bookings/{booking}").text
    assert f"/invoices?booking={booking}" in text
    assert "contain the guest" in text and "0001" in text
    assert "4 nights" in text
    assert client.get("/bookings/999").status_code == 404


def test_edit_booking_saves_what_the_host_typed(client, db, prop):
    booking = add_booking(db, prop)
    response = client.post(
        f"/bookings/{booking}",
        data={
            "guest_name": "Demo Anna",
            "currency": "EUR",
            "room_total": "220,50",
            "commission": "33",
            "rate_to_all": "96,5",
            "paid_on": "2027-01-14",
            "notes": "late",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    row = one(db, "SELECT * FROM bookings")
    assert (row["guest_name"], row["room_total_cents"], row["commission_cents"]) == (
        "Demo Anna",
        22050,
        3300,
    )
    assert (row["rate_to_all"], row["paid_on"], row["notes"]) == ("96.5", "2027-01-14", "late")
    assert (row["check_in"], row["check_out"]) == ("2027-01-10", "2027-01-14")
    page = client.get(f"/bookings/{booking}").text
    assert 'value="220.50"' in page and 'value="96.5"' in page


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("room_total", "12.345", "Room total"),
        ("room_total", "abc", "Room total"),
        ("commission", "-5", "Commission"),
        ("rate_to_all", "5", "Exchange rate"),
        ("paid_on", "31/12/2027", "Paid on"),
        ("currency", "USD", "ALL or EUR"),
    ],
)
def test_bad_booking_input_shows_the_form_with_the_typed_values(
    client, db, prop, field, value, message
):
    booking = add_booking(db, prop)
    data = {
        "guest_name": "Demo Typed",
        "currency": "EUR",
        "room_total": "100",
        "rate_to_all": "96",
    } | {field: value}
    response = client.post(f"/bookings/{booking}", data=data)
    assert response.status_code == 422 and message in response.text
    assert "Demo Typed" in response.text
    assert one(db, "SELECT guest_name FROM bookings")[0] is None


def test_commission_above_total_is_refused(client, db, prop):
    booking = add_booking(db, prop)
    response = client.post(
        f"/bookings/{booking}", data={"currency": "ALL", "room_total": "100", "commission": "200"}
    )
    assert response.status_code == 422


def test_imported_dates_cannot_be_edited_by_form(client, db, prop):
    booking = add_booking(db, prop)
    client.post(
        f"/bookings/{booking}",
        data={"currency": "ALL", "check_in": "2030-01-01", "check_out": "2030-01-05"},
    )
    assert one(db, "SELECT check_in FROM bookings")[0] == "2027-01-10"


def test_confirm_as_stay_or_block(client, db, prop):
    booking = add_booking(db, prop, kind="unconfirmed", source="booking")
    assert "Which is this" in client.get(f"/bookings/{booking}").text
    response = client.post(
        f"/bookings/{booking}/kind", data={"kind": "block"}, follow_redirects=False
    )
    assert response.status_code == 303 and one(db, "SELECT kind FROM bookings")[0] == "block"
    client.post(f"/bookings/{booking}/kind", data={"kind": "stay"})
    assert one(db, "SELECT kind FROM bookings")[0] == "stay"
    assert client.post(f"/bookings/{booking}/kind", data={"kind": "unconfirmed"}).status_code == 422


def test_cancel_and_restore(client, db, prop):
    booking = add_booking(db, prop)
    assert client.post(f"/bookings/{booking}/cancel", follow_redirects=False).status_code == 303
    assert one(db, "SELECT status FROM bookings")[0] == "cancelled"
    client.post(f"/bookings/{booking}/restore")
    assert one(db, "SELECT status FROM bookings")[0] == "active"


def test_missing_booking_can_be_kept_or_cancelled(client, db, prop):
    booking = add_booking(db, prop, status="missing")
    assert "no longer in the calendar" in client.get(f"/bookings/{booking}").text
    client.post(f"/bookings/{booking}/restore")
    assert one(db, "SELECT status FROM bookings")[0] == "active"


def test_a_host_cancellation_survives_the_next_sync_through_the_pages(
    client, db, prop, monkeypatch
):
    client.post(f"/properties/{prop}/feeds/airbnb", data={"url": AIRBNB})
    serve(monkeypatch, ics(event()))
    client.post(f"/properties/{prop}/feeds/airbnb/sync")
    booking = one(db, "SELECT id FROM bookings")[0]
    client.post(f"/bookings/{booking}/cancel")
    client.post(f"/properties/{prop}/feeds/airbnb/sync")
    assert one(db, "SELECT status FROM bookings")[0] == "cancelled"


# ---------------------------------------------------------------- manual booking


def test_add_manual_booking(client, db, prop):
    assert client.get("/bookings/new").status_code == 200
    response = client.post(
        "/bookings/new",
        data={
            "property_id": prop,
            "check_in": "2027-03-01",
            "check_out": "2027-03-04",
            "guest_name": "Demo Phone",
            "currency": "ALL",
            "room_total": "30000",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    row = one(db, "SELECT * FROM bookings")
    assert (row["source"], row["kind"], row["status"]) == ("manual", "stay", "active")
    assert row["uid"].startswith("manual-") and row["room_total_cents"] == 3000000
    assert response.headers["location"].startswith(f"/bookings/{row['id']}")


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        ("2027-03-04", "2027-03-04", "after check-in"),
        ("2027-03-05", "2027-03-04", "after check-in"),
        ("", "2027-03-04", "Check-in"),
        ("2027-03-01", "2029-03-04", "366"),
    ],
)
def test_manual_booking_date_errors(client, db, prop, start, end, message):
    response = client.post(
        "/bookings/new",
        data={"property_id": prop, "check_in": start, "check_out": end, "guest_name": "Demo Kept"},
    )
    assert response.status_code == 422 and message in response.text and "Demo Kept" in response.text
    assert one(db, "SELECT COUNT(*) FROM bookings")[0] == 0


def test_manual_booking_needs_a_property(client):
    assert (
        client.post(
            "/bookings/new", data={"check_in": "2027-03-01", "check_out": "2027-03-02"}
        ).status_code
        == 422
    )


def test_manual_booking_dates_can_be_edited_unless_an_extra_falls_outside(client, db, prop):
    client.post(
        "/bookings/new",
        data={"property_id": prop, "check_in": "2027-03-01", "check_out": "2027-03-05"},
    )
    booking = one(db, "SELECT id FROM bookings")[0]
    client.post(
        f"/bookings/{booking}/extras",
        data={
            "kind": "sunbed",
            "description": "Sunbed",
            "quantity": "1",
            "unit_price": "10",
            "service_date": "2027-03-05",
        },
    )
    ok = client.post(
        f"/bookings/{booking}",
        data={"currency": "ALL", "check_in": "2027-03-01", "check_out": "2027-03-06"},
    )
    assert ok.status_code == 200 and one(db, "SELECT check_out FROM bookings")[0] == "2027-03-06"
    bad = client.post(
        f"/bookings/{booking}",
        data={"currency": "ALL", "check_in": "2027-03-01", "check_out": "2027-03-04"},
    )
    assert bad.status_code == 422 and one(db, "SELECT check_out FROM bookings")[0] == "2027-03-06"


# ---------------------------------------------------------------- extras


def extra_data(**more):
    return {
        "kind": "minibar",
        "description": "Minibar",
        "quantity": "2",
        "unit_price": "12,50",
        "service_date": "2027-01-12",
    } | more


def test_add_and_delete_extra(client, db, prop):
    booking = add_booking(db, prop, currency="EUR")
    response = client.post(f"/bookings/{booking}/extras", data=extra_data(), follow_redirects=False)
    assert response.status_code == 303
    row = one(db, "SELECT * FROM extras")
    assert (row["kind"], row["quantity"], row["unit_price_cents"]) == ("minibar", 2, 1250)
    assert "Minibar" in client.get(f"/bookings/{booking}").text
    response = client.post(f"/bookings/{booking}/extras/{row['id']}/delete", follow_redirects=False)
    assert response.status_code == 303 and one(db, "SELECT COUNT(*) FROM extras")[0] == 0
    assert client.post(f"/bookings/{booking}/extras/{row['id']}/delete").status_code == 404


def test_extra_date_must_be_inside_the_stay_with_checkout_day_included(client, db, prop):
    booking = add_booking(db, prop, start="2027-01-10", end="2027-01-14")
    for day in ("2027-01-10", "2027-01-14"):
        assert (
            client.post(
                f"/bookings/{booking}/extras", data=extra_data(service_date=day)
            ).status_code
            == 200
        )
    for day in ("2027-01-09", "2027-01-15", "2027-1-1", ""):
        response = client.post(
            f"/bookings/{booking}/extras", data=extra_data(service_date=day, description="Typed me")
        )
        assert response.status_code == 422 and "Typed me" in response.text
    assert one(db, "SELECT COUNT(*) FROM extras")[0] == 2


@pytest.mark.parametrize(
    "more",
    [
        {"kind": "caviar"},
        {"description": " "},
        {"quantity": "0"},
        {"quantity": "1.5"},
        {"unit_price": "-1"},
        {"unit_price": "x"},
    ],
)
def test_bad_extra_is_refused(client, db, prop, more):
    booking = add_booking(db, prop)
    assert client.post(f"/bookings/{booking}/extras", data=extra_data(**more)).status_code == 422
    assert one(db, "SELECT COUNT(*) FROM extras")[0] == 0


def test_extra_of_another_booking_cannot_be_deleted_through_this_one(client, db, prop):
    first = add_booking(db, prop, "a")
    second = add_booking(db, prop, "b", "2027-02-01", "2027-02-03")
    client.post(f"/bookings/{first}/extras", data=extra_data())
    extra = one(db, "SELECT id FROM extras")[0]
    assert client.post(f"/bookings/{second}/extras/{extra}/delete").status_code == 404
    assert one(db, "SELECT COUNT(*) FROM extras")[0] == 1


# ---------------------------------------------------------------- safety and accessibility


def test_everything_the_host_typed_is_escaped(client, db, prop):
    booking = add_booking(
        db, prop, guest_name="<script>alert(1)</script>", notes="<img src=x onerror=1>"
    )
    with db:
        db.execute("UPDATE properties SET name = '<i>Flat</i>'")
    for path in (f"/bookings/{booking}", "/bookings", "/properties", f"/properties/{prop}"):
        text = client.get(path).text
        assert (
            "<script>alert" not in text and "<img src=x" not in text and "<i>Flat</i>" not in text
        )


def test_changing_requests_need_the_dashboard_origin(client, prop):
    assert (
        client.post(
            f"/properties/{prop}/feeds/airbnb/sync", headers={"origin": "https://evil.example"}
        ).status_code
        == 403
    )


@pytest.mark.parametrize("path", ["/properties", "/bookings", "/bookings/new"])
def test_pages_have_no_inline_script_or_style_and_labelled_fields(client, db, prop, path):
    add_booking(db, prop)
    text = client.get(path).text
    assert not re.search(r"<script|\sstyle=|\sonclick=|\sonchange=", text)
    ids = set(re.findall(r'<(?:input|select|textarea)[^>]*\sid="([^"]+)"', text))
    labelled = set(re.findall(r'<label[^>]*\sfor="([^"]+)"', text))
    assert ids <= labelled


def test_booking_and_property_pages_are_clean_too(client, db, prop):
    booking = add_booking(db, prop, kind="unconfirmed")
    for path in (f"/bookings/{booking}", f"/properties/{prop}"):
        text = client.get(path).text
        assert not re.search(r"<script|\sstyle=|\sonclick=", text)
        ids = set(
            re.findall(
                r'<(?:input|select|textarea)(?![^>]*type="(?:hidden)")[^>]*\sid="([^"]+)"', text
            )
        )
        assert ids <= set(re.findall(r'<label[^>]*\sfor="([^"]+)"', text))
        controls = re.findall(r"<(?:input|select|textarea)(?![^>]*type=\"hidden\")[^>]*>", text)
        assert all(" id=" in tag for tag in controls)


# ---------------------------------------------------------------- editing a host


def test_edit_host_to_business(client, db, prop):
    response = client.post(
        "/hosts/1",
        data={
            "name": "Demo Renamed",
            "tax_mode": "business",
            "nipt": "k12345678a",
            "vat_registered": "1",
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    host = one(db, "SELECT * FROM hosts")
    assert tuple(host)[1:] == ("Demo Renamed", "business", "K12345678A", 1)
    page = client.get(response.headers["location"])
    assert "Host saved." in page.text and "must be checked" not in page.text


def test_edit_host_back_to_individual_clears_nipt_and_vat(client, db, prop):
    client.post("/hosts/1", data={"name": "H", "tax_mode": "business", "nipt": "K12345678A"})
    client.post("/hosts/1", data={"name": "H", "tax_mode": "individual", "nipt": "K12345678A"})
    host = one(db, "SELECT * FROM hosts")
    assert (host["tax_mode"], host["nipt"], host["vat_registered"]) == ("individual", None, 0)


@pytest.mark.parametrize(
    "data",
    [
        {"name": "", "tax_mode": "individual"},
        {"name": "X", "tax_mode": "business", "nipt": "bad"},
        {"name": "X", "tax_mode": "individual", "vat_registered": "1"},
        {"name": "X", "tax_mode": "company"},
    ],
)
def test_bad_host_edit_is_refused_and_keeps_typing(client, db, prop, data):
    response = client.post("/hosts/1", data=data | {"nipt": data.get("nipt", "") or "TYPED"})
    assert response.status_code == 422
    assert "TYPED" in response.text or "bad" in response.text
    assert one(db, "SELECT name, tax_mode FROM hosts")[:] == ("Demo host", "individual")


def test_edit_host_unknown(client):
    assert client.get("/hosts/9").status_code == 404
    assert client.post("/hosts/9", data={"name": "X", "tax_mode": "individual"}).status_code == 404


@pytest.mark.parametrize("what", ["invoice", "priced_stay", "nothing", "unpriced_stay"])
def test_changing_the_kind_of_host_warns_when_money_exists(client, db, prop, what):
    if what != "nothing":
        booking = add_booking(db, prop, room_total_cents=None if what == "unpriced_stay" else 10000)
    if what == "invoice":
        with db:
            db.execute(
                """INSERT INTO invoices (booking_id, status, doc_id, payment_type, total_cents,
                   created_at) VALUES (?, 'draft', 'd1', 'CASH', 1, '2026-12-26T10:00:00')""",
                (booking,),
            )
    page = client.post(
        "/hosts/1",
        data={"name": "Demo host", "tax_mode": "business", "nipt": "K12345678A"},
        follow_redirects=True,
    )
    warned = "Existing invoices stay as they are and must be checked" in page.text
    assert warned is (what in ("invoice", "priced_stay"))
    assert warned is False or "every year" in page.text


def test_renaming_a_host_does_not_warn(client, db, prop):
    add_booking(db, prop, room_total_cents=10000)
    page = client.post(
        "/hosts/1", data={"name": "Demo other", "tax_mode": "individual"}, follow_redirects=True
    )
    assert "Host saved." in page.text and "must be checked" not in page.text


def test_properties_page_links_to_host_edit(client, db, prop):
    assert 'href="/hosts/1"' in client.get("/properties").text


# ---------------------------------------------------------------- bookings with an invoice

LOCKED = ["approved", "sending", "sent", "unknown"]
BOX = "I know this booking already has an invoice"


def with_invoice(db, booking, status):
    with db:
        db.execute(
            """INSERT INTO invoices (booking_id, status, doc_id, payment_type, total_cents,
               created_at) VALUES (?, ?, 'doc-1', 'CASH', 100, '2026-12-26T10:00:00')""",
            (booking, status),
        )


def locked_booking(db, prop, invoice, **more):
    booking = add_booking(db, prop, currency="EUR", room_total_cents=10000, **more)
    with_invoice(db, booking, invoice)
    return booking


def snapshot(db):
    return [tuple(r) for r in db.execute("SELECT * FROM bookings")], [
        tuple(r) for r in db.execute("SELECT * FROM extras")
    ]


@pytest.mark.parametrize("status", LOCKED)
@pytest.mark.parametrize(
    "action",
    [
        ("cancel", {}),
        ("restore", {}),
        ("kind", {"kind": "block"}),
        ("save", {"currency": "ALL", "room_total": "100"}),
        ("save", {"currency": "EUR", "room_total": "200"}),
        ("save", {"currency": "EUR", "room_total": "100", "rate_to_all": "96"}),
        ("extra", {}),
        ("delete", {}),
    ],
    ids=lambda a: a[0] + "-" + "-".join(a[1]),
)
def test_locked_invoice_refuses_without_the_box(client, db, prop, status, action):
    booking = locked_booking(db, prop, status, status="cancelled")
    with db:
        db.execute(
            """INSERT INTO extras (booking_id, kind, description, quantity, unit_price_cents,
               service_date) VALUES (?, 'minibar', 'Minibar', 1, 100, '2027-01-11')""",
            (booking,),
        )
    before = snapshot(db)
    name, data = action
    base = {"guest_name": "Demo Typed", "currency": "EUR", "room_total": "100"}
    if name == "save":
        response = client.post(f"/bookings/{booking}", data=base | data)
        assert "Demo Typed" in response.text  # what was typed is kept
    elif name == "extra":
        response = client.post(
            f"/bookings/{booking}/extras", data=extra_data(description="Kept me")
        )
        assert "Kept me" in response.text
    elif name == "delete":
        extra = one(db, "SELECT id FROM extras")[0]
        response = client.post(f"/bookings/{booking}/extras/{extra}/delete")
    else:
        response = client.post(f"/bookings/{booking}/{name}", data=data)
    assert response.status_code == 409
    assert BOX in response.text and f"invoice state: {status}" in response.text
    assert snapshot(db) == before


@pytest.mark.parametrize("status", LOCKED)
def test_locked_invoice_allows_the_change_with_the_box(client, db, prop, status):
    booking = locked_booking(db, prop, status)
    box = {"confirm_invoice": "yes"}
    response = client.post(f"/bookings/{booking}/cancel", data=box, follow_redirects=False)
    assert response.status_code == 303 and one(db, "SELECT status FROM bookings")[0] == "cancelled"
    page = client.get(response.headers["location"])
    assert "Correct the invoice with the provider or your accountant" in page.text
    assert client.post(f"/bookings/{booking}/restore", data=box).status_code == 200
    client.post(f"/bookings/{booking}/kind", data=box | {"kind": "block"})
    assert one(db, "SELECT kind FROM bookings")[0] == "block"
    assert client.post(f"/bookings/{booking}/extras", data=extra_data() | box).status_code == 200
    extra = one(db, "SELECT id FROM extras")[0]
    client.post(f"/bookings/{booking}/extras/{extra}/delete", data=box)
    assert one(db, "SELECT COUNT(*) FROM extras")[0] == 0
    client.post(f"/bookings/{booking}", data=box | {"currency": "ALL", "room_total": "5"})
    assert one(db, "SELECT currency, room_total_cents FROM bookings")[:] == ("ALL", 500)


@pytest.mark.parametrize("status", LOCKED)
def test_fields_that_do_not_change_the_invoice_stay_free(client, db, prop, status):
    booking = locked_booking(db, prop, status)
    response = client.post(
        f"/bookings/{booking}",
        data={
            "guest_name": "Demo New",
            "notes": "n",
            "currency": "EUR",
            "room_total": "100",
            "commission": "12",
            "paid_on": "2027-01-20",
        },  # same price, new commission and date
        follow_redirects=False,
    )
    assert response.status_code == 303
    row = one(db, "SELECT * FROM bookings")
    assert (row["guest_name"], row["commission_cents"], row["paid_on"]) == (
        "Demo New",
        1200,
        "2027-01-20",
    )
    assert "Correct the invoice" not in client.get(response.headers["location"]).text


@pytest.mark.parametrize("status", LOCKED)
def test_dates_of_a_manual_booking_with_a_locked_invoice_need_the_box(client, db, prop, status):
    booking = locked_booking(db, prop, status, source="manual", uid="m1")
    data = {"currency": "EUR", "room_total": "100", "check_in": "2027-01-10",
            "check_out": "2027-01-15"}  # fmt: skip
    assert client.post(f"/bookings/{booking}", data=data).status_code == 409
    assert one(db, "SELECT check_out FROM bookings")[0] == "2027-01-14"
    client.post(f"/bookings/{booking}", data=data | {"confirm_invoice": "yes"})
    assert one(db, "SELECT check_out FROM bookings")[0] == "2027-01-15"


@pytest.mark.parametrize("status", ["draft", "failed"])
def test_draft_or_failed_invoice_needs_no_box_but_must_be_rebuilt(client, db, prop, status):
    booking = locked_booking(db, prop, status)
    page = client.get(f"/bookings/{booking}").text
    assert BOX not in page
    response = client.post(f"/bookings/{booking}/cancel", follow_redirects=True)
    assert "The invoice draft must be rebuilt" in response.text
    assert one(db, "SELECT status FROM bookings")[0] == "cancelled"


def test_no_invoice_means_no_box_and_no_note(client, db, prop):
    booking = add_booking(db, prop)
    assert BOX not in client.get(f"/bookings/{booking}").text
    page = client.post(f"/bookings/{booking}/cancel", follow_redirects=True)
    assert "rebuilt" not in page.text and "Correct the invoice" not in page.text


@pytest.mark.parametrize("status", LOCKED)
def test_box_and_state_are_shown_on_every_form_when_locked(client, db, prop, status):
    booking = locked_booking(db, prop, status, kind="unconfirmed")
    client.post(f"/bookings/{booking}/extras", data=extra_data() | {"confirm_invoice": "yes"})
    text = client.get(f"/bookings/{booking}").text
    forms = re.findall(r"<form[^>]*action=\"/bookings/\d+[^\"]*\"[^>]*>.*?</form>", text, re.S)
    assert forms
    for form in forms:
        assert 'name="confirm_invoice"' in form, form[:120]
    assert text.count(f"invoice state: {status}") == len(forms)


def test_the_check_and_the_write_share_one_transaction(client, db, prop, monkeypatch):
    from hostpilot.web import calendar_routes

    booking = add_booking(db, prop)
    real = calendar_routes._check_invoice
    seen = []

    def spy(conn, *args, **kwargs):
        seen.append(conn.in_transaction)
        return real(conn, *args, **kwargs)

    monkeypatch.setattr(calendar_routes, "_check_invoice", spy)
    client.post(f"/bookings/{booking}/cancel")
    client.post(f"/bookings/{booking}/extras", data=extra_data())
    assert seen == [True, True]
