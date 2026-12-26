# QA Library Index

Catalog of persisted test plans and automation. `qa-specialist` reads this first on
every dispatch and updates it at the end of every run.

## Test plans

| Plan | Feature area | Scenarios | Last exercised |
| ---- | ------------ | --------- | -------------- |
| [plans/first-version.md](plans/first-version.md) | whole first version: host path, invoice money, locked invoices, income and Excel, reply bot, private details, webhook and security, layout | 10 (313 automated checks) | 2026-12-26, rechecked after the fix for D-1 |

## Automation scripts

| Script | Drives | Type | Last exercised |
| ------ | ------ | ---- | -------------- |
| scripts/run_all.py | starts two servers with throwaway databases and runs the four scripts below, the unit tests and lint; used by the `verify` skill | runner | 2026-12-26 |
| scripts/qa_lib.py | HTTP client, independent money oracle, result log used by all scripts | helper | 2026-12-26 |
| scripts/host_path.py | hosts, iCal import, prices, extras, invoices, locked rules, income, Excel, clashes (135 checks; needs an empty DB) | HTTP + SQLite | 2026-12-26 |
| scripts/bot_probe.py | simulator and offline responder, draft and automatic mode (54 checks) | HTTP + SQLite | 2026-12-26 |
| scripts/security_probe.py | webhook, Host/Origin, feed addresses, escaping, CSV/Excel injection, form errors (111 checks) | HTTP + raw sockets | 2026-12-26 |
| scripts/private_window.py | private-details window and prompt (13 checks; white-box, run on a copy of the DB) | Python import | 2026-12-26 |

## Fixtures

| Fixture | Contents | Notes |
| ------- | -------- | ----- |
| fixtures/airbnb-v1.ics | 7 usable Airbnb entries (New Year stay, blocks), one repeating and one unusable entry | made-up UIDs at example.test |
| fixtures/airbnb-v2.ics | v1 with one cancelled, one moved, one missing, one new entry | second import |
| fixtures/airbnb-v3-shifted.ics | v1 with one stay moved by a day | dates change on an invoiced stay |
| fixtures/booking-v1.ics | two Booking "CLOSED - Not available" entries | ambiguous kind |
| fixtures/not-a-calendar.ics, fixtures/empty-calendar.ics | broken and empty files | refusal paths |

## Known-flaky scenarios

Scenarios that fail intermittently for environmental reasons. Do not re-derive these.

| Plan / scenario | Symptom | Cause / workaround |
| --------------- | ------- | ------------------ |
| _none yet_ | | |

## Known failing (product defect, not flaky)

| Check | Symptom | Where reported |
| ----- | ------- | -------------- |
| _none_ | | |
