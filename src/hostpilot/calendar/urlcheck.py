"""Which addresses a calendar feed may use. Strict on purpose: a feed address is fetched by this
computer, so it must never be a way to reach anything but Airbnb or Booking."""

import re
from urllib.parse import urlsplit

import httpx

# Airbnb's own domains, written out. A pattern like "airbnb.com.*" would let anyone who registers
# airbnb.com.xx in. Add a domain here when Airbnb opens a new one.
AIRBNB_DOMAINS = frozenset(
    "airbnb." + tail
    for tail in (
        "com al at be bg ca cat ch cl cz de dk ee es fi fr gr gy hr hu ie is it jp lt lv mx nl no "
        "pl pt ro ru se si sk co.cr co.id co.in co.kr co.nz co.uk co.ve com.ar com.au com.bo "
        "com.br com.bz com.co com.ec com.gt com.hk com.hn com.mt com.my com.ni com.pa com.pe "
        "com.py com.sg com.sv com.tr com.tw com.ua com.uy"
    ).split()
)
BOOKING_DOMAINS = frozenset({"booking.com"})
SOURCE_DOMAINS = {"airbnb": AIRBNB_DOMAINS, "booking": BOOKING_DOMAINS}

_PLAIN_HOST = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
_BAD_CHARS = re.compile(r"[^\x21-\x7e]|\\")  # anything but visible ASCII, and backslashes


class FeedAddressError(ValueError):
    """The message is safe to show: it never contains the address."""


def host_on_list(host: str, domains: frozenset[str]) -> bool:
    """The host is one of the domains or a subdomain of one, matched label by label."""
    if not _PLAIN_HOST.fullmatch(host):
        return False
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def is_airbnb_host(host: str) -> bool:
    return host_on_list(host, AIRBNB_DOMAINS)


def check_feed_url(url: str, source: str) -> str:
    """Return the address if it may be fetched for this source, else raise FeedAddressError."""
    domains = SOURCE_DOMAINS.get(source)
    if domains is None:
        raise FeedAddressError("Unknown calendar source.")
    url = url.strip()
    if not url or _BAD_CHARS.search(url):
        raise FeedAddressError("This is not a web address that can be used.")
    try:
        parts = urlsplit(url)
        port = parts.port
        parsed_by_client = httpx.URL(url)
    except (ValueError, httpx.InvalidURL):
        raise FeedAddressError("This is not a web address that can be used.") from None
    if parts.scheme != "https":
        raise FeedAddressError("The address must start with https://")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise FeedAddressError("The address must not contain a user name or password.")
    if port not in (None, 443):
        raise FeedAddressError("The address must use the normal secure port.")
    host = parts.hostname or ""
    if host != parsed_by_client.host or not host_on_list(host, domains):
        name = "Airbnb" if source == "airbnb" else "Booking.com"
        raise FeedAddressError(f"This is not a {name} address.")
    return url


def mask_feed_url(url: str) -> str:
    """Show where an address points and nothing of the secret part."""
    host = urlsplit(url).hostname or "?"
    return f"https://{host}/\u2026 (address saved, hidden)"
