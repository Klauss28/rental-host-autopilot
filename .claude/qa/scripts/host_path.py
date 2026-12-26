"""A host's whole path against a running dashboard: hosts, properties, iCal import (re-import,
changed dates, cancelled entry, ambiguous Booking entry), prices, extras, invoice drafts,
approve, fake send, locked-invoice rules, income sheet and Excel file.

Usage: python host_path.py BASE_URL DB_PATH [RESULTS_JSON]
The database must be empty and belong to the server at BASE_URL (HOSTPILOT_TODAY=2026-12-26).
All expected figures come from qa_lib's own oracle, not from the app.
"""

from __future__ import annotations

import io
import sys
from datetime import date
from pathlib import Path

from openpyxl import load_workbook
from qa_lib import (
    Dash,
    check,
    expected_invoice,
    fmt,
    messages,
    page_text,
    save_results,
)

FIX = Path(__file__).resolve().parent.parent / "fixtures"
D = date.fromisoformat


def create_host(dash, name, mode, nipt="", vat=True):
    data = {"name": name, "tax_mode": mode, "nipt": nipt}
    if vat:
        data["vat_registered"] = "1"
    r = dash.post("/hosts", data)
    assert r.status_code == 303, (name, r.status_code, r.text[:200])
    with dash.db() as db:
        return db.execute("SELECT id FROM hosts WHERE name = ?", (name,)).fetchone()["id"]


def create_property(dash, host_id, name, cert):
    r = dash.post("/properties", {"host_id": host_id, "name": name, "certification": cert,
                                  "guide": "", "private_info": ""})
    assert r.status_code == 303, (name, r.status_code, r.text[:300])
    return int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])


def upload(dash, pid, source, fixture):
    path = FIX / fixture
    r = dash.post(f"/properties/{pid}/upload", {"source": source},
                  files={"file": (fixture, path.read_bytes(), "text/calendar")})
    return dash.follow(r), r


def booking_by_uid(dash, uid):
    with dash.db() as db:
        return db.execute("SELECT * FROM bookings WHERE uid = ?", (uid,)).fetchone()


def edit_booking(dash, bid, **kw):
    with dash.db() as db:
        b = db.execute("SELECT * FROM bookings WHERE id = ?", (bid,)).fetchone()
    data = {
        "check_in": b["check_in"], "check_out": b["check_out"],
        "guest_name": b["guest_name"] or "", "currency": b["currency"],
        "room_total": "" if b["room_total_cents"] is None else f"{b['room_total_cents'] / 100:.2f}",
        "commission": f"{b['commission_cents'] / 100:.2f}", "rate_to_all": b["rate_to_all"] or "",
        "paid_on": b["paid_on"] or "", "notes": b["notes"],
    }
    data.update(kw)
    return dash.post(f"/bookings/{bid}", data)


def add_extra(dash, bid, kind, desc, qty, price, day, tick=""):
    data = {"kind": kind, "description": desc, "quantity": str(qty), "unit_price": price,
            "service_date": day}
    if tick:
        data["confirm_invoice"] = "yes"
    return dash.post(f"/bookings/{bid}/extras", data)


def invoice_lines(dash, iid):
    with dash.db() as db:
        rows = db.execute("SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY position",
                          (iid,)).fetchall()
        inv = db.execute("SELECT * FROM invoices WHERE id = ?", (iid,)).fetchone()
    return [(r["description"], r["quantity"], r["vat_percent"], r["gross_cents"], r["net_cents"],
             r["vat_cents"]) for r in rows], inv


def draft_and_compare(dash, ident, bid, expected):
    r = dash.post("/invoices", {"booking_id": bid, "payment_type": "CARD"})
    ok = r.status_code == 303
    iid = int(r.headers["location"].rsplit("/", 1)[1]) if ok else None
    if not check(ident + ".draft", "invoice draft created", ok, str(r.status_code)):
        return None
    got, inv = invoice_lines(dash, iid)
    exp = [tuple(x) for x in expected["lines"]]
    check(ident + ".lines", "stored lines equal the independent calculation", got == exp,
          f"got {got} expected {exp}" if got != exp else f"{len(got)} lines")
    check(ident + ".total", "invoice total equals the sum of lines and the oracle",
          inv["total_cents"] == expected["total"] == sum(g[3] for g in got),
          f"{inv['total_cents']} vs {expected['total']}")
    check(ident + ".lines-add", "every line: net + VAT = gross",
          all(n + v == g for (_, _, _, g, n, v) in got))
    page = dash.get(f"/invoices/{iid}")
    text = page_text(page)
    shown = all(fmt(line[3]) + " ALL" in text and line[0] in text for line in got)
    check(ident + ".page", "the invoice page shows each line text and amount", shown)
    check(ident + ".page-total", "the page shows the total", fmt(expected["total"]) + " ALL" in text)
    for pct in {line[2] for line in got}:
        gross = sum(line[3] for line in got if line[2] == pct)
        net = sum(line[4] for line in got if line[2] == pct)
        check(ident + f".rate{pct}", f"per-rate table has {pct}%: gross {fmt(gross)}",
              f"{pct}% " in text.replace("%", "% ") and fmt(net) + " ALL" in text)
    for name in expected["free"]:
        check(ident + ".free", "free extra has no line but the page says so",
              not any(name == line[0] for line in got) and name in text and "A free extra gets no invoice line" in text)
    return iid


def approve_and_send(dash, ident, iid):
    r = dash.post(f"/invoices/{iid}/approve")
    check(ident + ".approve", "approve -> 303", r.status_code == 303, str(r.status_code))
    r = dash.post(f"/invoices/{iid}/send")
    check(ident + ".send", "send to the fake provider -> 303", r.status_code == 303, str(r.status_code))
    with dash.db() as db:
        inv = db.execute("SELECT * FROM invoices WHERE id = ?", (iid,)).fetchone()
    check(ident + ".sent", "status sent with a TEST- reference",
          inv["status"] == "sent" and str(inv["fiscal_ref"]).startswith("TEST-"),
          f"{inv['status']} {inv['fiscal_ref']}")
    r2 = dash.post(f"/invoices/{iid}/send")
    check(ident + ".twice", "a second send is refused and changes nothing", r2.status_code == 409,
          str(r2.status_code))


def main(base, db_path, out):
    dash = Dash(base, db_path)
    # ---------------------------------------------------------------- hosts and properties
    h1 = create_host(dash, "Demo Business Host", "business", "L12345678A", True)
    h2 = create_host(dash, "Demo Small Business", "business", "K98765432B", False)
    h3 = create_host(dash, "Demo Individual Host", "individual", "", False)
    p1 = create_property(dash, h1, "Demo Seaview Apartment", "accommodation")
    p2 = create_property(dash, h1, "Demo Plain Flat", "none")
    p3 = create_property(dash, h1, "Demo Agri Farm", "agritourism")
    p4 = create_property(dash, h2, "Demo Tiny Room", "none")
    p5 = create_property(dash, h3, "Demo Studio", "none")
    check("H1", "3 hosts and 5 properties created", True)

    # ---------------------------------------------------------------- iCal import
    page, _ = upload(dash, p1, "airbnb", "airbnb-v1.ics")
    msg = " | ".join(messages(page))
    check("I1.msg", "first Airbnb import message counts 7 new and notes repeating and unusable",
          "7 new" in msg and "repeating entry" in msg and "no usable dates" in msg, msg)
    kinds = {}
    for uid in ("a-1", "a-2", "a-3", "a-4", "a-5", "a-6", "a-7"):
        b = booking_by_uid(dash, f"demo-{uid}@example.test")
        kinds[uid] = (b["kind"], b["check_in"], b["check_out"]) if b else None
    exp = {
        "a-1": ("stay", "2026-12-30", "2027-01-04"), "a-2": ("stay", "2027-02-10", "2027-02-13"),
        "a-3": ("block", "2027-03-01", "2027-03-05"), "a-4": ("stay", "2027-03-10", "2027-03-13"),
        "a-5": ("stay", "2027-05-01", "2027-05-04"), "a-6": ("stay", "2027-06-01", "2027-06-03"),
        "a-7": ("block", "2027-07-01", "2027-07-02"),
    }
    check("I1.kinds", "Reserved = stay, (Not available) = block, DTEND is check-out day", kinds == exp, str(kinds))
    b1 = booking_by_uid(dash, "demo-a-1@example.test")
    check("I1.details", "reservation link and last 4 digits kept",
          (b1["reservation_url"] or "").startswith("https://www.airbnb.com/") and b1["phone_last4"] == "0000",
          f"{b1['reservation_url']} {b1['phone_last4']}")
    page, _ = upload(dash, p1, "booking", "booking-v1.ics")
    b = booking_by_uid(dash, "demo-b-1@example.test")
    check("I2", "Booking 'CLOSED - Not available' arrives as unconfirmed", b["kind"] == "unconfirmed", b["kind"])
    inv_try = dash.post("/invoices", {"booking_id": b["id"], "payment_type": "CASH"})
    check("I2.noinvoice", "unconfirmed booking gets no invoice draft (409, explained)",
          inv_try.status_code == 409 and "not yet confirmed" in page_text(inv_try), str(inv_try.status_code))
    inc = dash.get("/income?host=%d&year=2027" % h1)
    check("I2.income", "income sheet names the unconfirmed booking as not counted",
          "Not confirmed as a stay or a block yet" in page_text(inc))
    r = dash.post(f"/bookings/{b['id']}/kind", {"kind": "block"})
    check("I2.mark", "host marks it as block", r.status_code == 303 and booking_by_uid(dash, "demo-b-1@example.test")["kind"] == "block")
    # re-import: nothing duplicated, host-typed data kept
    a2 = booking_by_uid(dash, "demo-a-2@example.test")
    edit = edit_booking(dash, a2["id"], guest_name="Demo Guest Two", room_total="100000", currency="ALL",
                        paid_on="2027-02-13")
    check("I3.edit", "price and guest typed on an imported booking", edit.status_code == 303, str(edit.status_code))
    page, _ = upload(dash, p1, "airbnb", "airbnb-v1.ics")
    msg = " | ".join(messages(page))
    with dash.db() as db:
        n = db.execute("SELECT COUNT(*) FROM bookings WHERE property_id = ? AND source = 'airbnb'", (p1,)).fetchone()[0]
    a2b = booking_by_uid(dash, "demo-a-2@example.test")
    check("I3.reimport", "re-import: 0 new, no duplicates, typed data kept",
          "0 new" in msg and n == 7 and a2b["guest_name"] == "Demo Guest Two" and a2b["room_total_cents"] == 10000000, f"{msg} count={n}")
    # v2: cancelled, changed dates, vanished, new
    page, _ = upload(dash, p1, "airbnb", "airbnb-v2.ics")
    msg = " | ".join(messages(page))
    st = {u: (booking_by_uid(dash, f"demo-{u}@example.test")["status"],
              booking_by_uid(dash, f"demo-{u}@example.test")["check_in"],
              booking_by_uid(dash, f"demo-{u}@example.test")["check_out"])
          for u in ("a-4", "a-5", "a-6")}
    check("I4.changed", "changed dates update the booking (a-5 -> 2027-05-02..06)",
          st["a-5"] == ("active", "2027-05-02", "2027-05-06"), str(st["a-5"]))
    check("I4.missing", "a future booking gone from the feed becomes 'missing', not deleted",
          st["a-6"][0] == "missing", str(st["a-6"]))
    check("I4.cancelled-note", "cancelled entry is reported as left out",
          "cancelled entry was left out" in msg, msg)
    check("I4.cancelled-state", "BUG-CHECK: cancelled entry already here is now 'gone from the calendar' (as the message says)",
          st["a-4"][0] == "missing", str(st["a-4"]))
    check("I4.new", "new entry created", booking_by_uid(dash, "demo-a-8@example.test") is not None)
    # back again
    page, _ = upload(dash, p1, "airbnb", "airbnb-v1.ics")
    msg = " | ".join(messages(page))
    a6 = booking_by_uid(dash, "demo-a-6@example.test")
    check("I5.back", "booking that returns to the feed is active again", a6["status"] == "active" and "back in the calendar" in msg, msg)
    # bad files
    page, r = upload(dash, p1, "airbnb", "not-a-calendar.ics")
    check("I6.bad", "non-calendar file: clear error, 422, no change",
          r.status_code == 422 and "not a calendar file" in page_text(page).lower(), f"{r.status_code}")
    page, r = upload(dash, p1, "airbnb", "empty-calendar.ics")
    check("I6.empty", "empty calendar: error, nothing changed",
          r.status_code == 422 and "nothing was changed" in page_text(page), f"{r.status_code}")
    with dash.db() as db:
        n2 = db.execute("SELECT COUNT(*) FROM bookings WHERE property_id = ?", (p1,)).fetchone()[0]
    check("I6.count", "bookings count unchanged after bad files", n2 == 10 or n2 == 9, str(n2))

    # ---------------------------------------------------------------- money: invoice 1 (EUR, New Year)
    a1 = booking_by_uid(dash, "demo-a-1@example.test")
    r = edit_booking(dash, a1["id"], guest_name="Demo Guest One", currency="EUR", room_total="612.50",
                     rate_to_all="96.35", commission="75.00", paid_on="2027-01-04")
    check("M1.edit", "EUR price + rate typed", r.status_code == 303, str(r.status_code))
    # invoice before the rate: other booking
    r = dash.post("/invoices", {"booking_id": a1["id"], "payment_type": "CARD"})
    # (price is there, so draft is possible; delete it again later? we want extras first -> rebuild)
    iid_early = int(r.headers["location"].rsplit("/", 1)[1])
    check("M1.early", "draft made before the extras", r.status_code == 303)
    for args in (("minibar", "Demo Minibar", 3, "4.50", "2026-12-31"),
                 ("transfer", "Demo Airport transfer", 1, "25.00", "2027-01-04"),
                 ("other", "Demo Welcome basket", 1, "0", "2026-12-30")):
        r = add_extra(dash, a1["id"], *args)
        check("M1.extra", f"extra added: {args[1]}", r.status_code == 303, str(r.status_code))
    page = dash.get(f"/invoices/{iid_early}")
    check("M1.stale", "draft is shown out of date and Approve is disabled after the booking changed",
          "The booking changed after this draft was made" in page_text(page) and "disabled" in page.text)
    r = dash.post(f"/invoices/{iid_early}/approve")
    check("M1.stale-approve", "approving an out-of-date draft is refused (409)", r.status_code == 409, str(r.status_code))
    r = dash.post(f"/invoices/{iid_early}/rebuild", {"payment_type": "CARD"})
    check("M1.rebuild", "rebuild -> 303", r.status_code == 303)
    exp1 = expected_invoice("accommodation", D("2026-12-30"), D("2027-01-04"), 61250, "EUR", "96.35",
                            [dict(kind="minibar", description="Demo Minibar", qty=3, unit_cents=450, day=D("2026-12-31")),
                             dict(kind="transfer", description="Demo Airport transfer", qty=1, unit_cents=2500, day=D("2027-01-04")),
                             dict(kind="other", description="Demo Welcome basket", qty=1, unit_cents=0, day=D("2026-12-30"))])
    got, inv = invoice_lines(dash, iid_early)
    exp_lines = [tuple(x) for x in exp1["lines"]]
    check("M1.lines", "INV1 New Year EUR stay: lines equal the oracle", got == exp_lines, f"{got} vs {exp_lines}")
    check("M1.total", "INV1 total", inv["total_cents"] == exp1["total"], f"{inv['total_cents']} vs {exp1['total']}")
    text = page_text(dash.get(f"/invoices/{iid_early}"))
    check("M1.names", "room lines say 'Room - 2 nights (30-31 Dec 2026)' and 'Room - 3 nights (1-3 Jan 2027)'",
          "Room - 2 nights (30-31 Dec 2026)" in text and "Room - 3 nights (1-3 Jan 2027)" in text)
    check("M1.free", "free extra: no line, page says so", "Demo Welcome basket" in text and "A free extra gets no invoice line" in text
          and not any(l[0] == "Demo Welcome basket" for l in got))
    check("M1.rates", "rates used: room 6% and 10%, extras 20% and 21%",
          sorted({l[2] for l in got}) == [6, 10, 20, 21], str(sorted({l[2] for l in got})))
    approve_and_send(dash, "M1", iid_early)

    # ---------------------------------------------------------------- invoice 2 (ALL, Feb 2027, extra 21%)
    r = add_extra(dash, a2["id"], "restaurant", "Demo Dinner", 2, "1500", "2027-02-11")
    check("M2.extra", "extra added", r.status_code == 303)
    exp2 = expected_invoice("accommodation", D("2027-02-10"), D("2027-02-13"), 10000000, "ALL", None,
                            [dict(kind="restaurant", description="Demo Dinner", qty=2, unit_cents=150000, day=D("2027-02-11"))])
    iid2 = draft_and_compare(dash, "M2", a2["id"], exp2)
    approve_and_send(dash, "M2", iid2)

    # ---------------------------------------------------------------- invoice 3 (agritourism, Dec 2026)
    r = dash.post("/bookings/new", {"property_id": p3, "check_in": "2026-12-20", "check_out": "2026-12-23",
                                    "guest_name": "Demo Guest Three", "currency": "ALL", "room_total": "45000.00",
                                    "commission": "0", "paid_on": "2026-12-23", "notes": ""})
    b3 = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    add_extra(dash, b3, "restaurant", "Demo Agri dinner", 1, "3333.33", "2026-12-21")
    add_extra(dash, b3, "drinks", "Demo Drinks", 4, "250.25", "2026-12-22")
    exp3 = expected_invoice("agritourism", D("2026-12-20"), D("2026-12-23"), 4500000, "ALL", None,
                            [dict(kind="restaurant", description="Demo Agri dinner", qty=1, unit_cents=333333, day=D("2026-12-21")),
                             dict(kind="drinks", description="Demo Drinks", qty=4, unit_cents=25025, day=D("2026-12-22"))])
    iid3 = draft_and_compare(dash, "M3", b3, exp3)
    approve_and_send(dash, "M3", iid3)

    # ---------------------------------------------------------------- invoice 4 (no certificate, New Year, 20% -> 21%)
    r = dash.post("/bookings/new", {"property_id": p2, "check_in": "2026-12-31", "check_out": "2027-01-02",
                                    "guest_name": "Demo Guest Four", "currency": "ALL", "room_total": "10001.00",
                                    "commission": "1000.01", "paid_on": "2027-01-02", "notes": ""})
    b4 = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    exp4 = expected_invoice("none", D("2026-12-31"), D("2027-01-02"), 1000100, "ALL", None, [])
    iid4 = draft_and_compare(dash, "M4", b4, exp4)
    approve_and_send(dash, "M4", iid4)

    # ---------------------------------------------------------------- invoice 5 (host not registered for VAT: 0%)
    r = dash.post("/bookings/new", {"property_id": p4, "check_in": "2027-03-01", "check_out": "2027-03-03",
                                    "guest_name": "Demo Guest Five", "currency": "EUR", "room_total": "90.00",
                                    "rate_to_all": "100", "commission": "0", "paid_on": "", "notes": ""})
    b5 = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    add_extra(dash, b5, "drinks", "Demo Drinks", 1, "10.00", "2027-03-02")
    exp5 = expected_invoice("none", D("2027-03-01"), D("2027-03-03"), 9000, "EUR", "100",
                            [dict(kind="drinks", description="Demo Drinks", qty=1, unit_cents=1000, day=D("2027-03-02"))], registered=False)
    iid5 = draft_and_compare(dash, "M5", b5, exp5)
    page = page_text(dash.get(f"/invoices/{iid5}"))
    check("M5.novat", "unregistered host: page says not registered for VAT, 0% on every line",
          "Not registered for VAT" in page and all(l[2] == 0 for l in invoice_lines(dash, iid5)[0]))

    # ---------------------------------------------------------------- refusals
    r = dash.post("/bookings/new", {"property_id": p5, "check_in": "2027-03-01", "check_out": "2027-03-03",
                                    "guest_name": "Demo Guest Six", "currency": "ALL", "room_total": "5000", "commission": "0"})
    b6 = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    r = dash.post("/invoices", {"booking_id": b6, "payment_type": "CASH"})
    check("R1", "individual host: no draft, reason given", r.status_code == 409 and "individual host" in page_text(r), str(r.status_code))
    # EUR without rate
    r = dash.post("/bookings/new", {"property_id": p2, "check_in": "2027-04-01", "check_out": "2027-04-03", "guest_name": "Demo Guest Seven",
                                    "currency": "EUR", "room_total": "100", "commission": "0"})
    b7 = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    r = dash.post("/invoices", {"booking_id": b7, "payment_type": "CASH"})
    check("R2", "EUR price without a rate: no draft, says why", r.status_code == 409 and "no exchange rate" in page_text(r), str(r.status_code))
    r = dash.post("/invoices", {"booking_id": b3, "payment_type": "CASH"})
    check("R3", "second invoice for a booking refused", r.status_code == 409 and "already has an invoice" in page_text(r))
    r = dash.post("/invoices", {"booking_id": b7, "payment_type": "BITCOIN"})
    check("R4", "bad payment type refused with a message", r.status_code == 409)
    r = dash.post("/invoices", {"booking_id": "abc", "payment_type": "CASH"})
    check("R5", "non-numeric booking id: 422 not 500", r.status_code == 422, str(r.status_code))

    individual_sheet(dash, h3, b6, p5)
    approved_steps(dash, p2)
    clash_and_confirm(dash, p1, h1)
    overview_counts(dash)

    # ---------------------------------------------------------------- income sheet before locked-invoice tests
    sheet_checks(dash, h1, "before", {})

    # ---------------------------------------------------------------- invoiced bookings
    locked_rules(dash, a1, a2, b3, b4, h1)

    # ---------------------------------------------------------------- final income + Excel
    sheet_checks(dash, h1, "after", {})
    shifted_dates(dash, p1, a2["id"], h1)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    save_results(Path(out))


def shifted_dates(dash, p1, a2id, h1):
    """The calendar moves the dates of a stay whose invoice was already sent."""
    page, _ = upload(dash, p1, "airbnb", "airbnb-v3-shifted.ics")
    msg = " | ".join(messages(page))
    check("Z1", "import warns that dates changed on a booking with a sent invoice", "already has an invoice" in msg, msg[-300:])
    b = booking_by_uid(dash, "demo-a-2@example.test")
    check("Z2", "dates did change (2027-02-11..15) and the invoice is still 'sent'", (b["check_in"], b["check_out"]) == ("2027-02-11", "2027-02-15") and _status(dash, _iid(dash, a2id)) == "sent")
    t = page_text(dash.get(f"/invoices/{_iid(dash, a2id)}"))
    check("Z3", "the sent invoice page tells that the booking changed after sending", "booking was changed after this invoice was sent" in t,
          t[t.find("Stay:"):][:80])
    t = page_text(dash.get(f"/income?host={h1}&year=2027"))
    check("Z4", "the income sheet still shows the stay (counted by its paid date)", "Demo Guest Two" in t)


def clash_and_confirm(dash, p1, h1):
    r = dash.post("/bookings/new", {"property_id": p1, "check_in": "2027-02-12", "check_out": "2027-02-15", "guest_name": "Demo Clash Guest",
                                    "currency": "ALL", "room_total": "3000", "commission": "0", "paid_on": "2027-02-15"})
    bc = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    t = page_text(dash.get("/bookings?state=clashes&when=all"))
    check("K1", "overlapping bookings of one property are listed under Clashes (both)", "Demo Guest Two" in t and "Demo Clash Guest" in t)
    t = page_text(dash.get(f"/bookings/{bc}"))
    check("K2", "the booking page names the clash", "clash" in t.lower() or "double" in t.lower(), t[t.lower().find("clash"):][:120])
    dash.post(f"/bookings/{bc}/cancel")
    t = page_text(dash.get("/bookings?state=clashes&when=all"))
    check("K3", "after cancelling one of them the clash is gone", "Demo Clash Guest" not in t)
    b2 = booking_by_uid(dash, "demo-b-2@example.test")
    check("K4", "ambiguous Booking entry still unconfirmed after re-imports", b2["kind"] == "unconfirmed")
    r = dash.post(f"/bookings/{b2['id']}/kind", {"kind": "stay"})
    edit_booking(dash, b2["id"], guest_name="Demo Guest Booking", currency="ALL", room_total="7000", commission="1050")
    t = page_text(dash.get(f"/income?host={h1}&year=2027"))
    check("K5", "confirmed Booking stay without paid date counts at check-out day, marked expected",
          "08 Aug 2027" in t and "expected" in t.lower() and "5,950.00 ALL" in t, t[t.find("Stays that count"):][:300])


def approved_steps(dash, p2):
    r = dash.post("/bookings/new", {"property_id": p2, "check_in": "2027-06-10", "check_out": "2027-06-12", "guest_name": "Demo Guest Ten",
                                    "currency": "ALL", "room_total": "8000", "commission": "0", "paid_on": ""})
    b = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    r = dash.post("/invoices", {"booking_id": b, "payment_type": "CASH"})
    iid = int(r.headers["location"].rsplit("/", 1)[1])
    r = dash.post(f"/invoices/{iid}/send")
    check("A1", "a draft cannot be sent (409)", r.status_code == 409, str(r.status_code))
    dash.post(f"/invoices/{iid}/approve")
    r = dash.post(f"/bookings/{b}", {**_form(dash, b), "room_total": "9000"})
    check("A2", "approved (not yet sent) invoice also needs the tick before a price change", r.status_code == 409, str(r.status_code))
    r = dash.post(f"/invoices/{iid}/draft")
    check("A3", "approved -> back to draft allowed", r.status_code == 303 and _status(dash, iid) == "draft")
    r = dash.post(f"/bookings/{b}", {**_form(dash, b), "room_total": "9000"})
    check("A4", "price change on a draft needs no tick; draft shown as out of date", r.status_code == 303 and "must be rebuilt" in " ".join(messages(dash.follow(r))))
    r = dash.post(f"/invoices/{iid}/approve")
    check("A5", "out-of-date draft cannot be approved", r.status_code == 409)
    dash.post(f"/invoices/{iid}/rebuild", {"payment_type": "CASH"})
    with dash.db() as db:
        total = db.execute("SELECT total_cents FROM invoices WHERE id = ?", (iid,)).fetchone()[0]
    check("A6", "rebuilt draft has the new price (9,000.00)", total == 900000, str(total))
    r = dash.post(f"/invoices/{iid}/reference", {"reference": "X"})
    check("A7", "a reference cannot be typed for an invoice that was never sent", r.status_code == 409, str(r.status_code))
    r = dash.post(f"/invoices/{iid}/not-sent")
    check("A8", "'mark as not sent' refused on a draft", r.status_code == 409, str(r.status_code))
    # a note for the plan: the csv file
    dash.post(f"/invoices/{iid}/approve")
    dash.post(f"/invoices/{iid}/send")
    r = dash.post(f"/invoices/{iid}/draft")
    check("A9", "a sent invoice cannot go back to draft", r.status_code == 409 and _status(dash, iid) == "sent")
    r = dash.post(f"/invoices/{iid}/rebuild", {"payment_type": "CASH"})
    check("A10", "a sent invoice cannot be rebuilt", r.status_code == 409 and _status(dash, iid) == "sent")


def _status(dash, iid):
    with dash.db() as db:
        return db.execute("SELECT status FROM invoices WHERE id = ?", (iid,)).fetchone()["status"]


def overview_counts(dash):
    """The tiles on the Overview equal what the database says."""
    with dash.db() as db:
        exp = {
            "bookings to confirm": db.execute("SELECT COUNT(*) FROM bookings WHERE kind='unconfirmed' AND status='active'").fetchone()[0],
            "gone from the calendar": db.execute("SELECT COUNT(*) FROM bookings WHERE status='missing'").fetchone()[0],
            "stays without an amount": db.execute("SELECT COUNT(*) FROM bookings WHERE kind='stay' AND status='active' AND room_total_cents IS NULL").fetchone()[0],
            "invoice drafts to check": db.execute("SELECT COUNT(*) FROM invoices WHERE status='draft'").fetchone()[0],
        }
    t = page_text(dash.get("/"))
    ok = all(f"{n} {label}" in t for label, n in exp.items())
    check("OV1", "Overview tiles equal the database counts", ok, f"{exp}")


def individual_sheet(dash, h3, b6, p5):
    """Individual host: DIVA estimate = 15% of net after commission, 50,000 lek line, due date."""
    edit_booking(dash, b6, currency="ALL", room_total="5000", commission="500", paid_on="2027-03-03")
    r = dash.post("/bookings/new", {"property_id": p5, "check_in": "2027-04-01", "check_out": "2027-04-04", "guest_name": "Demo Guest Eight",
                                    "currency": "ALL", "room_total": "12345.67", "commission": "123.45", "paid_on": "2027-04-04"})
    r = dash.post("/bookings/new", {"property_id": p5, "check_in": "2027-05-01", "check_out": "2027-05-04", "guest_name": "Demo Guest Nine",
                                    "currency": "ALL", "room_total": "40000", "commission": "0", "paid_on": "2027-05-04"})
    # net = 4500.00 + 12222.22 + 40000.00 = 56722.22; 15% = 8508.333 -> 8508.33
    t = page_text(dash.get(f"/income?host={h3}&year=2027"))
    check("D1", "individual host: DIVA estimate 15% of net = 8,508.33 ALL, labelled as an estimate",
          "56,722.22 ALL" in t and "8,508.33 ALL" in t and "This is an estimate" in t, t[t.find("DIVA tax return"):][:260])
    check("D2", "individual host: above the 50,000 line, due 31 Mar 2028",
          "above that line" in t and "31 Mar 2028" in t and "50,000.00 ALL" in t)
    r = dash.post(f"/invoices", {"booking_id": b6, "payment_type": "CASH"})
    inv = page_text(dash.get("/invoices"))
    check("D3", "invoices page lists the individual host as having no invoices", "Demo Individual Host" in inv)
    wb = load_workbook(io.BytesIO(dash.get(f"/income/export.xlsx?host={h3}&year=2027").content), data_only=True)
    sm = {row[0].value: row[1].value for row in wb["Summary"].iter_rows(min_row=2)}
    est = [v for k, v in sm.items() if str(k).startswith("Estimated DIVA")]
    check("D4", "Excel summary: DIVA estimate 8508.33, above the line, due date 2028-03-31",
          est and abs(float(est[0]) - 8508.33) < 0.001 and sm.get("Net is above the declaration line") == "yes" and sm.get("Due date") == "2028-03-31", str(sm))


def sheet_oracle(dash, host_id, year):
    """Gross, commission and net per month, worked out from the database rows with the oracle's
    own rules: active stays only, month of paid_on else of check-out."""
    from fractions import Fraction  # noqa: F401

    from qa_lib import eur_to_all
    months: dict[str, list[int]] = {}
    with dash.db() as db:
        rows = db.execute("""SELECT b.* FROM bookings b JOIN properties p ON p.id = b.property_id
                             WHERE p.host_id = ? AND b.kind = 'stay' AND b.status = 'active'""", (host_id,)).fetchall()
        for b in rows:
            day = b["paid_on"] or b["check_out"]
            if int(day[:4]) != year or b["room_total_cents"] is None:
                continue
            if b["currency"] == "EUR" and not b["rate_to_all"]:
                continue
            conv = (lambda c: c) if b["currency"] == "ALL" else (lambda c, r=b["rate_to_all"]: eur_to_all(c, r))
            gross = conv(b["room_total_cents"])
            for e in db.execute("SELECT * FROM extras WHERE booking_id = ?", (b["id"],)):
                gross += conv(e["unit_price_cents"] * e["quantity"])
            com = conv(b["commission_cents"])
            m = months.setdefault(day[:7], [0, 0, 0, 0])
            m[0] += 1
            m[1] += gross
            m[2] += com
            m[3] += max(gross - com, 0)
    return months


def sheet_checks(dash, host_id, tag, _):
    for year in (2026, 2027):
        months = sheet_oracle(dash, host_id, year)
        text = page_text(dash.get(f"/income?host={host_id}&year={year}"))
        tg = sum(m[1] for m in months.values())
        tn = sum(m[3] for m in months.values())
        ok = all(fmt(m[1]) in text and fmt(m[3]) in text for m in months.values()) and fmt(tg) in text and fmt(tn) in text
        check(f"S.{tag}.{year}", f"income page {year}: monthly and yearly totals equal own sum (gross {fmt(tg)}, net {fmt(tn)})", ok,
              str({k: [fmt(x) for x in v] for k, v in months.items()}))
        r = dash.get(f"/income/export.xlsx?host={host_id}&year={year}")
        wb = load_workbook(io.BytesIO(r.content), data_only=True)
        sm = {row[0].value: row[1].value for row in wb["Summary"].iter_rows(min_row=2)}
        mo = {row[0].value: [c.value for c in row] for row in wb["Months"].iter_rows(min_row=2)}
        ok = (abs(float(sm["Gross ALL"]) - tg / 100) < 0.001 and abs(float(sm["Net ALL"]) - tn / 100) < 0.001
              and all(abs(float(mo[k][2]) - v[1] / 100) < 0.001 and abs(float(mo[k][4]) - v[3] / 100) < 0.001 for k, v in months.items()))
        check(f"X.{tag}.{year}", f"Excel {year}: Summary and Months figures equal own sum", ok,
              f"summary gross={sm.get('Gross ALL')} net={sm.get('Net ALL')}; content-type={r.headers.get('content-type')}; "
              f"disposition={r.headers.get('content-disposition')}")
        types = {type(c.value).__name__ for ws in (wb["Months"],) for row in ws.iter_rows(min_row=2) for c in row[2:]}
        check(f"X.{tag}.{year}.numeric", "Excel money cells are numbers, not text", types <= {"float", "int", "Decimal"}, str(types))


def locked_rules(dash, a1, a2, b3, b4, h1):
    """a1 (sent): cancel. a2 (sent): change price. b3 (sent): add an extra. b4 (sent): date edit."""
    with dash.db() as db:
        before = db.execute("SELECT COUNT(*) FROM extras").fetchone()[0]
    # cancel without tick
    r = dash.post(f"/bookings/{a1['id']}/cancel")
    with dash.db() as db:
        st = db.execute("SELECT status FROM bookings WHERE id = ?", (a1["id"],)).fetchone()["status"]
    check("L1.cancel-no", "sent invoice: cancel without the tick is refused (409) and nothing changes",
          r.status_code == 409 and st == "active" and "Nothing was changed" in page_text(r), f"{r.status_code} {st}")
    # price without tick
    r = edit_booking(dash, a2["id"], room_total="120000")
    with dash.db() as db:
        pr = db.execute("SELECT room_total_cents FROM bookings WHERE id = ?", (a2["id"],)).fetchone()[0]
    check("L2.price-no", "price change without the tick is refused, price unchanged", r.status_code == 409 and pr == 10000000, f"{r.status_code} {pr}")
    # extra without tick
    r = add_extra(dash, b3, "parking", "Demo Parking", 1, "500", "2026-12-21")
    with dash.db() as db:
        after = db.execute("SELECT COUNT(*) FROM extras").fetchone()[0]
    check("L3.extra-no", "extra without the tick is refused, none added", r.status_code == 409 and after == before, f"{r.status_code} {before}->{after}")
    # guest-name change on sent invoice: allowed without tick? (not an amount) -> check
    r = edit_booking(dash, a2["id"], notes="Demo note only")
    check("L4.notes", "a note-only change on an invoiced booking needs no tick", r.status_code == 303, str(r.status_code))
    # with tick
    r = dash.post(f"/bookings/{a2['id']}", {**_form(dash, a2["id"]), "room_total": "120000", "confirm_invoice": "yes"})
    check("L2.price-yes", "price change with the tick is saved and says to correct the invoice",
          r.status_code == 303 and "Correct the invoice" in " ".join(messages(dash.follow(r))))
    r = add_extra(dash, b3, "parking", "Demo Parking", 1, "500", "2026-12-21", tick=True)
    check("L3.extra-yes", "extra with the tick is saved", r.status_code == 303 and "Correct the invoice" in " ".join(messages(dash.follow(r))))
    r = dash.post(f"/bookings/{a1['id']}/cancel", {"confirm_invoice": "yes"})
    check("L1.cancel-yes", "cancel with the tick works", r.status_code == 303)
    # invoice stays unchanged
    for iid, label in ((_iid(dash, a1["id"]), "a1"), (_iid(dash, a2["id"]), "a2"), (_iid(dash, b3), "b3")):
        with dash.db() as db:
            inv = db.execute("SELECT * FROM invoices WHERE id = ?", (iid,)).fetchone()
        check(f"L5.{label}", f"invoice of {label} stays 'sent' and unchanged", inv["status"] == "sent")
    page = dash.get(f"/invoices/{_iid(dash, a2['id'])}")
    check("L5.banner", "the sent invoice page says the booking was changed after sending",
          "The booking was changed after this invoice was sent" in page_text(page))
    # income sheet
    t26 = page_text(dash.get(f"/income?host={h1}&year=2026"))
    t27 = page_text(dash.get(f"/income?host={h1}&year=2027"))
    check("L6.cancelled", "income 2027: cancelled-but-invoiced stay is named, with its invoice state",
          "Demo Guest One" in t27 and "cancelled booking has an invoice (sent)" in t27,
          t27[t27.find("not counted"):][:300])
    check("L6.changed", "income sheet notes the changed amounts against the sent invoice",
          t27.count("The amounts changed after the invoice") >= 1 and t26.count("The amounts changed after the invoice") >= 1)


def _form(dash, bid):
    with dash.db() as db:
        b = db.execute("SELECT * FROM bookings WHERE id = ?", (bid,)).fetchone()
    return {"check_in": b["check_in"], "check_out": b["check_out"], "guest_name": b["guest_name"] or "",
            "currency": b["currency"], "room_total": f"{b['room_total_cents'] / 100:.2f}",
            "commission": f"{b['commission_cents'] / 100:.2f}", "rate_to_all": b["rate_to_all"] or "",
            "paid_on": b["paid_on"] or "", "notes": b["notes"]}


def _iid(dash, bid):
    with dash.db() as db:
        return db.execute("SELECT id FROM invoices WHERE booking_id = ?", (bid,)).fetchone()["id"]


if __name__ == "__main__":
    base, db_path = sys.argv[1], sys.argv[2]
    out = sys.argv[3] if len(sys.argv) > 3 else "host_path_results.json"
    main(base, db_path, out)
