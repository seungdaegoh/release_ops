# Internal procedure: solve-problem

Work an unresolved problem with a bounded attempt, and keep every earlier attempt. A judgment procedure.

## Input
A problem statement and its evidence: a failed work, a blocked item, a user's report.

## Records to read
Earlier attempts (plan item revisions, checkpoints, reports); new evidence since the last attempt; `ledger gate` evidence for budget.

## Records to write
The new attempt linked to the problem: a plan item (or a new revision) with `acceptance` for this attempt, then the work record of the attempt (`step begin … --task`). The earlier attempts stay.

## Commands
1. Define the failure or question in one sentence; list plausible causes; pick one bounded attempt.
2. Core's quiet check and the extension's review (see the entry skill); merge; `plan upsert` the attempt, `plan view add` the views.
3. Run it through `run`; wrap up with `wrap-up-run`.

## Ask the user when
The attempt costs more than the remaining budget allows, changes a constraint, or two attempts are equally plausible and differ in effect.

## Extension rules first
An attached stack may define this procedure for its own stage. Run `release-ops --root <workspace> skill list`; if an attached skill covers it, read that `SKILL.md` completely first and follow it. The text below is Core's general fallback. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval. Apply the extension's retry limits; never repeat an attempt that failed in the same way without new evidence.
