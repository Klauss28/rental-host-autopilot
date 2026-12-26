---
name: verify
description: Tests the rental host autopilot end to end in the running app - calendar import, invoices to the cent, income sheet, reply bot, webhook and security. Use after any change to this project, before a commit or pull request, and when asked to verify, test, or check that it works.
---

# Verify the rental host autopilot

Working means: the tax lines are right to the cent, and nothing is sent without the host's approval. Passing unit tests alone don't show that, so run the app.

## 1. Run everything (about a minute)

From the project folder:

```sh
.venv/Scripts/python .claude/qa/scripts/run_all.py
```

On Linux or macOS it is `.venv/bin/python`. If there is no `.venv`:

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
```

The script runs the unit tests and lint, starts two servers on free ports with throwaway databases, and drives them the way a host and a guest would:

| Line | What it proves |
|---|---|
| `host_path` | hosts, properties, calendar import and re-import, prices, extras, invoices, locked invoices, income, Excel. The amounts are compared with an independent calculation. |
| `bot_probe` | the reply bot: drafts wait for the host; price, refund and date questions are never answered automatically |
| `security_probe` | the WhatsApp webhook, foreign Host and Origin, refused calendar addresses, escaping, form errors |
| `private_window` | the door code and wifi reach the bot only around the guest's own stay |
| `pytest`, `ruff` | unit tests, lint, format |

It passes only when the last line is `ALL PASSED`. On a failure it prints each failed check and the folder with the logs. `--skip-unit` runs only the app checks; `--keep` keeps the databases and logs.

Allow two minutes for the command, or run it in the background.

## 2. Check what you changed

The script covers what existed before your change. So also:

- **New behavior:** do it once in the running app, then add a check for it to the matching script in `.claude/qa/scripts/` and a scenario to `.claude/qa/plans/`.
- **A tax rule or an amount:** work out one stay by hand that crosses 31 December 2026 to 1 January 2027, and compare. Don't change `qa_lib.py`'s expected figures to match the app unless the rule itself changed.
- **A page, template or style:** look at it in a browser (next section).

## 3. Look at the pages (only when a page changed)

Use a throwaway database and a port of your own:

```sh
export PYTHONPATH=src HOSTPILOT_DB="$(mktemp -d)/look.db" HOSTPILOT_BOT=offline HOSTPILOT_PROVIDER=fake HOSTPILOT_TODAY=2026-12-26
.venv/Scripts/python -m hostpilot demo
.venv/Scripts/python -m hostpilot serve --port 8033   # in the background; stop it when done
```

Open `/`, `/bookings`, `/properties`, `/invoices`, `/income` and `/messages`, plus one booking, invoice and conversation. Check at 1024 px and at 375 px wide:

- nothing sticks out sideways: `document.documentElement.scrollWidth <= innerWidth`
- no errors in the browser console
- after a save, the green message appears

## Rules

- Never test on `data/hostpilot.db` or on a server that is already running on port 8020: that is the host's own data.
- Made-up data only. No real guest, address, key or phone number, because this repository is public.
- No real Claude, easyPos, WhatsApp, Booking or Airbnb calls. They are not covered here, so say so in the report.
- A failed check is a finding. Don't loosen a check to make it pass.

## Report

Say which commit you tested, the result of each line, what you checked by hand, and what you did not check.
