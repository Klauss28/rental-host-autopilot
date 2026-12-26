# Recheck after the fix for D-1

Run by the tech lead on 2026-12-26, on the commit "Let a handled conversation go back to automatic replies, add the QA plan, scripts and report", with the same four scripts, a fresh database and own ports.

Result: 313 checks passed, 0 failed (host path 135, bot 54, security 111, private details 13).

- D-1 is fixed: once the host marks a conversation as handled, an older price or date question no longer holds back the next harmless answer (B6.handled).
- The check B6.taint expected the old behaviour, so it became B6.old and expects the new one. The scripts now post the last message the host saw (`seen`) with "Mark as handled".
- If the guest wrote again after the page was opened, marking it as handled is refused. That is covered by the project's own tests.
- The browser checks were not repeated: only a hidden form field changed on a page.
- O-1 to O-6 are open, all small.

The commit ID 3ad1877 in the report is from before the history was tidied for publishing. It is the commit "Hold more price and date questions for the host".
