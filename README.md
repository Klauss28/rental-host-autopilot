# Rental host autopilot

A dashboard for people in Albania who let a few holiday units on Booking and Airbnb. It runs on the host's own computer.

- **Calendar:** imports bookings from the Booking and Airbnb iCal calendars, by address or by file.
- **Invoices:** drafts the fiscal invoice of each stay: the room, the nights, and extras split by VAT rate. The host approves it, and a certified provider's API registers it. This app is not fiscal software and never signs an invoice itself.
- **Income:** a sheet per month and year, with CSV and Excel export. A private person sees the total for the DIVA return; a business sees its turnover.
- **Messages:** a reply bot that answers guests in Albanian, Italian and English with Claude. The host approves replies unless a conversation is set to automatic.

**First version, for trying out.** All data in it is made up. The tax rules come from secondary sources, so an accountant has to confirm them before real use. Invoices can only go to a fake provider or to easyPos's test address, and approved replies stay in an outbox inside the app.

## Start

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m hostpilot demo
.venv\Scripts\python -m hostpilot serve
```

Open http://127.0.0.1:8020. It needs no key and no account: without Claude credentials the bot gives canned answers, marked as such.

## Settings

Set as environment variables; `.env.example` lists them all. The file is a list to copy from, the app doesn't read it.

| Setting | What it does |
|---|---|
| `ANTHROPIC_API_KEY`, or any other sign-in the Anthropic SDK finds | turns on Claude replies |
| `HOSTPILOT_BOT` | `auto`, `claude` or `offline` |
| `HOSTPILOT_PROVIDER` | `fake` (default) or `easypos` with `EASYPOS_TOKEN` and `EASYPOS_APP` |
| `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET` | let WhatsApp messages in at `/webhooks/whatsapp` |

## Tests

```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\python -m ruff check .
```

To test the whole app, with servers and databases of its own (about a minute):

```powershell
.venv\Scripts\python .claude\qa\scripts\run_all.py
```

The rules, their sources and the open questions are in [docs/design/first-version](docs/design/first-version/README.md).
