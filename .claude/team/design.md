---
stream: rental-host-autopilot
packages_dir: docs/design
publish_to: none
ux_prototypes: html
review_pages: none
product_name: Host autopilot
review_hub: none
generated: 2026-12-26
---

# Design profile

## Where design packages live

- **Package directory:** `docs/design/<slug>/`. A small package may be one README with requirements, rules, controls and technical design together, like `first-version`.
- **Reviewed:** in the project's pull request
- **Signs off:** the owner

## Publishing and review pages

None. Nothing is published outside the repository.

## Where to ground

- **Tracker:** mkos project `rental-host-autopilot`, through the `shtabi` MCP server
- **Rules:** see `.claude/team/knowledge.md`

## Security and compliance context

- **Obligations:** Albanian VAT law 92/2014 as changed by 126/2026, invoice law 87/2019, personal data of guests
- **Data classes:** public (guide), confidential (guest names, phones, messages, income), secret (door codes, wifi, feed addresses, tokens)
- **To consult before real use:** an accountant for every tax rule

## UX and design system

- **Surfaces:** one web dashboard, also used on a phone; WhatsApp messages
- **Design system:** the project's own `src/hostpilot/web/static/style.css`. Reuse its classes.
- **Interface language:** English in the first version
