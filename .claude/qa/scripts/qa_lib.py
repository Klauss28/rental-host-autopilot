"""Small helpers shared by the QA scripts: an HTTP client for the dashboard, an independent
money oracle (exact fractions, written from the design rules, not from the app code) and a
result log. Synthetic data only."""

from __future__ import annotations

import html
import json
import re
import sqlite3
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

import httpx

RESULTS: list[dict] = []


def check(ident: str, description: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"id": ident, "what": description, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + ident + " " + description + (f"  [{detail}]" if detail else ""))
    return bool(ok)


def save_results(path: Path) -> None:
    path.write_text(json.dumps(RESULTS, indent=1, ensure_ascii=False), encoding="utf-8")


class Dash:
    """The dashboard as a browser would call it: same Host, same-origin Origin header."""

    def __init__(self, base: str, db_path: str):
        self.base = base.rstrip("/")
        self.db_path = db_path
        self.http = httpx.Client(
            base_url=self.base, headers={"Origin": self.base}, follow_redirects=False, timeout=20
        )

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def get(self, path: str, **kw) -> httpx.Response:
        return self.http.get(path, **kw)

    def post(self, path: str, data: dict | None = None, **kw) -> httpx.Response:
        return self.http.post(path, data=data or {}, **kw)

    def follow(self, response: httpx.Response) -> httpx.Response:
        if response.status_code in (301, 302, 303, 307):
            return self.http.get(response.headers["location"])
        return response

    def post_follow(self, path: str, data: dict | None = None, **kw) -> httpx.Response:
        return self.follow(self.post(path, data, **kw))


def messages(response: httpx.Response) -> list[str]:
    found = re.findall(r'<p class="note (?:good|bad|warn)"[^>]*>(.*?)</p>', response.text, re.S)
    return [" ".join(html.unescape(re.sub(r"<[^>]+>", "", m)).split()) for m in found]


def page_text(response: httpx.Response) -> str:
    text = re.sub(r"<(script|style)\b.*?</\1>", "", response.text, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def fmt(cents: int) -> str:
    return f"{cents / 100:,.2f}"


# ------------------------------------------------------------------ money oracle

CHANGE = date(2027, 1, 1)


def half_up(value: Fraction) -> int:
    return int((value + Fraction(1, 2)) // 1)


def room_pct(cert: str, night: date, registered: bool = True) -> int:
    if not registered:
        return 0
    after = night >= CHANGE
    return {"accommodation": (6, 10), "agritourism": (6, 6), "none": (20, 21)}[cert][after]


def extra_pct(kind: str, cert: str, day: date, registered: bool = True) -> int:
    if not registered:
        return 0
    if kind == "restaurant" and cert == "agritourism":
        return 6
    return 21 if day >= CHANGE else 20


def split(gross: int, pct: int) -> tuple[int, int, int]:
    net = half_up(Fraction(gross) / (1 + Fraction(pct, 100)))
    return pct, net, gross - net


def eur_to_all(cents: int, rate: str) -> int:
    return half_up(Fraction(cents) * Fraction(rate))


def expected_invoice(
    cert: str,
    check_in: date,
    check_out: date,
    room_cents: int,
    currency: str,
    rate: str | None,
    extras: list[dict],
    registered: bool = True,
) -> dict:
    """Lines as (description, qty, vat%, gross, net, vat) plus totals. Amounts in hundredths
    of a lek. extras: kind, description, qty, unit_cents, day (date)."""
    conv = (lambda c: c) if currency == "ALL" else (lambda c: eur_to_all(c, rate))
    room_all = conv(room_cents)
    nights = [check_in + timedelta(days=i) for i in range((check_out - check_in).days)]
    base, rest = divmod(room_all, len(nights))
    shares = [base + (1 if i < rest else 0) for i in range(len(nights))]
    groups: list[list] = []
    for night, share in zip(nights, shares, strict=True):
        pct = room_pct(cert, night, registered)
        if groups and groups[-1][0] == pct:
            groups[-1][1].append(night)
            groups[-1][2] += share
        else:
            groups.append([pct, [night], share])
    lines = []
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()

    def span(first: date, last: date) -> str:
        if first == last:
            return f"{first.day} {months[first.month - 1]} {first.year}"
        if (first.year, first.month) == (last.year, last.month):
            return f"{first.day}-{last.day} {months[first.month - 1]} {first.year}"
        return f"{first.day} {months[first.month - 1]} {first.year} - {last.day} {months[last.month - 1]} {last.year}"

    for pct, nts, gross in groups:
        text = f"Room - {len(nts)} night" + ("" if len(nts) == 1 else "s")
        if len(groups) > 1:
            text += f" ({span(nts[0], nts[-1])})"
        lines.append((text, len(nts), *split(gross, pct)[:1], gross, *split(gross, pct)[1:]))
    free = []
    for extra in sorted(extras, key=lambda e: e["day"]):
        if extra["unit_cents"] == 0:
            free.append(extra["description"])
            continue
        gross = conv(extra["unit_cents"] * extra["qty"])
        pct = extra_pct(extra["kind"], cert, extra["day"], registered)
        lines.append((extra["description"], extra["qty"], pct, gross, *split(gross, pct)[1:]))
    total = sum(line[3] for line in lines)
    return {"lines": lines, "total": total, "free": free}
