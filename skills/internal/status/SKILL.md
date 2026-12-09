# Internal procedure: status

Show where things stand, read-only: the plan, open work, time, budget and what could not be collected.

## Input
The user's question ("where are we?", "how much budget is left?"), or a finished run whose completed state must be shown before its report.

## Records to read
`plan show`; `work status` and `work list --all`; `time status`; `ledger show` and `ledger time`; `stack list`; attached extensions' status sections; `step check` for anything left open.

## Records to write
None. A status request changes no state.

## Commands
Run the read commands above and combine them; do not write to any record. If a collection gap exists (a usage source failed), show it as a gap, never as zero usage. A finished run shows its completed state first, then the report.

## Ask the user when
Never for a read. Offer a next step only if something is open (`step check` exit 1), a limit is near, or a retryable target exists (a `failed`, `blocked` or stopped work).

## Extension rules first
An attached stack may define this procedure for its own stage. Run `release-ops --root <workspace> skill list`; if an attached skill covers it, read that `SKILL.md` completely first and follow it. The text below is Core's general fallback. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval. Attached extensions' own status sections are shown as they are.
