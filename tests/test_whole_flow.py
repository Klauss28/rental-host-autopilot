"""One stay through all the parts: calendar file, price, invoice, income, guest message."""

ICS = """BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Airbnb Inc//Demo//EN\r
BEGIN:VEVENT\r
DTSTART;VALUE=DATE:20261230\r
DTEND;VALUE=DATE:20270102\r
UID:demo-flow@example.test\r
SUMMARY:Reserved\r
END:VEVENT\r
END:VCALENDAR\r
"""


def test_a_stay_from_the_calendar_to_the_income_sheet(db, client):
    with db:
        db.execute("INSERT INTO hosts VALUES (1, 'Demo Guesthouse', 'business', 'L00000000X', 1)")
        db.execute(
            """INSERT INTO properties (id, host_id, name, certification, guide)
               VALUES (1, 1, 'Demo room', 'accommodation', 'Free parking behind the building.')"""
        )
    page = client.get("/properties/1").text
    assert "Demo room" in page

    upload = client.post(
        "/properties/1/upload",
        data={"source": "airbnb"},
        files={"file": ("demo.ics", ICS, "text/calendar")},
    )
    assert upload.status_code == 200
    booking = db.execute("SELECT * FROM bookings").fetchone()
    assert (booking["check_in"], booking["check_out"]) == ("2026-12-30", "2027-01-02")

    # The host types the price: EUR 300.00 at 96.5 = 28,950.00 lek for 3 nights.
    with db:
        db.execute(
            """UPDATE bookings SET currency = 'EUR', room_total_cents = 30000,
               commission_cents = 4500, rate_to_all = '96.5', paid_on = '2027-01-02'"""
        )
    client.post("/invoices", data={"booking_id": booking["id"], "payment_type": "CASH"})
    lines = db.execute(
        "SELECT description, vat_percent, gross_cents FROM invoice_lines ORDER BY position"
    ).fetchall()
    assert [tuple(line) for line in lines] == [
        ("Room - 2 nights (30-31 Dec 2026)", 6, 1930000),
        ("Room - 1 night (1 Jan 2027)", 10, 965000),
    ]

    invoice = db.execute("SELECT id FROM invoices").fetchone()["id"]
    client.post(f"/invoices/{invoice}/approve")
    client.post(f"/invoices/{invoice}/send")
    sent = db.execute("SELECT status, fiscal_ref FROM invoices").fetchone()
    assert sent["status"] == "sent"
    assert sent["fiscal_ref"].startswith("TEST-")

    income = client.get("/income", params={"host": 1, "year": 2027}).text
    assert "28,950.00" in income
    assert "DIVA" not in income
