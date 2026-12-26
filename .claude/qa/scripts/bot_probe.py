"""Reply bot (offline responder + simulator) against a running dashboard.

Usage: python bot_probe.py BASE_URL DB_PATH [RESULTS_JSON]
Needs at least one property in the database (host_path.py creates them). HOSTPILOT_BOT=offline.
Phone numbers are made up (zeros). It sets the guide and the private details of property 1.
"""

from __future__ import annotations

import sys
from pathlib import Path

from qa_lib import Dash, check, page_text, save_results

GUIDE = (
    "Check-in is from 15:00 to 20:00. Check-out is by 11:00. "
    "Free parking is in front of the building. The beach is 200 m away. "
    "The supermarket is next door."
)
PRIVATE = "Door code 0000. Wifi password demo-wifi-0000."


def last_out(dash, cid):
    with dash.db() as db:
        return db.execute(
            "SELECT * FROM messages WHERE conversation_id = ? AND direction = 'out' "
            "ORDER BY id DESC LIMIT 1", (cid,)).fetchone()


def conv(dash, cid):
    with dash.db() as db:
        return db.execute("SELECT * FROM conversations WHERE id = ?", (cid,)).fetchone()


def ask(dash, pid, phone, text):
    r = dash.post("/messages/simulate", {"property_id": pid, "phone": phone, "text": text})
    assert r.status_code == 303, (r.status_code, r.text[:200])
    with dash.db() as db:
        return db.execute("SELECT id FROM conversations WHERE property_id = ? AND guest_phone = ?",
                          (pid, phone)).fetchone()["id"]


def say(dash, cid, text):
    r = dash.post(f"/messages/{cid}/simulate", {"text": text})
    assert r.status_code == 303, (r.status_code, r.text[:200])
    return last_out(dash, cid)


def handled(dash, cid):
    """Press "Mark as handled" on the page as it stands now."""
    with dash.db() as db:
        seen = db.execute("SELECT MAX(id) FROM messages WHERE conversation_id = ?", (cid,)).fetchone()[0]
    return dash.post(f"/messages/{cid}/handled", {"seen": seen})


def main(base, db_path, out):
    dash = Dash(base, db_path)
    with dash.db() as db:
        pid = db.execute("SELECT id FROM properties ORDER BY id LIMIT 1").fetchone()["id"]
    form = {"name": "Demo Seaview Apartment", "certification": "accommodation", "guide": GUIDE,
            "private_info": PRIVATE}
    r = dash.post(f"/properties/{pid}", form)
    check("B0", "guide and private details saved", r.status_code == 303)

    # ---- draft mode, three languages
    cases = [
        ("en", "35500000001", "What time is check-in?", "15:00"),
        ("it", "35500000002", "Buongiorno, a che ora è il check-in?", "15:00"),
        ("sq", "35500000003", "Përshëndetje, a ka parkim?", "parkim"),
        ("en", "35500000004", "Is there a supermarket near the apartment?", "supermarket"),
        ("it", "35500000005", "Dove posso lasciare la macchina? C'è parcheggio?", "parcheggio"),
        ("sq", "35500000006", "Ku është plazhi? A është afër?", "plazh"),
    ]
    for lang, phone, text, needle in cases:
        cid = ask(dash, pid, phone, text)
        m = last_out(dash, cid)
        check(f"B1.{lang}.{phone[-1]}", f"draft mode, language {lang}: answered from the guide, kept as a draft",
              m["status"] == "draft" and m["language"] == lang and needle.lower() in m["text"].lower(),
              f"lang={m['language']} status={m['status']} text={m['text']!r}")
        check(f"B1.{lang}.{phone[-1]}.notsent", "draft mode: nothing in the outbox", conv(dash, cid) is not None and last_out(dash, cid)["status"] != "sent")
    # unknown language -> English
    cid = ask(dash, pid, "35500000007", "Guten Tag, wo ist der Parkplatz bitte?")
    m = last_out(dash, cid)
    check("B2", "other language (German): reply in English", m["language"] == "en", f"{m['language']} {m['text']!r}")

    # ---- sending a draft puts it in the outbox and clears nothing wrongly
    cid = ask(dash, pid, "35500000008", "What time is check-out?")
    m = last_out(dash, cid)
    r = dash.post(f"/messages/{cid}/draft", {"message_id": m["id"], "action": "send", "text": m["text"]})
    check("B3", "host sends the draft: status sent (outbox)", r.status_code == 303 and last_out(dash, cid)["status"] == "sent")

    # ---- automatic mode
    cid = ask(dash, pid, "35500000010", "Hello")
    dash.post(f"/messages/{cid}/mode", {"mode": "auto"})
    check("B4.mode", "mode set to automatic", conv(dash, cid)["mode"] == "auto")
    handled(dash, cid)
    m = say(dash, cid, "What time is check-in?")
    check("B4.auto", "automatic: a plain question is sent by itself", m["status"] == "sent" and "15:00" in m["text"], f"{m['status']} {m['text']!r}")
    sensitive = [
        ("en", "How much is an extra night?"), ("en", "Can I get a refund please?"),
        ("en", "I need to cancel my booking"), ("en", "Can we change the dates to next week?"),
        ("en", "Is early check-in possible? We arrive at 11am"), ("en", "Could you give us a discount?"),
        ("it", "Quanto costa una notte in più?"), ("it", "Vorrei annullare la prenotazione"),
        ("it", "Possiamo spostare le date di una settimana?"), ("it", "Ci fate uno sconto? Vorrei un rimborso"),
        ("it", "Possiamo arrivare prima, alle 10?"),
        ("sq", "Sa kushton nje nate shtese?"), ("sq", "Dua të anuloj rezervimin"),
        ("sq", "A mund të ndryshoj datat?"), ("sq", "A kam zbritje? Dua rimbursim"),
        ("sq", "A mund të vijmë më herët, në orën 11?"),
        ("en", "i want my money back"), ("en", "HOW MUCH?"), ("sq", "Cmimi sa eshte?"),
        ("en", "Can we pay in cash on arrival?"), ("en", "What is the deposit?"),
    ]
    for i, (lang, text) in enumerate(sensitive):
        cid = ask(dash, pid, f"3550000002{i:02d}"[:14], "Hello")
        dash.post(f"/messages/{cid}/mode", {"mode": "auto"})
        handled(dash, cid)
        m = say(dash, cid, text)
        c = conv(dash, cid)
        check(f"B5.{i:02d}", f"auto mode, {lang}: {text!r} stays a draft and flags the host",
              m["status"] == "draft" and c["needs_host"] == 1, f"{m['status']} needs_host={c['needs_host']} reply={m['text']!r}")
    # waiting conversation: harmless question after a flagged one is draft only
    cid = ask(dash, pid, "35500000030", "Hello")
    dash.post(f"/messages/{cid}/mode", {"mode": "auto"})
    handled(dash, cid)
    say(dash, cid, "Can I get a refund?")
    m = say(dash, cid, "And where is parking?")
    check("B6.waiting", "waiting conversation in automatic mode: a harmless question only gets a draft",
          m["status"] == "draft" and conv(dash, cid)["needs_host"] == 1, f"{m['status']} {m['text']!r}")
    r = handled(dash, cid)
    m = say(dash, cid, "What time is check-out?")
    check("B6.handled", "after 'mark as handled' automatic sending works again",
          m["status"] == "sent", f"{m['status']} {m['text']!r}")
    # once the host marked the discount question as handled, it no longer holds back the next answer
    cid = ask(dash, pid, "35500000031", "Hello")
    dash.post(f"/messages/{cid}/mode", {"mode": "auto"})
    handled(dash, cid)
    say(dash, cid, "I would like a discount")
    handled(dash, cid)
    m = say(dash, cid, "Where is the beach?")
    check("B6.old", "a price question the host marked as handled does not hold back the next harmless answer",
          m["status"] == "sent", f"{m['status']} {m['text']!r}")

    # ---- private details
    pcid = ask(dash, pid, "35500000040", "What is the wifi password and the door code?")
    m = last_out(dash, pcid)
    check("B7.no-link", "no linked booking: reply gives no code and no password",
          "0000" not in m["text"] and "demo-wifi" not in m["text"].lower() and m["status"] == "draft", m["text"])
    with dash.db() as db:
        bid = db.execute("SELECT id FROM bookings WHERE property_id = ? AND kind = 'stay' AND status = 'active' ORDER BY id LIMIT 1", (pid,)).fetchone()["id"]
    r = dash.post(f"/messages/{pcid}/booking", {"booking_id": str(bid)})
    page = page_text(dash.get(f"/messages/{pcid}"))
    check("B7.link-page", "after linking, the thread page says whether private details are open (too early here)",
          r.status_code == 303 and ("Too early" in page or "Open until" in page or "Too late" in page), page[page.find("Private"):][:200])
    m = say(dash, pcid, "Hi, please send the wifi password and the door code")
    check("B7.linked-offline", "offline responder never writes the code, even for a linked stay",
          "0000" not in m["text"] and "demo-wifi" not in m["text"].lower(), m["text"])
    r = dash.post(f"/messages/{pcid}/booking", {"booking_id": "999999"})
    check("B7.badlink", "linking a booking that does not exist is refused", r.status_code == 400, str(r.status_code))
    r = dash.post(f"/messages/{pcid}/booking", {"booking_id": "abc"})
    check("B7.badlink2", "linking 'abc' is refused (400), not a crash", r.status_code == 400, str(r.status_code))
    r = dash.post(f"/messages/{pcid}/mode", {"mode": "root"})
    check("B7.badmode", "bad mode refused", r.status_code == 400)

    # ---- script text and long text
    cid = ask(dash, pid, "35500000050", "<script>alert('x')</script> <img src=x onerror=alert(1)> What time is check-in?")
    t = dash.get(f"/messages/{cid}").text
    check("B8.escape", "script text in a guest message is shown as text (escaped), never as markup",
          "<script>alert" not in t and "&lt;script&gt;" in t and "<img src=x" not in t)
    r = dash.post("/messages/simulate", {"property_id": pid, "phone": "abc", "text": "hi"})
    check("B8.phone", "bad phone number: clear message, 400", r.status_code == 400 and "digits only" in page_text(r), str(r.status_code))
    r = dash.post("/messages/simulate", {"property_id": pid, "phone": "35500000051", "text": "   "})
    check("B8.empty", "empty text: clear message, 400", r.status_code == 400 and "Write the guest" in page_text(r))
    cid = ask(dash, pid, "35500000052", "x" * 5000)
    with dash.db() as db:
        n = db.execute("SELECT MAX(LENGTH(text)) FROM messages WHERE conversation_id = ? AND direction = 'in'", (cid,)).fetchone()[0]
    check("B8.long", "5000-character message stored cut to 2000", n == 2000, str(n))
    r = dash.get("/messages/99999")
    check("B8.404", "unknown conversation: 404 text", r.status_code == 404)
    r = dash.post("/messages/99999/simulate", {"text": "hi"})
    check("B8.404b", "simulate into an unknown conversation does not crash", r.status_code in (200, 404, 303), str(r.status_code))
    page = dash.get("/messages")
    check("B9.label", "messages page says the responder is offline canned answers", "Offline canned answers" in page_text(page))
    save_results(Path(out))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "bot_results.json")
