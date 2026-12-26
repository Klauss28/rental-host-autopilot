---
name: verify
description: How to run and check the rental host autopilot end to end - the one command that tests calendars, invoices, income, the reply bot, the webhook and security, plus demo data, expected amounts and limits. Use after any change to this project, before a commit or pull request, and when asked to verify, test, or check that it works. The general method is the shtabi:verify skill.
---

# Verify the rental host autopilot: the project's details

If the `shtabi:verify` skill is available, follow it and take the details from here. If it isn't, do the sections below in order, try new input for your change including cases that must fail, and report what ran and what was skipped.

**Working means:** the tax lines are right to the cent, and nothing is sent without the host's approval.

## The right copy

`run_all.py` starts the app from the `src` folder next to it, so run the script of the copy you changed. If there is no `.venv` in that copy, call the main checkout's Python by its full path, or install:

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
```

On Linux or macOS the interpreter is `.venv/bin/python`.

## Tests and samples (about a minute)

```sh
.venv/Scripts/python .claude/qa/scripts/run_all.py
```

It runs the unit tests and lint, starts two servers on free ports with throwaway databases, and drives them the way a host and a guest would. It passes only when the last line is `ALL PASSED`. On a failure it prints each failed check and the folder with the logs. `--skip-unit` runs only the app checks; `--keep` keeps the databases and logs. Allow two minutes, or run it in the background.

| Check | What it proves |
|---|---|
| `host_path` | hosts, properties, calendar import and re-import, prices, extras, invoices, locked invoices, income, Excel |
| `bot_probe` | the reply bot: drafts wait for the host; price, refund and date questions are never answered automatically |
| `security_probe` | the WhatsApp webhook, foreign Host and Origin, refused calendar addresses, escaping, form errors |
| `private_window` | the door code and wifi reach the bot only around the guest's own stay |
| `pytest`, `ruff` | unit tests, lint, format |

**Expected results:** the amounts come from the independent calculation in `.claude/qa/scripts/qa_lib.py`. Change its figures only when the tax rule itself changed.

## New input worth trying

- **A tax rule or an amount:** work out one stay by hand that crosses 31 December 2026 to 1 January 2027, and compare.
- **The reply bot:** a question about price, refund or dates hidden in a friendly message, in Albanian and English. It must wait for the host.
- **Calendars:** the same feed twice, a booking that disappeared, dates that overlap. Nothing may be doubled or lost.

A new check goes into the matching script in `.claude/qa/scripts/`, and a scenario into `.claude/qa/plans/`.

## In the browser

Needed when a page, template or style changed. Use a throwaway database and a port of your own:

```sh
export PYTHONPATH=src HOSTPILOT_DB="$(mktemp -d)/look.db" HOSTPILOT_BOT=offline HOSTPILOT_PROVIDER=fake HOSTPILOT_TODAY=2026-12-26
.venv/Scripts/python -m hostpilot demo
.venv/Scripts/python -m hostpilot serve --port 8033   # in the background; stop it when done
```

Open `/`, `/bookings`, `/properties`, `/invoices`, `/income` and `/messages`, plus one booking, invoice and conversation, at 1024 px and at 375 px wide. Nothing sticks out sideways (`document.documentElement.scrollWidth <= innerWidth`), the console has no errors, and after a save the green message appears.

## Limits

- Never test on `data/hostpilot.db` or on a server that is already running on port 8020: that is the host's own data.
- Made-up data only. No real guest, address, key or phone number, because this repository is public.
- Real Claude, easyPos, WhatsApp, Booking and Airbnb are never called, so they are not covered. Say so in the report.
