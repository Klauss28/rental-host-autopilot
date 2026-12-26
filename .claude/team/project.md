---
stream: rental-host-autopilot
project_type: web
ticket_system: mkos
github_issues: off
merge_policy: on-request
trunk_branch: main
default_mode: full
qa_dir: .claude/qa
generated: 2026-12-26
---

# Project profile for the engineering team

## What this software is

A dashboard that runs on the host's own computer, for people in Albania who let 1 to 10 holiday units. It imports bookings from iCal, drafts fiscal invoices for a certified provider, totals income for the tax return, and drafts guest replies with Claude. "Working" means the tax lines are right to the cent and nothing is sent without the host's approval. The rules are in `docs/design/first-version/README.md`.

## Ticket system

- **Tracker:** mkos (through the `shtabi` MCP server; project slug `rental-host-autopilot`)
- **Workflow states:** in progress = `claim_task`, in review = `submit_for_review`, QA = stay in review, done = `complete_task` after the merge, dropped = `cancel_task`, give back = `release_task`; `blocked` is set by mkos, use `block_task`
- **Acceptance criteria live in:** the task details and the design document

## Branch and PR conventions

- **Trunk:** main
- **Before any work:** pull first (`git fetch --all --prune`, `git pull --ff-only`), then look at the newest remote branches and open pull requests: changes may have been made elsewhere, for example in a cloud session. An agent with a `Base commit:` in its brief stays on that commit.
- **Branch pattern:** `feature/<short-description>`
- **Pull requests:** one for the whole project for the first version; later one per task
- **PR tool:** gh. The repository may be public, so no real data, secrets or private notes go in it.
- **Commits:** plain short sentences, in the owner's name, no co-author or "Generated with" line
- **Writing style:** plain short sentences

## External PR review

No automated PR reviewers.

## Models

No overrides.

## Human approval and notification

- **Merge policy:** on-request. The team merges only when the owner says so.
- **Notify via:** report in session only

## Build and run

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
.venv/Scripts/python -m hostpilot demo      # fills an empty database with made-up data
.venv/Scripts/python -m hostpilot serve     # http://127.0.0.1:8020
```

- **In a worktree** there is no `.venv`. Use the main one by its full path, `<main checkout>/.venv/Scripts/python.exe`, from the worktree's root; pytest finds `src` of the worktree by itself. To run the app from a worktree, set `PYTHONPATH=src`, your own `HOSTPILOT_DB` and your own `--port`.
- **Prerequisites:** none. The bot answers offline and the invoice provider is a fake unless environment variables say otherwise (`.env.example`).

## Verification commands

The whole thing end to end: `shtabi:verify`, with this project's details in `.claude/skills/verify/SKILL.md`, which runs `.claude/qa/scripts/run_all.py`.

```sh
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m pytest -q tests/test_shell.py
.venv/Scripts/python -m ruff check .
.venv/Scripts/python -m ruff format --check .
```

Keep them quick: run tests and lint at the same time, and split the suite by file if it ever takes more than a few seconds. No test may use the network or sleep.

## Environments

| Environment | How to reach it | How to create / reset |
| ----------- | --------------- | --------------------- |
| local | http://127.0.0.1:8020 | delete your own test database, then `demo` |
| preview | none | n/a |
| staging | none | n/a |

## How QA exercises this project

Browser on the running dashboard with demo data, HTTP probes for the webhook and the security rules, and invoice sums worked out by hand and compared with the app. Use a database and a port of your own.

## Conventions and gotchas worth knowing

- Synthetic data only. Demo names start with "Demo", phone numbers have zeros, addresses use `example.test`.
- Money is an integer number of cents. A float in a sum is a bug.
- "Today" comes from `config.today()`; tests fix it with `HOSTPILOT_TODAY`.
- VAT rates change on 2027-01-01, so tests need nights on both sides.
- The provider address is limited to the development host on purpose. Don't open it up.
- The Albanian wording must be natural, not translated word by word.
