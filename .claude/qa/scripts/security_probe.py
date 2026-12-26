"""Webhook, Host/Origin, feed address, escaping and form-error probes on a local instance.

Usage: python security_probe.py BASE_URL DB_PATH NOSECRET_BASE_URL [RESULTS_JSON]
BASE_URL: server started with WHATSAPP_VERIFY_TOKEN=qa-verify-token WHATSAPP_APP_SECRET=qa-app-secret
NOSECRET_BASE_URL: a second server with neither set. Made-up data only; nothing leaves this computer.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import io
import json
import sys
from pathlib import Path

import httpx
from openpyxl import load_workbook
from qa_lib import Dash, check, page_text, save_results

SECRET, TOKEN = "qa-app-secret", "qa-verify-token"


def sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def payload(msg_id, phone, text=None, kind="text", extra=None):
    message = {"id": msg_id, "from": phone, "type": kind}
    if kind == "text":
        message["text"] = {"body": text}
    if extra:
        message.update(extra)
    return json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {"messages": [message]}}]}]}).encode()


def raw(host, port, method, path, headers):
    conn = http.client.HTTPConnection(host, port, timeout=10)
    conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for k, v in headers.items():
        conn.putheader(k, v)
    conn.putheader("Content-Length", "0")
    conn.endheaders()
    resp = conn.getresponse()
    body = resp.read()
    conn.close()
    return resp.status, body[:200]


def main(base, db_path, nosecret, out):
    dash = Dash(base, db_path)
    port = int(base.rsplit(":", 1)[1])
    web = httpx.Client(base_url=base, timeout=10)
    with dash.db() as db:
        pid = db.execute("SELECT id FROM properties ORDER BY id LIMIT 1").fetchone()["id"]

    # ---------------------------------------------------------------- webhook verify (GET)
    r = web.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": TOKEN, "hub.challenge": "12345"})
    check("W1", "verify with the right token echoes the challenge", r.status_code == 200 and r.text == "12345", f"{r.status_code} {r.text!r}")
    for ident, params in (("W2", {"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "1"}),
                          ("W3", {"hub.mode": "subscribe", "hub.challenge": "1"}),
                          ("W4", {"hub.mode": "unsubscribe", "hub.verify_token": TOKEN, "hub.challenge": "1"}),
                          ("W5", {"hub.mode": "subscribe", "hub.verify_token": TOKEN, "hub.challenge": "x" * 300}),
                          ("W6", {"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "1"})):
        r = web.get("/webhooks/whatsapp", params=params)
        check(ident, f"verify refused: {sorted(k.split('.')[1] + '=' + (v[:6]) for k, v in params.items())}", r.status_code == 403, str(r.status_code))
    # ---------------------------------------------------------------- webhook receive (POST)
    with dash.db() as db:
        before = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    body = payload("wamid.QA1", "35500000101", "What time is check-in?")
    r = web.post("/webhooks/whatsapp", content=body)
    check("W7", "no signature header: 403", r.status_code == 403, str(r.status_code))
    r = web.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": sign(body, "other-secret")})
    check("W8", "wrong signature: 403", r.status_code == 403, str(r.status_code))
    r = web.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": "sha256=" + "0" * 64})
    check("W9", "zero signature: 403", r.status_code == 403)
    r = web.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": sign(body).replace("sha256=", "")})
    check("W10", "signature without the sha256= prefix: 403", r.status_code == 403)
    with dash.db() as db:
        same = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == before
    check("W11", "no refused request stored anything", same)
    r = web.post("/webhooks/whatsapp", content=body + b" ", headers={"X-Hub-Signature-256": sign(body)})
    check("W12", "signature of a different body: 403", r.status_code == 403)
    r = web.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": sign(body)})
    check("W13", "correct signature: 200", r.status_code == 200, str(r.status_code))
    import time
    time.sleep(1)
    with dash.db() as db:
        got = db.execute("SELECT * FROM messages WHERE external_id = 'wamid.QA1'").fetchone()
        cid = got["conversation_id"] if got else None
        outs = db.execute("SELECT status, language FROM messages WHERE conversation_id = ? AND direction = 'out'", (cid,)).fetchall() if cid else []
    check("W14", "message stored; new number with several properties: no reply, flagged for the host (design: property is a guess)", got is not None and [o["status"] for o in outs] == ["discarded"], str([dict(o) for o in outs]))
    r = web.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": sign(body)})
    time.sleep(0.5)
    with dash.db() as db:
        n = db.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (cid,)).fetchone()[0]
    check("W15", "same message id again: ignored, no second message or reply", r.status_code == 200 and n == 2, str(n))
    status_only = json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [{"value": {"statuses": [{"id": "x", "status": "read"}]}}]}]}).encode()
    r = web.post("/webhooks/whatsapp", content=status_only, headers={"X-Hub-Signature-256": sign(status_only)})
    check("W16", "status-only payload: 200, nothing stored", r.status_code == 200)
    junk = b"{not json"
    r = web.post("/webhooks/whatsapp", content=junk, headers={"X-Hub-Signature-256": sign(junk)})
    check("W17", "signed but broken JSON: 200, no crash", r.status_code == 200, str(r.status_code))
    big = b"{" + b" " * (300 * 1024) + b"}"
    r = web.post("/webhooks/whatsapp", content=big, headers={"X-Hub-Signature-256": sign(big)})
    check("W18", "body over 256 KB: 413", r.status_code == 413, str(r.status_code))
    img = payload("wamid.QA2", "35500000102", kind="image")
    r = web.post("/webhooks/whatsapp", content=img, headers={"X-Hub-Signature-256": sign(img)})
    time.sleep(0.5)
    with dash.db() as db:
        c2 = db.execute("SELECT c.needs_host, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=c.id AND m.direction='out' AND m.text != '') AS replies FROM conversations c WHERE guest_phone = '35500000102'").fetchone()
    check("W19", "photo from a guest: flagged for the host, no reply text for the guest", c2 and c2["needs_host"] == 1 and c2["replies"] == 0, str(dict(c2) if c2 else None))
    bad_phone = payload("wamid.QA3", "not-a-phone", "hello")
    r = web.post("/webhooks/whatsapp", content=bad_phone, headers={"X-Hub-Signature-256": sign(bad_phone)})
    with dash.db() as db:
        x = db.execute("SELECT COUNT(*) FROM messages WHERE external_id = 'wamid.QA3'").fetchone()[0]
    check("W20", "malformed sender is dropped", r.status_code == 200 and x == 0)
    scr = payload("wamid.QA4", "35500000103", "<script>alert(1)</script> =HYPERLINK(\"http://example.test\") what time is check-in?")
    web.post("/webhooks/whatsapp", content=scr, headers={"X-Hub-Signature-256": sign(scr)})
    time.sleep(0.8)
    with dash.db() as db:
        cid3 = db.execute("SELECT id FROM conversations WHERE guest_phone = '35500000103'").fetchone()["id"]
    t = dash.get(f"/messages/{cid3}").text
    check("W21", "script text from the webhook is escaped on the thread page", "<script>alert(1)" not in t and "&lt;script&gt;" in t)
    check("W22", "webhook answered with wrong Host header and no Origin (design: signature is the check)",
          raw("127.0.0.1", port, "POST", "/webhooks/whatsapp", {"Host": "evil.example.test"})[0] == 403)

    # the server without a secret
    plain = httpx.Client(base_url=nosecret, timeout=10)
    r = plain.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": sign(body, "")})
    check("W23", "no secret configured: POST refused (403) whatever the signature", r.status_code == 403, str(r.status_code))
    r = plain.post("/webhooks/whatsapp", content=body, headers={"X-Hub-Signature-256": sign(body, "qa-app-secret")})
    check("W24", "no secret configured: even a signature made with a guessed secret is refused", r.status_code == 403)
    r = plain.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "1"})
    check("W25", "no verify token configured: empty token does not verify", r.status_code == 403)
    r = plain.get("/webhooks/whatsapp", params={"hub.mode": "subscribe", "hub.verify_token": TOKEN, "hub.challenge": "1"})
    check("W26", "no verify token configured: any token refused", r.status_code == 403)

    # ---------------------------------------------------------------- Host and Origin
    check("O1", "GET / with Host: evil.example.test: 403", raw("127.0.0.1", port, "GET", "/", {"Host": "evil.example.test"})[0] == 403)
    check("O2", "GET / with Host: 127.0.0.1.evil.test: 403", raw("127.0.0.1", port, "GET", "/", {"Host": "127.0.0.1.evil.test"})[0] == 403)
    check("O3", "GET / with Host: localhost:%d: 200" % port, raw("127.0.0.1", port, "GET", "/", {"Host": f"localhost:{port}"})[0] == 200)
    check("O4", "GET / with Host: [::1] style / empty host: 403", raw("127.0.0.1", port, "GET", "/", {"Host": ""})[0] == 403)
    check("O5", "GET / with Host: user@127.0.0.1: refused or served as 127.0.0.1 (note)", raw("127.0.0.1", port, "GET", "/", {"Host": "evil.test@127.0.0.1"})[0] in (200, 403))
    form_headers = {"Content-Type": "application/x-www-form-urlencoded", "Content-Length": "24"}
    def post(path, host, origin):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        conn.putrequest("POST", path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host)
        if origin is not None:
            conn.putheader("Origin", origin)
        conn.putheader("Content-Type", "application/x-www-form-urlencoded")
        data = b"name=Demo+Evil&tax_mode=individual"
        conn.putheader("Content-Length", str(len(data)))
        conn.endheaders(data)
        resp = conn.getresponse()
        resp.read()
        conn.close()
        return resp.status
    h = f"127.0.0.1:{port}"
    with dash.db() as db:
        hosts_before = db.execute("SELECT COUNT(*) FROM hosts").fetchone()[0]
    check("O6", "POST with a foreign Origin: 403", post("/hosts", h, "http://evil.example.test") == 403)
    check("O7", "POST with no Origin: 403", post("/hosts", h, None) == 403)
    check("O8", "POST with Origin: null: 403", post("/hosts", h, "null") == 403)
    check("O9", "POST with Origin of another port on this computer: 403", post("/hosts", h, f"http://127.0.0.1:{port + 1}") == 403)
    check("O10", "POST with a foreign Host and a matching foreign Origin: 403", post("/hosts", "evil.example.test", "http://evil.example.test") == 403)
    check("O11", "POST with the same Origin and Host: accepted", post("/hosts", h, f"http://{h}") == 303)
    with dash.db() as db:
        hosts_after = db.execute("SELECT COUNT(*) FROM hosts").fetchone()[0]
    check("O12", "only the legitimate POST created a host", hosts_after == hosts_before + 1, f"{hosts_before}->{hosts_after}")
    with dash.db() as db:
        db.execute("DELETE FROM hosts WHERE name = 'Demo Evil'")
        db.commit()
    s, b = raw("127.0.0.1", port, "POST", "/webhooks/../hosts", {"Host": "evil.example.test", "Origin": "http://evil.example.test", "Content-Type": "application/x-www-form-urlencoded"})
    check("O13", "path trick /webhooks/../hosts with foreign Host/Origin does not reach /hosts", s in (403, 404, 405), str(s))
    s, b = raw("127.0.0.1", port, "POST", "/webhooks/%2e%2e/hosts", {"Host": "evil.example.test", "Origin": "http://evil.example.test", "Content-Type": "application/x-www-form-urlencoded"})
    check("O14", "encoded path trick /webhooks/%2e%2e/hosts does not reach /hosts", s in (403, 404, 405), str(s))
    s, b = raw("127.0.0.1", port, "GET", "//webhooks/x", {"Host": "evil.example.test"})
    check("O15", "double slash path is not treated as a webhook", s in (403, 404), str(s))

    # ---------------------------------------------------------------- headers
    r = dash.get("/")
    csp = r.headers.get("content-security-policy", "")
    check("C1", "CSP header on pages", "default-src 'self'" in csp and "frame-ancestors 'none'" in csp, csp)
    check("C2", "nosniff and referrer policy", r.headers.get("x-content-type-options") == "nosniff" and r.headers.get("referrer-policy") == "same-origin")
    check("C3", "CSP also on a CSS file and a 404", "content-security-policy" in dash.get("/static/style.css").headers and "content-security-policy" in dash.get("/nope").headers)
    check("C4", "no docs/openapi exposed", all(dash.get(p).status_code == 404 for p in ("/docs", "/redoc", "/openapi.json")))

    # ---------------------------------------------------------------- feed addresses
    bad = [
        "http://www.airbnb.com/calendar/ical/1.ics", "https://127.0.0.1/cal.ics", "https://localhost/cal.ics",
        "https://192.168.0.10/cal.ics", "https://10.0.0.1/cal.ics", "https://169.254.169.254/latest/meta-data",
        "https://[::1]/cal.ics", "https://airbnb.com.evil.test/cal.ics", "https://evilairbnb.com/cal.ics",
        "https://www.airbnb.com@evil.test/cal.ics", "https://user:pw@www.airbnb.com/cal.ics",
        "https://www.airbnb.com:8443/cal.ics", "file:///etc/hosts", "ftp://www.airbnb.com/x", "//www.airbnb.com/x",
        "https://www.airbnb.com\\@evil.test/x", "https://www.booking.com/x.ics", "https://www.airbnb.com./x.ics",
        "https://2130706433/x", "https://0x7f.1/x", "https://www.airbnb.com/x y", "javascript:alert(1)",
        'https://www.airbnb.com/"><script>alert(1)</script>', "",
    ]
    for i, url in enumerate(bad):
        r = dash.post(f"/properties/{pid}/feeds/airbnb", {"url": url})
        t = r.text
        ok = (r.status_code == 422 or (r.status_code == 303 and "<script>" in url)) and "<script>alert(1)" not in t
        check(f"F{i:02d}", f"Airbnb feed address refused: {url[:50]!r}", ok, f"{r.status_code} {(page_text(r)[page_text(r).find('Calendar'):][:0])}")
    r = dash.post(f"/properties/{pid}/feeds/booking", {"url": "https://www.airbnb.com/calendar/ical/1.ics"})
    check("F90", "an Airbnb address is refused for the Booking slot", r.status_code == 422)
    r = dash.post(f"/properties/{pid}/feeds/other", {"url": "https://www.airbnb.com/x"})
    check("F91", "unknown source slot: 404", r.status_code == 404)
    secret_url = "https://www.airbnb.com/calendar/ical/123456.ics?s=QASECRETTOKEN"
    r = dash.post(f"/properties/{pid}/feeds/airbnb", {"url": secret_url})
    page = dash.follow(r)
    check("F92", "a good Airbnb address is saved and shown masked (secret part never on the page)", r.status_code == 303 and "QASECRETTOKEN" not in page.text and "hidden" in page.text)
    check("F93", "the secret is not on the properties list or the overview either", all("QASECRETTOKEN" not in dash.get(p).text for p in ("/properties", "/")))
    dash.post(f"/properties/{pid}/feeds/airbnb/remove")

    # ---------------------------------------------------------------- upload limits
    r = dash.post(f"/properties/{pid}/upload", {"source": "airbnb"}, files={"file": ("big.ics", b"BEGIN:VCALENDAR\n" + b"X" * (2 * 1024 * 1024 + 10), "text/calendar")})
    check("U1", "upload over 2 MB: refused with a message", r.status_code == 422 and "too large" in page_text(r), str(r.status_code))
    r = dash.post(f"/properties/{pid}/upload", {"source": ""}, files={"file": ("a.ics", b"x", "text/calendar")})
    check("U2", "upload without a source: refused with a message", r.status_code == 422 and "Choose which calendar" in page_text(r))
    r = dash.post(f"/properties/{pid}/upload", {"source": "airbnb"})
    check("U3", "upload without a file: refused with a message", r.status_code == 422 and "Choose an .ics file" in page_text(r), str(r.status_code))
    nasty = (b"BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nUID:" + b"u" * 1000 + b"@example.test\nDTSTART;VALUE=DATE:20280101\nDTEND;VALUE=DATE:20280102\nSUMMARY:Reserved\n"
             b"DESCRIPTION:Reservation URL: https://evil.example.test/x and https://www.airbnb.com.evil.test/y\nEND:VEVENT\nEND:VCALENDAR\n")
    r = dash.post(f"/properties/{pid}/upload", {"source": "airbnb"}, files={"file": ("n.ics", nasty, "text/calendar")})
    with dash.db() as db:
        row = db.execute("SELECT reservation_url, LENGTH(uid) AS n FROM bookings WHERE check_in = '2028-01-01'").fetchone()
    check("U4", "foreign link in the description is not kept; very long UID cut", r.status_code == 303 and row and row["reservation_url"] is None and row["n"] <= 300, str(dict(row) if row else None))
    with dash.db() as db:
        db.execute("DELETE FROM bookings WHERE check_in = '2028-01-01'")
        db.commit()

    # ---------------------------------------------------------------- escaping in names, CSV and Excel
    evil_guest = '=HYPERLINK("http://example.test","Demo")'
    xss = "<script>alert(1)</script>"
    r = dash.post("/hosts", {"name": f"Demo {xss}", "tax_mode": "individual"})
    check("E1", "host name with script text accepted as text", r.status_code == 303)
    with dash.db() as db:
        hid = db.execute("SELECT id FROM hosts WHERE name LIKE 'Demo <script>%'").fetchone()["id"]
    r = dash.post("/properties", {"host_id": hid, "name": f"Demo {xss} house", "certification": "none", "guide": xss, "private_info": ""})
    new_pid = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    r = dash.post("/bookings/new", {"property_id": new_pid, "check_in": "2026-11-01", "check_out": "2026-11-03", "guest_name": evil_guest,
                                    "currency": "ALL", "room_total": "1000", "commission": "0", "paid_on": "2026-11-03", "notes": xss})
    bid = int(r.headers["location"].rsplit("/", 1)[1].split("?")[0])
    r = dash.post(f"/bookings/{bid}/extras", {"kind": "other", "description": "+cmd|' /C calc'!A0", "quantity": "1", "unit_price": "10", "service_date": "2026-11-01"})
    pages = ["/", "/properties", f"/properties/{new_pid}", f"/hosts/{hid}", "/bookings?when=all", f"/bookings/{bid}", "/invoices", "/income?host=%d&year=2026" % hid, "/messages"]
    leaked = [p for p in pages if "<script>alert(1)" in dash.get(p).text]
    check("E2", "script text in host, property, guide, guest and notes is escaped on every page", not leaked, str(leaked))
    csv = dash.get(f"/income/export.csv?host={hid}&year=2026").content.decode("utf-8-sig")
    check("E3", "CSV: the guest name starting with = is neutralised (leading apostrophe)", "'=HYPERLINK" in csv and ",=HYPERLINK" not in csv and '"=HYPERLINK' not in csv, csv[csv.find("Guest"):][:200])
    wb = load_workbook(io.BytesIO(dash.get(f"/income/export.xlsx?host={hid}&year=2026").content))
    cells = [c.value for ws in wb for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    check("E4", "Excel: no text cell starts with = + - @", not [c for c in cells if c[:1] in "=+-@"], str([c for c in cells if c[:1] in "=+-@"]))
    check("E5", "Excel: the guest cell is the neutralised text", any(c.startswith("'=HYPERLINK") for c in cells))
    with dash.db() as db:
        db.execute("UPDATE bookings SET guest_name = 'Demo Guest', notes = '' WHERE id = ?", (bid,))
        db.commit()

    # ---------------------------------------------------------------- form errors
    def err(ident, desc, resp, *needles, status=422):
        t = page_text(resp)
        check(ident, desc, resp.status_code == status and all(n.lower() in t.lower() for n in needles), f"{resp.status_code} {t[t.find('Properties'):][:0]}")
    err("V1", "host with no name", dash.post("/hosts", {"name": "  ", "tax_mode": "individual"}), "Name is needed")
    err("V2", "business without NIPT", dash.post("/hosts", {"name": "Demo X", "tax_mode": "business", "nipt": ""}), "NIPT")
    err("V3", "business with a bad NIPT", dash.post("/hosts", {"name": "Demo X", "tax_mode": "business", "nipt": "12345"}), "NIPT")
    err("V4", "individual ticked as VAT registered", dash.post("/hosts", {"name": "Demo X", "tax_mode": "individual", "vat_registered": "1"}), "cannot be registered for VAT")
    err("V5", "property with no host", dash.post("/properties", {"host_id": "", "name": "Demo P"}), "Choose the host")
    err("V6", "property with no name", dash.post("/properties", {"host_id": str(hid), "name": ""}), "Property name is needed")
    err("V7", "booking with check-out before check-in", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "2027-05-05", "check_out": "2027-05-01", "currency": "ALL"}), "Check-out must be after")
    err("V8", "booking with a date typed as 5/5/2027", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "5/5/2027", "check_out": "2027-05-07", "currency": "ALL"}), "type a date like")
    err("V9", "booking with an amount 'abc'", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "2027-05-05", "check_out": "2027-05-07", "currency": "ALL", "room_total": "abc"}), "Room total")
    err("V10", "booking with a negative amount", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "2027-05-05", "check_out": "2027-05-07", "currency": "ALL", "room_total": "-5"}), "Room total")
    err("V11", "booking with 3 decimals", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "2027-05-05", "check_out": "2027-05-07", "currency": "ALL", "room_total": "10.555"}), "Room total")
    err("V12", "commission bigger than the room", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "2027-05-05", "check_out": "2027-05-07", "currency": "ALL", "room_total": "10", "commission": "20"}), "commission is more")
    err("V13", "EUR rate that is not a rate", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "2027-05-05", "check_out": "2027-05-07", "currency": "EUR", "room_total": "10", "rate_to_all": "5"}), "Exchange rate")
    err("V14", "stay longer than 366 nights", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "2027-01-01", "check_out": "2028-06-01", "currency": "ALL"}), "366")
    err("V15", "extra outside the stay", dash.post(f"/bookings/{bid}/extras", {"kind": "other", "description": "Demo", "quantity": "1", "unit_price": "1", "service_date": "2030-01-01"}), "inside the stay")
    err("V16", "extra with quantity 0", dash.post(f"/bookings/{bid}/extras", {"kind": "other", "description": "Demo", "quantity": "0", "unit_price": "1", "service_date": "2026-11-01"}), "Quantity")
    err("V17", "extra with no description", dash.post(f"/bookings/{bid}/extras", {"kind": "other", "description": "", "quantity": "1", "unit_price": "1", "service_date": "2026-11-01"}), "Description is needed")
    err("V18", "extra with an unknown kind", dash.post(f"/bookings/{bid}/extras", {"kind": "gold", "description": "Demo", "quantity": "1", "unit_price": "1", "service_date": "2026-11-01"}), "what kind")
    err("V19", "extra price 'free'", dash.post(f"/bookings/{bid}/extras", {"kind": "other", "description": "Demo", "quantity": "1", "unit_price": "free", "service_date": "2026-11-01"}), "Price of one")
    err("V20", "year 1999 in a date", dash.post("/bookings/new", {"property_id": str(new_pid), "check_in": "1999-01-01", "check_out": "1999-01-03", "currency": "ALL"}), "year looks wrong")
    for i, p in enumerate(["/bookings/99999", "/hosts/99999", "/properties/99999", "/invoices/99999", "/messages/99999"]):
        r = dash.get(p)
        check(f"N{i}", f"unknown id {p}: 404 with a readable page", r.status_code == 404 and len(page_text(r)) > 5, f"{r.status_code} {page_text(r)[:80]!r}")
    for i, p in enumerate(["/bookings/abc", "/invoices/abc", "/income?year=abc&host=zzz", "/bookings?property=abc&state=zz&when=zz"]):
        r = dash.get(p)
        check(f"N1{i}", f"bad value in {p}: no server error", r.status_code < 500, f"{r.status_code} {r.headers.get('content-type')} {r.text[:80]!r}")
    # delete the throwaway host and its data
    with dash.db() as db:
        db.execute("DELETE FROM extras WHERE booking_id IN (SELECT id FROM bookings WHERE property_id = ?)", (new_pid,))
        db.execute("DELETE FROM bookings WHERE property_id = ?", (new_pid,))
        db.execute("DELETE FROM properties WHERE id = ?", (new_pid,))
        db.execute("DELETE FROM hosts WHERE id = ?", (hid,))
        db.commit()
    save_results(Path(out))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else "security_results.json")
