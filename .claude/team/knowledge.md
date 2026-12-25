---
generated: 2026-12-26
---

# Knowledge sources

| Source | How to reach it | Answers | Used by | Authority | Access |
| ------ | --------------- | ------- | ------- | --------- | ------ |
| Tax rules with links | `docs/design/first-version/README.md`, "Rules for tax" | rates, dates, who needs an invoice, DIVA | all | community: secondary sources, an accountant has to confirm | public |
| Tax office | https://www.tatime.gov.al | official guidance | product-lead | authoritative | public |
| easyPos API | https://easypos.al/api and its public Postman collection | fields and VAT codes of the invoice API | builders of `billing/` | authoritative for their API | public; an account has to be requested |
| Claude API docs | `mcp__plugin_claude-platform_docs__*`, the `claude-api` skill | SDK calls, models, errors | builders of `bot/` | authoritative | public |

## Codebases

**This repository** is the system being built. No other repository is involved.
