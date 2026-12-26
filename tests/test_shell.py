import pytest

from hostpilot import demo, money


def test_overview_shows_demo_stays(demo_db, client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Demo Luca" in response.text
    assert "default-src 'self'" in response.headers["content-security-policy"]


def test_overview_leads_to_the_missing_amounts(demo_db, client):
    page = client.get("/").text
    assert '<a href="/bookings/7">Add the amount</a>' in page
    listed = client.get("/bookings?state=unpriced&when=all").text
    assert "/bookings/7" in listed
    assert "/bookings/4" not in listed


def test_overview_without_data(client):
    assert "No stays yet" in client.get("/").text


def test_other_host_header_is_refused(client):
    assert client.get("/", headers={"host": "evil.example"}).status_code == 403


@pytest.mark.parametrize("origin", ["https://evil.example", "http://localhost:9999", "null", ""])
def test_changing_request_from_elsewhere_is_refused(client, origin):
    assert client.post("/", headers={"origin": origin}).status_code == 403


def test_demo_refuses_a_filled_database(demo_db):
    with pytest.raises(demo.NotEmptyError):
        demo.fill(demo_db)


@pytest.mark.parametrize(
    ("text", "cents"),
    [("12", 1200), ("12.5", 1250), ("1.234,56", 123456), ("1,234.56", 123456), ("0", 0)],
)
def test_parse_cents(text, cents):
    assert money.parse_cents(text) == cents


@pytest.mark.parametrize("text", ["", "-1", "1.234", "abc", "NaN", "Infinity", "1e99"])
def test_parse_cents_refuses(text):
    with pytest.raises(ValueError):
        money.parse_cents(text)


def test_eur_needs_a_rate_and_rounds_half_up():
    assert money.to_all(100, "EUR", "96.505") == 9651
    with pytest.raises(ValueError):
        money.to_all(100, "EUR", None)
