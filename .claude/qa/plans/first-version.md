# First version: host path, money, bot, security, layout

Covers: the whole first version of the dashboard as a user meets it: hosts and properties, iCal import, prices and extras, invoice drafts to the fake provider, income sheet and exports, locked-invoice rules, reply bot (offline responder), webhook and security rules (SEC-1 to SEC-8), layout at 1024 px and 375 px.
Environments: local only (own database, own port).
Setup: `python .claude/qa/scripts/run_all.py` does all of this. By hand:

```
PYTHONPATH=<worktree>/src HOSTPILOT_BOT=offline HOSTPILOT_TODAY=2026-12-26 HOSTPILOT_DB=<tmp>/main.db \
  WHATSAPP_VERIFY_TOKEN=qa-verify-token WHATSAPP_APP_SECRET=qa-app-secret <main-checkout>/.venv/Scripts/python.exe -m hostpilot serve --port 8031
(a second server on another port with an empty database and no WHATSAPP_* variables, for the "no secret" and empty-state checks)
cd .claude/qa/scripts
python host_path.py     http://127.0.0.1:8031 <tmp>/main.db <out.json>   # needs an EMPTY database
python bot_probe.py     http://127.0.0.1:8031 <tmp>/main.db <out.json>   # after host_path
python security_probe.py http://127.0.0.1:8031 <tmp>/main.db http://127.0.0.1:<empty-server-port> <out.json>
cp <tmp>/main.db <tmp>/copy.db; PYTHONPATH=<worktree>/src:. python private_window.py <tmp>/copy.db <out.json>
```

Run the four in that order on one fresh database: `security_probe.py` uploads a one-event calendar, which turns the other future Airbnb bookings of property 1 into "missing".

## Scenario: host path from calendar to Excel   [automated: scripts/host_path.py]
  Given three hosts (business with VAT, business without VAT, individual) and five properties
  When Airbnb and Booking files are imported, re-imported, changed, cancelled and shifted
  Then new/changed/missing/returned counts are right, host-typed data survives, Booking "CLOSED" stays unconfirmed until the host decides, and bad or empty files change nothing

## Scenario: invoice money to the cent   [automated: scripts/host_path.py, oracle in scripts/qa_lib.py]
  Given stays over 2026-12-31/2027-01-01 (accommodation, none), an agritourism stay, a stay of a host not registered for VAT, EUR and ALL prices, extras at 20/21/6/0 percent and a free extra
  When a draft is made, approved and sent to the fake provider
  Then every stored line, the per-rate totals and the page equal an independent calculation (exact fractions, half up), a second send is refused, a stale draft cannot be approved

## Scenario: invoiced bookings   [automated: scripts/host_path.py]
  Given a sent invoice
  When the host cancels, changes the price or adds an extra, without and with the tick
  Then without the tick nothing changes (409, plain message); with it the change is saved and the invoice stays as sent; the income sheet names the cancelled stay and notes changed amounts

## Scenario: income sheet and Excel   [automated: scripts/host_path.py]
  Then monthly and yearly totals on the page and in the Excel file (read with openpyxl) equal a sum worked out from the database rows; money cells are numbers; the individual host gets the 15 percent DIVA estimate, the 50,000 line and the due date

## Scenario: reply bot   [automated: scripts/bot_probe.py]
  Albanian, Italian, English and German questions; draft mode keeps everything as drafts; automatic mode sends a plain question and keeps 21 sensitive questions (price, refund, cancellation, date change, early check-in, payment) as drafts with the host flagged; a waiting conversation gets drafts only; private details never in an offline reply

## Scenario: private details window   [automated: scripts/private_window.py]
  White-box: the prompt holds the door code only for a linked, active stay of the same property from the day before check-in to the check-out day; guest text is never in the system prompt

## Scenario: webhook, Host/Origin, feed addresses, escaping, form errors   [automated: scripts/security_probe.py]
  Signature, verify token, replay, oversize, non-text, wrong Host and Origin, path tricks, 24 refused feed addresses, upload limits, script text in every field, CSV/Excel neutralising, 20 form errors, unknown ids

## Scenario: layout and console   [manual, Browser pane]
  At 1024 px and 375 px: no horizontal overflow on Overview, Bookings, Booking, Properties, Property, Invoices, Invoice, Income, Messages, Conversation; empty states on a database with no data; no console errors; a deliberately inline script/style/image is blocked by the CSP (proves the console reports violations)
  Check with `javascript_tool`: `document.documentElement.scrollWidth <= innerWidth` and no element outside `.scroll` with `right > innerWidth`. The function is lost on every navigation, so send it in each call (use `browser_batch`).

## Scenario: overview link to the room total   [manual, Browser pane]
  Demo database, Overview "Add the amount" link, type "250,50" (decimal comma), Save: "Booking saved."

## Not covered (needs credentials or a network the project forbids)
- easyPos test address with a real token, real Booking/Airbnb feed fetch (address saving and refusals only), WhatsApp send, Claude replies (offline responder only).
- Provider outcomes "failed" and "unknown" end to end: the fake provider only succeeds. The 21 percent refusal under `HOSTPILOT_PROVIDER=easypos` was checked with a dummy token (refused before any request).

## Regression watch list
- Rate on the date of the night: the New Year stays in `host_path.py` (M1, M4).
- Spread of the room total (remainder to the first nights): M1 has a remainder of 3 cents.
- Locked invoice states: L1-L6, A1-A10, Z1-Z4.
- Automatic mode after "Mark as handled": B6.handled (known failing, see run report 2026-12-26).

## Notes
- The scripts talk to the server over HTTP and read the SQLite file directly for checks; delete the database file between full runs (the server opens a connection per request, so it needs no restart).
- Forms are `application/x-www-form-urlencoded`; every POST needs `Origin` equal to the server address.
- Redirect messages ("Booking saved.") live in memory and are read once: follow the redirect immediately.
- `fmt()` in qa_lib shows cents as `1,234.56`; the pages use the same format plus " ALL".
- Browser pane viewport is 1024 px wide at "desktop"; emulate 375 with `resize_window`, reset with `preset: desktop`.
- Spawning the venv python from PowerShell `Start-Process` gives a launcher pid; stop with `taskkill /PID <pid> /T /F`.
