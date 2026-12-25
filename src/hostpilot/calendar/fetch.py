"""Fetching a calendar feed. The address is a secret: it is never logged and never put in a
message, and an error says what went wrong in general words only."""

import time
from collections.abc import Callable
from urllib.parse import urljoin

import httpx

from .urlcheck import FeedAddressError, check_feed_url

MAX_BYTES = 2 * 1024 * 1024
TOTAL_SECONDS = 20.0
MAX_REDIRECTS = 3

# Tests put a mock transport here; the real thing uses the network.
TRANSPORT: httpx.BaseTransport | None = None


class FeedFetchError(Exception):
    """The message is safe to show to the host."""


def fetch_feed(
    url: str,
    source: str,
    *,
    transport: httpx.BaseTransport | None = None,
    max_bytes: int = MAX_BYTES,
    total_seconds: float = TOTAL_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> bytes:
    """Download a feed. Every redirect is checked against the same list as the first address."""
    deadline = clock() + total_seconds
    try:
        url = check_feed_url(url, source)
    except FeedAddressError as exc:
        raise FeedFetchError(str(exc)) from None
    timeout = httpx.Timeout(min(total_seconds, 10.0))
    try:
        with httpx.Client(
            transport=transport or TRANSPORT,
            timeout=timeout,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                if clock() > deadline:
                    raise FeedFetchError("The calendar site was too slow.")
                with client.stream(
                    "GET", url, headers={"Accept": "text/calendar, text/plain;q=0.5"}
                ) as response:
                    if response.is_redirect:
                        url = _next_address(url, response.headers.get("location", ""), source)
                        continue
                    if response.status_code != 200:
                        raise FeedFetchError(
                            "The calendar site refused the request "
                            f"(answer {response.status_code}). Check that the address is current."
                        )
                    return _read_limited(response, max_bytes, deadline, clock)
            raise FeedFetchError("The calendar address redirects too many times.")
    except FeedFetchError:
        raise
    except httpx.TimeoutException:
        raise FeedFetchError("The calendar site did not answer in time.") from None
    except httpx.HTTPError:
        raise FeedFetchError("The calendar site could not be reached.") from None


def _next_address(current: str, location: str, source: str) -> str:
    try:
        return check_feed_url(urljoin(current, location), source)
    except FeedAddressError:
        raise FeedFetchError(
            "The calendar address redirects to a site that is not allowed."
        ) from None


def _read_limited(
    response: httpx.Response, max_bytes: int, deadline: float, clock: Callable[[], float]
) -> bytes:
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > max_bytes:
        raise FeedFetchError("The calendar is too large.")
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        if size > max_bytes:
            raise FeedFetchError("The calendar is too large.")
        if clock() > deadline:
            raise FeedFetchError("The calendar site was too slow.")
        chunks.append(chunk)
    return b"".join(chunks)
