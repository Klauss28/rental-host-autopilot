Verdict: Pass with caveats
Tested SHA: 3ad1877a2be35c238d44e21c514fbfdb77916401

# QA report: first version (branch feature/first-version)

Date: 2026-12-26. Environment: local, own database in a temp folder, own ports (8031 main data, 8032 empty database and no WhatsApp secret, 8033 demo data, 8034 provider-setting checks), `HOSTPILOT_BOT=offline`, `HOSTPILOT_TODAY=2026-12-26`. Python 3.14.5. Built-in browser pane for layout and console. Synthetic data only. Report path: `.claude/qa/runs/2026-12-26-first-version/report.md` (default layout).

## Verdict in one paragraph

All money, calendar, locked-invoice, income, Excel, webhook, Host/Origin, feed-address, escaping and layout checks passed: 313 automated checks, 312 passed, 1 failed (D-1). The money is right to the cent on every invoice I worked out independently, including the New Year 2026/2027 stay. One real defect in the reply bot (D-1, medium): "Mark as handled" does not bring automatic mode back. It fails safe (more drafts, never an unwanted send), so I rate the build Pass with caveats; fix D-1 before real use. Several small findings (O-1 to O-5) are listed below.

## What was tested

| # | Area | Result | Evidence |
|---|------|--------|----------|
| 1 | Host path: 3 hosts (business with VAT, business without VAT, individual), 5 properties, certificate kinds none/accommodation/agritourism | Pass | `host_path.log` H1 |
| 1 | iCal import by file: Airbnb stay/block, DTEND = check-out day, reservation link and last 4 digits kept, repeating and unusable entries skipped with a message | Pass | I1.* |
| 1 | Booking "CLOSED - Not available" arrives unconfirmed; no draft (409, explained); income sheet names it as not counted; host marks it block or stay | Pass | I2.*, K4, K5 |
| 1 | Re-import: 0 new, no duplicates, typed guest/price kept | Pass | I3.* |
| 1 | Changed dates update the booking; future entry gone from the feed becomes "missing", not deleted; returns active; cancelled entry reported and the existing booking marked gone from the calendar | Pass | I4.*, I5 |
| 1 | Not-a-calendar file and empty calendar: 422, plain message, nothing changed | Pass | I6.* |
| 1 | Room total entered from the Overview link in the browser ("Add the amount", typed `250,50`, Save: "Booking saved.") | Pass | browser, demo data |
| 1 | Extras at different rates (20 %, 21 %, 6 % agritourism restaurant, 0 % unregistered host), free extra (no line, page says so) | Pass | M1 to M5 |
| 1 | Draft, stale draft cannot be approved (button disabled and 409), rebuild, approve, send to fake provider (`TEST-` reference), second send refused (409), approved to draft, sent cannot go back or be rebuilt, a draft cannot be sent | Pass | M*.approve/send/twice, A1 to A10 |
| 1 | Refusals: individual host, EUR without rate, unconfirmed, second invoice, bad payment type, non-numeric id | Pass | R1 to R5, I2.noinvoice |
| 1 | Income sheet, CSV and Excel download (right content type and file name) | Pass | S.*, X.* |
| 1 | Clashes: overlapping bookings listed and named; gone after cancelling one | Pass | K1 to K3 |
| 2 | Money to the cent (see hand calculations below) | Pass | M1 to M5, `qa_lib.py` oracle |
| 2 | Income sheet monthly and yearly totals equal own sum, Excel (openpyxl) Summary and Months figures equal own sum, money cells are numbers | Pass | S.before/after.2026/2027, X.* |
| 2 | Individual host: DIVA estimate 15 % of net = 8,508.33 ALL, labelled estimate, above the 50,000 line, due 31 Mar 2028; same in Excel | Pass | D1 to D4 |
| 3 | Sent invoice: cancel, price change, extra without the tick refused (409, "Nothing was changed"), nothing changes; note-only change needs no tick; with the tick each is saved and the message says to correct the invoice with the provider; invoice stays "sent" | Pass | L1 to L5 |
| 3 | Income sheet after those: cancelled stay named ("This cancelled booking has an invoice (sent)"), totals exclude it; price and extra changes counted with the note "The amounts changed after the invoice: this sheet 123,000.00 ALL, invoice 103,000.00 ALL" | Pass | L6, S.after.* |
| 3 | Calendar moves the dates of a stay with a sent invoice: import warns, invoice unchanged, invoice page says the booking changed | Pass | Z1 to Z4 |
| 4 | Bot, draft mode: English, Italian, Albanian questions answered from the guide in the guest's language, kept as drafts; German gets English; host sends a draft: outbox | Pass | B1 to B3 |
| 4 | Bot, automatic mode: plain question sent by itself; 21 price, refund, cancellation, date change, early check-in, discount, deposit, "money back" questions in sq/it/en all stay drafts and flag the host | Pass | B4, B5.00 to B5.20 |
| 4 | Waiting conversation in automatic mode gets drafts only | Pass | B6.waiting |
| 4 | After "Mark as handled", a harmless question is sent again | **Fail** | B6.handled, D-1 |
| 4 | Private details: no linked booking, and linked too early: offline reply gives no code or wifi; bad link, bad mode refused; script text in a guest message escaped; bad phone and empty text give clear 400 messages; 5,000 characters cut to 2,000 | Pass | B7, B8 |
| 4 | Private details window (white box, prompt built the way the app builds it): closed 2 days before, open day before check-in to check-out day, closed after; closed for another property, no link, block, cancelled, missing, unconfirmed; guest text never in system prompt; a typed guide cannot close its tag | Pass | `private_window.log` P1 to P13 |
| 5 | Webhook GET verify: right token echoes challenge; wrong, missing, empty, wrong mode, 300-character challenge: 403 | Pass | W1 to W6 |
| 5 | Webhook POST: no / wrong / zero / unprefixed signature and signature of another body: 403 and nothing stored; right signature: 200, stored; replay of one message id ignored; status-only payload, broken JSON: 200; over 256 KB: 413; photo: flagged, no reply text; bad sender dropped; new number with several properties: no reply, flagged | Pass | W7 to W21 |
| 5 | Server with no secret / no token: POST always 403 (also with a guessed signature), empty token does not verify | Pass | W23 to W26 |
| 5 | Wrong Host (evil name, `127.0.0.1.evil.test`, empty): 403; `localhost` allowed; foreign, missing, `null` and other-port Origin on POST: 403; foreign Host with matching foreign Origin: 403; only the legitimate POST created data; `/webhooks/../hosts`, `/webhooks/%2e%2e/hosts`, `//webhooks/x` do not bypass | Pass | O1 to O15, W22 |
| 5 | Headers: CSP, nosniff, same-origin referrer on pages, CSS and 404; no `/docs`, `/openapi.json` | Pass | C1 to C4 |
| 5 | Feed addresses: 24 bad ones refused with 422 (http, 127.0.0.1, localhost, private ranges, metadata address, IPv6, look-alike and suffix domains, user:password, port, file:, ftp:, javascript:, backslash, trailing dot, decimal/hex IP, spaces, empty); Airbnb address refused in the Booking slot; unknown slot 404; good address saved and shown masked, secret part never on any page | Pass | F00 to F93 (no address was fetched) |
| 5 | Upload: over 2 MB, no source, no file refused with messages; foreign link in an event description not kept; 1,000-character UID cut | Pass | U1 to U4 |
| 5 | Script text in host, property, guide, guest, notes, guest message and webhook message: escaped on 9 pages; 0 scripts and 0 images in the browser DOM; no console error on the pages visited | Pass | E1, E2, W21, browser |
| 5 | CSV and Excel: text starting with `=` or `+` neutralised with a leading apostrophe | Pass | E3 to E5 |
| 5 | CSP is enforced in the browser: a deliberately injected inline style, inline script and external image were all blocked and logged; the app's own pages logged nothing | Pass | browser console |
| 5 | 20 form errors (name, NIPT, VAT for individual, host, dates, amounts, negative, 3 decimals, commission, rate, 366 nights, extra outside stay, quantity, kind, year): 422 with a message that names the field | Pass | V1 to V20 |
| 5 | Provider settings: `easypos` chosen with no token: page says so, send refused (409), invoice stays approved; with a dummy token and a 21 % line: refused before any request, invoice stays approved | Pass | ad hoc on port 8034 |
| 6 | Layout 1024 px (empty database, 7 pages) and 375 px (10 pages with data): no horizontal overflow, nothing outside the scroll boxes wider than the screen | Pass | browser, `scrollWidth` = viewport |
| 6 | Empty states on a fresh database: Overview, Bookings, Add booking, Properties, Invoices, Income (and CSV/Excel 404 text), Messages, simulator without property | Pass | browser and HTTP |

## Hand calculations (independent of the app)

Prices include VAT. Net = gross / (1 + rate), rounded half up; VAT = gross minus net. Room total spread evenly over the nights, left-over cents to the first nights. The scripts compute the same with exact fractions from the design rules (`qa_lib.py`), and I redid these three by hand.

**Invoice A: New Year stay, 30 Dec 2026 to 4 Jan 2027, accommodation certificate, EUR 612.50 at 96.35, extras.**
- Room: 61,250 x 96.35 = 5,901,437.5 cents, half up 5,901,438 (59,014.38 ALL). 5,901,438 / 5 nights = 1,180,287 remainder 3, so nights 1 to 3 get 1,180,288 and nights 4 and 5 get 1,180,287.
- Nights 30 and 31 Dec at 6 %: 2,360,576 gross; net 2,360,576 / 1.06 = 2,226,958.49 -> 2,226,958; VAT 133,618. Line "Room - 2 nights (30-31 Dec 2026)": 23,605.76 / 22,269.58 / 1,336.18.
- Nights 1, 2, 3 Jan at 10 %: 1,180,288 + 1,180,287 + 1,180,287 = 3,540,862; net 3,540,862 / 1.10 = 3,218,965.45 -> 3,218,965; VAT 321,897. Line "Room - 3 nights (1-3 Jan 2027)": 35,408.62 / 32,189.65 / 3,218.97.
- Minibar 31 Dec, 3 x EUR 4.50 = 13.50 x 96.35 = 1,300.725 -> 1,300.73 ALL at 20 %: net 108,394.17 -> 108,394, VAT 21,679.
- Airport transfer 4 Jan (check-out day), EUR 25 x 96.35 = 2,408.75 ALL at 21 %: net 199,070.25 -> 199,070, VAT 41,805.
- Free "welcome basket": no line, the page says it was left out.
- Total 5,901,438 + 130,073 + 240,875 = 6,272,386 = **62,723.86 ALL**. The app's stored lines and total match to the cent.

**Invoice B: 31 Dec 2026 to 2 Jan 2027, no certificate, ALL 10,001.00.** 1,000,100 / 2 = 500,050 per night. 31 Dec at 20 %: net 416,708.33 -> 416,708, VAT 83,342. 1 Jan at 21 %: net 413,264.46 -> 413,264, VAT 86,786. Total 10,001.00. Matches.

**Invoice C: agritourism, 20 to 23 Dec 2026, ALL 45,000.00, restaurant 3,333.33 at 6 %, drinks 4 x 250.25 = 1,001.00 at 20 %.** Room 6 %: net 4,245,283.02 -> 4,245,283, VAT 254,717. Restaurant 6 %: net 314,465.09 -> 314,465, VAT 18,868. Drinks 20 %: net 83,416.67 -> 83,417, VAT 16,683. Total 49,334.33 ALL. Matches.

Also checked by the oracle: invoice D (Feb 2027, 3 nights at 10 % plus a 2 x 1,500.00 restaurant at 21 %, total 103,000.00) and invoice E (host not registered for VAT, 0 % on every line, EUR at rate 100).

**Income sheet.** Host "Demo Business Host", 2026: Dec 49,334.33 (invoice C only; it later becomes 49,834.33 after a 500.00 parking extra added with the tick). 2027 after the changes: Jan 10,001.00 gross, 1,000.01 commission, 9,000.99 net; Feb 123,000.00 (price changed to 120,000.00 plus the 3,000.00 restaurant); year gross 133,001.00, net 132,000.99. The cancelled New Year stay is named, not counted. The page and the Excel Summary and Months sheets match these sums; Excel money cells are numbers.

## Defects

### D-1 (medium): "Mark as handled" does not bring automatic mode back

Steps (script `bot_probe.py`, B6.handled; checked again by hand):
1. Property with a guide. Start a conversation, set it to Automatic, mark as handled.
2. Guest writes "Can I get a refund?". Result: draft, conversation flagged "waiting".
3. Host presses "Mark as handled" (flag cleared, `needs_host` = 0), without writing a reply.
4. Guest writes a harmless question: "What time is check-out?"

Expected (brief and design: a waiting conversation gets drafts only until it is marked as handled; automatic sends if the guest's message has no price/refund word and the conversation is not waiting): the answer is sent by itself.
Actual: the answer stays a draft, the conversation is flagged again, and the reason shown to the host is the price/refund text although the new message is harmless ("The guest writes about price, payment, a refund, a cancellation or a change of dates. Only you can agree to that.").
Cause (from reading `bot/service.py`, for the fix): `_guest_asked_for_the_host` looks at every guest message since the last reply that was actually sent, so an earlier refund message with no sent reply keeps blocking, whatever "handled" says. The same keeps a conversation in drafts after "handled" when the guest wrote a discount message earlier (B6.taint, passes, shown as current behaviour). Workaround: the host sends a reply through the app.
Severity: medium. It fails safe: nothing unwanted is sent, but the host cannot hand a conversation back to the bot, and the flag reason is misleading.

## Other findings (not defects against the design, for the tech lead)

- O-1 (low): a non-number in a URL or hidden form field gives a raw JSON 422 page (`/bookings/abc`, `/invoices/abc`, a POST to `/messages/simulate` with no fields). Reachable only by typing a URL.
- O-2 (low): on an approved invoice, when the provider setting is wrong, the page shows the red "not set up correctly" banner and still shows an enabled "Send to the provider" button. A click gives a clear 409 message and sends nothing.
- O-3 (info): a feed entry marked CANCELLED that was already imported shows in the app as "gone from the calendar", not "cancelled". The import message explains it. By design.
- O-4 (info): importing a file replaces the picture of a feed. A one-event file made all other future bookings of that property and source "missing" (counted in the message). By design; remember it when testing with files.
- O-5 (info): the feed address check accepts `"`, `<` and `>` in the path of an otherwise valid Airbnb address. They are stored but never shown (only the host name is shown), and no page shows them raw. No action needed.
- O-6 (low, accessibility): at 375 px, the Messages list has 39 links shorter than 24 px (inline text links). Layout itself is fine.

## Not tested, and why

- Booking, Airbnb, easyPos, WhatsApp and the Claude API: not contacted, no credentials. A feed address was only saved and refused, never fetched ("Sync now" was not pressed). The easyPos test address, a real "refused" or "unclear" provider answer, a Claude reply, and WhatsApp sending are **not tested**. The fake provider only succeeds, so the `failed` and `unknown` screens (record reference, mark as not sent, send again under the same document ID) were not exercised end to end; only their refusal on a draft (A7, A8) was.
- Private details in a real Claude reply: only the prompt and context were checked (white box); the offline responder never gives the code by design.
- Code review items (SEC-7 "no feed address, token or guest text in logs") were not audited; the server runs without an access log and the server logs of this run held only start-up lines.
- Browser: no Firefox or Safari; one engine only. Screen reader and keyboard walkthrough not done. Only 1024 px and 375 px widths.
- Very large databases, concurrent users, DST and time zones other than Europe/Tirane (the date comes from `HOSTPILOT_TODAY` here).
- The project's own pytest suite was not rerun (as asked).

## Files saved (all under `.claude/qa/`)

- `plans/first-version.md`
- `scripts/qa_lib.py`, `scripts/host_path.py`, `scripts/bot_probe.py`, `scripts/security_probe.py`, `scripts/private_window.py`
- `fixtures/airbnb-v1.ics`, `airbnb-v2.ics`, `airbnb-v3-shifted.ics`, `booking-v1.ics`, `not-a-calendar.ics`, `empty-calendar.ics`
- `INDEX.md` (updated)
- `runs/2026-12-26-first-version/report.md` (this file), `host_path.log`, `bot.log`, `security.log`, `private_window.log` and the matching `*_results.json`

Nothing under `src/`, `tests/` or `docs/` was changed. Nothing was committed or pushed. The servers I started (ports 8031 to 8034) were stopped by process id.

## Process notes (friction)

- The brief said to work in the main checkout; I was given a worktree already at the named commit, and I worked there (the `git rev-parse HEAD` matched 3ad1877).
- Windows: `Start-Process` of the venv Python returns a launcher id; `taskkill /T` is needed to stop the child.
- The Browser pane's page functions are lost on every navigation, so each check must be sent in full; `browser_batch` keeps that cheap.
