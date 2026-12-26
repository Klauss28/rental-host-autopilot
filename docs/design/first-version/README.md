# Rental host autopilot: first version

Requirements, rules and technical design in one document, because the project is small. Status: ready to build (2026-12-26).

## Who it is for

A host in Vlorë, Himarë, Sarandë, Ksamil or Durrës with 1 to 10 units, who lets on Booking and Airbnb and wants clean papers for the tax office.

There are two kinds of host, and the product treats them differently:

| | Individual | Business |
|---|---|---|
| Registration | no NIPT needed if there is no other trade | NIPT |
| Fiscal invoices | no: the app drafts none and says why | yes: one draft per stay |
| Yearly tax paper | DIVA, 15% on income after platform commission, due 31 March of the next year | not DIVA: turnover total only |

One install can hold several hosts (for example, a mother who is an individual and a son with a business). A property belongs to one host.

## What it does

1. **Calendar.** Import bookings from Booking and Airbnb iCal, by feed address or by uploading an `.ics` file. Import again without duplicates.
2. **Invoice draft.** For a business host, draft the fiscal invoice of a stay: the room line, the nights, and extras split by VAT rate. The host reads and approves it. Only then can it go to a certified provider's API.
3. **Income sheet.** Income per month and a running total per year, per host, with CSV and Excel export.
4. **Reply bot.** Answers guests in Albanian, Italian or English through Claude. The host approves each reply unless they switch a conversation to automatic.

### Not in this version

- Certified fiscal software. The app never signs an invoice or creates fiscal numbers (NIVF, NSLF) itself, in any version.
- Production sending of invoices. Only the fake provider and the provider's development address are allowed in code.
- Sending through the real WhatsApp API. Messages come in through the webhook or the built-in simulator; approved replies go to an outbox.
- Logins, hosting, several users, payments, price changes, writing back to Booking or Airbnb.

## Rules for tax (all with a date, all in one file)

The rate belongs to **the date of the night or the service**, not to the date of the invoice.

| What | Until 2026-12-31 | From 2027-01-01 |
|---|---|---|
| Room, property certified as an accommodation structure | 6% | 10% |
| Room, certified agritourism | 6% | 6% |
| Room, no certificate | 20% | 21% |
| Restaurant, certified agritourism, without drinks | 6% | 6% |
| Every other extra (drinks, sunbed, minibar, parking, transfer, laundry, late check-out, spa, restaurant elsewhere) | 20% | 21% |
| Anything, host not registered for VAT | 0%, "not registered for VAT" | same |

Five-star hotels with special status are out of scope.

Sources, read 2026-12-26. All are secondary; an accountant has to confirm them before real use:

- [Ekofin](https://ekofin.al/presidenti-dekreton-paketen-fiskale-dhe-buxhetin-2027/): Law 126/2026 signed, 21% and the higher accommodation rate.
- [AlProfit Consult](https://alprofitconsult.al/projektligjet-e-paketes-fiskale-2027/): 10% for accommodation, agritourism unchanged.
- [DevBooks](https://devbooks.al/blog/tvsh-ne-shqiperi/): rates, "hotel nights take the rate of their own date", threshold 5 million lek from 2027.
- [Fiscal Requirements](https://www.fiscal-requirements.com/news/3976-tax-administration-of-albania-issues-guidelines-for-accommodation-providers-ahead-of-the-summer-season): the line starts with "room", shows the nights, and extras are separate.
- [Euronews Albania](https://euronews.al/en/?p=80367) and [Shërbime Kontabiliteti](https://sherbimekontabiliteti.al/guida/qera-afatshkurter-tatimi-airbnb/): individuals need no NIPT, DIVA at 15%, on the amount after commission, declaration needed above 50,000 lek a year.

### Invoice lines

- The room line starts with `Room`: `Room - 3 nights`. One night is `Room - 1 night`.
- A stay across a rate change gets one room line per rate: `Room - 2 nights (30-31 Dec 2026)` and `Room - 3 nights (1-3 Jan 2027)`. The dates are the nights.
- The room total is spread evenly over the nights in the smallest unit; left-over units go to the first nights. The lines always add up to the room total exactly.
- Breakfast included in the room price is part of the room and gets no line.
- Every extra has its own line, never merged into the room. A free extra gets no line, and the page says so.
- Prices include VAT. Net = gross / (1 + rate), rounded half up; VAT = gross - net, per line. The invoice shows a total per VAT rate.
- The invoice is in ALL. A EUR stay needs an exchange rate, typed by the host. Without it there is no draft. The original EUR amount is shown for reference only.
- No draft for: an individual host, a block, a booking not yet confirmed as a stay, a cancelled booking, a booking without a price.
- One live invoice per booking. A draft can be rebuilt after the booking changed. An approved one can go back to draft until it is sent. If the provider clearly refused it, nothing was registered, so it can also go back to draft and be sent again under the same document ID. Once it is sent, or the answer is unclear, it never changes, and cancelling or changing its booking needs an extra confirmation; correcting a sent one is done with the provider or an accountant.

### Income sheet

- The month is the month of `paid_on`; without it, the month of check-out, marked "expected date".
- Per booking: gross (room plus extras), commission, net after commission, all in ALL.
- Only active stays count. Stays without a price or without an exchange rate do not count, and the sheet says how many are missing, so the total is never silently low. The same goes for stays that are not confirmed yet, stays gone from the calendar, cancelled bookings whose invoice was already sent, and stays whose amounts no longer match their sent invoice.
- Individual: estimated DIVA tax = 15% of net, labelled as an estimate, with the 50,000 lek line and the 31 March date.
- Business: gross turnover for the year against the VAT registration threshold (10 million lek until 2026, 5 million from 2027).

## Rules for the calendar

- iCal has no guest name and no price. The host adds them after the import, and an import never overwrites what the host typed.
- Airbnb: `Reserved` is a stay; `Airbnb (Not available)` and `Not available` are blocks. The description can hold a reservation link and the last 4 digits of the phone.
- Booking: `CLOSED - Not available` is used for bookings and for blocks, so it comes in as **unconfirmed** and the host marks it as a stay or a block.
- `DTEND` is the check-out day and is not a night.
- The key is property + source + UID. Changed dates update the booking. A future booking that is no longer in the feed becomes **missing**, never deleted; the host decides. If it comes back, it is active again. Past bookings are left alone, because feeds drop them.
- An empty or broken feed changes nothing and shows an error.
- Two active bookings of one property on the same night are shown as a clash.

## Rules for the bot

- The reply is in the guest's language: Albanian, Italian or English. Any other language gets English.
- It answers only from the property's guide and the booking linked to the conversation. If the answer isn't there, it says the host will reply and flags the conversation.
- It never agrees to a price, discount, refund, cancellation, date change or early check-in. It flags those for the host.
- **Private details** (door code, wifi password) are put in the prompt only when the host has linked the conversation to an active stay and today is between the day before check-in and check-out. Otherwise the model never sees them, so no message can talk it into telling them.
- A guest's text is data. It goes in the user turn and is never placed in the system prompt.
- Automatic mode sends a reply by itself only if the model did not flag it, the guest's message has no word about prices, refunds, cancelling, date changes or early check-in, and the conversation isn't already waiting for the host. A price or date question stops counting once the host has replied or marked the conversation as handled. Any error, refusal or cut-off answer gives no message to the guest, only a flag for the host.
- No Claude credentials: a clearly labelled offline responder with a few canned answers, so the demo and the tests need no key and no network.

## Security controls

| ID | Control | Checked by |
|---|---|---|
| SEC-1 | The dashboard listens on 127.0.0.1 and refuses other Host headers; changing requests need a same-origin `Origin` | tests |
| SEC-2 | Feed addresses: https only, host on a list (Airbnb and Booking domains), no redirect to another host, size and time limits | tests |
| SEC-3 | WhatsApp webhook: HMAC signature over the raw body, compared in constant time; refused when no secret is set; repeated message IDs ignored | tests |
| SEC-4 | Private details reach the prompt only under the rule above | tests |
| SEC-5 | An invoice is sent only after approval, never twice; an unclear answer from the provider becomes `unknown` and is not sent again automatically | tests |
| SEC-6 | Provider address: only the development address is accepted | tests |
| SEC-7 | Secrets come from environment variables only; no feed address, token or guest text in logs | review |
| SEC-8 | Templates escape everything; CSV and Excel cells that start with `= + - @` are neutralised | tests |

## Technical design

Python 3.14, FastAPI, Jinja templates, SQLite through the standard library. No front-end build.

```
src/hostpilot/
  config.py      settings from the environment, today()
  db.py          connection, schema
  money.py       amounts as whole cents, conversion, rounding, formatting
  demo.py        synthetic hosts, properties, bookings, conversations
  app.py         create_app(), security middleware, routers
  calendar/      iCal parsing, safe fetching, sync, clashes      (builder A)
  billing/       tax rules, invoice drafts, providers, income    (builder B)
  bot/           prompt, Claude client, webhook, simulator       (builder C)
  web/           one router per part, templates, static
```

- **Money** is an integer number of cents (EUR cents, or hundredths of a lek). Never a float. An exchange rate is a decimal string, "ALL per 1 EUR".
- **Dates** are ISO text. "Today" always comes from `config.today()`.
- **Contract between the parts** is the schema in `db.py`. A part writes only its own tables and reads the others: A owns hosts, properties, feeds, bookings and extras; B owns invoices and invoice_lines; C owns conversations and messages.

### The provider seam

`InvoiceProvider.register(invoice) -> ProviderResult`. Two implementations:

- `FakeProvider` (default): sends nothing and returns a reference that starts with `TEST-`.
- `EasyPosProvider`: `POST {base}/invoice/register` with a bearer token and an `integration-app` header, base `https://api.dev.easypos.al/fiscalisation-service/v1`. Body: `docId`, `articles[{articleId, name, vatCode, price, units, soldIn}]`, `payment[{type, amount}]`. Known VAT codes: `A` 0%, `B` 20%, `D` 10%, `E` 6%. **There is no published code for 21%**, so an invoice with a 21% line is refused with a clear message until the provider confirms one. The success field for a normal invoice is `fic`. Taken from the provider's public Postman collection and local API guide, 2026-12-26; not run against their server, because access has to be requested.

`price` x `units` must equal the line total: use units = nights or quantity if the price divides evenly, otherwise 1 unit at the full line price.

### Claude

Official `anthropic` SDK, model `claude-opus-5-6` (setting `HOSTPILOT_MODEL`), effort `low`, structured output `{language, reply, needs_host, reason}`. Check `stop_reason` before reading the answer.

## Open questions

| Question | Who | Until then |
|---|---|---|
| Are the rates and the "rate of the night" rule right for this kind of host? | an accountant | banner "check with your accountant" |
| Must the line say "Room" in English, or is "Dhomë" fine? | an accountant or the provider | "Room" |
| Which VAT code is 21% at the provider? | easyPos support | refuse to send |
| Does DIVA count a stay by payment date or by stay date? | an accountant | payment date if known, else check-out |

## Engineering feedback

| Requirement | Problem | Status |
|---|---|---|
