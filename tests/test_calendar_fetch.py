import httpx
import pytest

from hostpilot.calendar.fetch import FeedFetchError, fetch_feed
from hostpilot.calendar.urlcheck import FeedAddressError, check_feed_url, mask_feed_url

AIRBNB = "https://www.airbnb.com/calendar/ical/1.ics?s=topsecret"
BOOKING = "https://ical.booking.com/v1/export?t=topsecret"


@pytest.mark.parametrize(
    ("url", "source"),
    [
        (AIRBNB, "airbnb"),
        ("https://airbnb.com/calendar/ical/1.ics", "airbnb"),
        ("https://www.airbnb.co.uk/calendar/ical/1.ics", "airbnb"),
        ("https://www.airbnb.com.au/x", "airbnb"),
        ("https://www.airbnb.it/x", "airbnb"),
        ("https://www.airbnb.com:443/x", "airbnb"),
        ("  " + AIRBNB + "  ", "airbnb"),
        (BOOKING, "booking"),
        ("https://booking.com/x", "booking"),
    ],
)
def test_good_addresses(url, source):
    assert check_feed_url(url, source) == url.strip()


@pytest.mark.parametrize(
    ("url", "source"),
    [
        ("http://www.airbnb.com/x", "airbnb"),
        ("ftp://www.airbnb.com/x", "airbnb"),
        ("//www.airbnb.com/x", "airbnb"),
        ("https://airbnb.com.evil.example/x", "airbnb"),
        ("https://evilairbnb.com/x", "airbnb"),
        ("https://www.airbnb.com.evil.example/x", "airbnb"),
        ("https://airbnb.com.xx/x", "airbnb"),
        ("https://evil.example/www.airbnb.com", "airbnb"),
        ("https://evil.example/?u=www.airbnb.com", "airbnb"),
        ("https://www.airbnb.com@evil.example/x", "airbnb"),
        ("https://user:pw@www.airbnb.com/x", "airbnb"),
        ("https://user@www.airbnb.com/x", "airbnb"),
        ("https://www.airbnb.com\\@evil.example/x", "airbnb"),
        ("https://www.airbnb.com:8443/x", "airbnb"),
        ("https://www.airbnb.com:80/x", "airbnb"),
        ("https://www.airbnb.com:bad/x", "airbnb"),
        ("https://127.0.0.1/x", "airbnb"),
        ("https://[::1]/x", "airbnb"),
        ("https://localhost/x", "airbnb"),
        ("https://evilbooking.com/x", "booking"),
        ("https://booking.com.evil.example/x", "booking"),
        ("https://www.airbnb.com/x\ny", "airbnb"),
        ("https://www.airbnb.com/x y", "airbnb"),
        ("https://www.airbnb.com\u2024evil.example/x", "airbnb"),
        ("https://wwww.airbnb.com/x", "booking"),
        (AIRBNB, "booking"),
        (BOOKING, "airbnb"),
        ("", "airbnb"),
        ("not a url", "airbnb"),
        (AIRBNB, "manual"),
    ],
)
def test_bad_addresses(url, source):
    with pytest.raises(FeedAddressError) as caught:
        check_feed_url(url, source)
    assert "topsecret" not in str(caught.value)


def test_masked_address_shows_the_site_only():
    masked = mask_feed_url(AIRBNB)
    assert "www.airbnb.com" in masked
    assert "topsecret" not in masked and "ical" not in masked


def serve(handler):
    return httpx.MockTransport(handler)


def ok(body=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"):
    return serve(lambda request: httpx.Response(200, content=body))


def test_fetch_returns_the_body():
    assert fetch_feed(AIRBNB, "airbnb", transport=ok(b"abc")) == b"abc"


def test_fetch_checks_the_address_first():
    def never(request):
        raise AssertionError("no request may be made")

    with pytest.raises(FeedFetchError):
        fetch_feed("https://evil.example/x", "airbnb", transport=serve(never))


def test_redirect_to_a_listed_host_is_followed():
    def handler(request):
        if request.url.host == "www.airbnb.com":
            return httpx.Response(302, headers={"location": "https://www.airbnb.it/c.ics"})
        return httpx.Response(200, content=b"final")

    assert fetch_feed(AIRBNB, "airbnb", transport=serve(handler)) == b"final"


def test_relative_redirect_stays_on_the_host():
    def handler(request):
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return httpx.Response(200, content=request.url.path.encode())

    assert fetch_feed("https://www.airbnb.com/old", "airbnb", transport=serve(handler)) == b"/new"


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example/x",
        "http://www.airbnb.com/x",
        "https://www.airbnb.com.evil.example/x",
        "https://user@www.airbnb.com/x",
        "https://127.0.0.1/x",
        "https://ical.booking.com/x",
    ],
)
def test_redirect_to_a_host_that_is_not_allowed_is_refused(target):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(302, headers={"location": target})

    with pytest.raises(FeedFetchError) as caught:
        fetch_feed(AIRBNB, "airbnb", transport=serve(handler))
    assert len(calls) == 1
    assert "topsecret" not in str(caught.value)


def test_redirect_loop_stops():
    handler = lambda request: httpx.Response(302, headers={"location": AIRBNB})  # noqa: E731
    with pytest.raises(FeedFetchError, match="too many"):
        fetch_feed(AIRBNB, "airbnb", transport=serve(handler))


def test_error_status_is_an_error_without_the_address():
    handler = lambda request: httpx.Response(404, content=b"gone")  # noqa: E731
    with pytest.raises(FeedFetchError) as caught:
        fetch_feed(AIRBNB, "airbnb", transport=serve(handler))
    assert "404" in str(caught.value) and "topsecret" not in str(caught.value)


def test_size_limit_stops_a_stream_early():
    sent = []

    def endless():
        while True:
            sent.append(1)
            yield b"x" * 1000

    handler = lambda request: httpx.Response(200, content=endless())  # noqa: E731
    with pytest.raises(FeedFetchError, match="too large"):
        fetch_feed(AIRBNB, "airbnb", transport=serve(handler), max_bytes=5000)
    assert len(sent) <= 7


def test_declared_size_limit():
    handler = lambda request: httpx.Response(  # noqa: E731
        200, content=b"x", headers={"content-length": "999999"}
    )
    with pytest.raises(FeedFetchError, match="too large"):
        fetch_feed(AIRBNB, "airbnb", transport=serve(handler), max_bytes=1000)


def test_total_time_limit():
    now = [0.0]

    def clock():
        now[0] += 6
        return now[0]

    def chunks():
        for _ in range(10):
            yield b"x"

    handler = lambda request: httpx.Response(200, content=chunks())  # noqa: E731
    with pytest.raises(FeedFetchError, match="slow"):
        fetch_feed(AIRBNB, "airbnb", transport=serve(handler), total_seconds=20, clock=clock)


@pytest.mark.parametrize(
    "error", [httpx.ConnectTimeout("t"), httpx.ConnectError("c"), httpx.ReadError("r")]
)
def test_network_errors_become_plain_messages(error):
    def handler(request):
        raise type(error)(f"failed for {request.url}")

    with pytest.raises(FeedFetchError) as caught:
        fetch_feed(AIRBNB, "airbnb", transport=serve(handler))
    assert "topsecret" not in str(caught.value) and "airbnb" not in str(caught.value)
