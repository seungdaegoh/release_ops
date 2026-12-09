# Internal procedure: wrap-up-run

Close a run honestly: check the outcome against the criteria, make sure the records agree, and list what is left.

## Input
A work that has just finished (or stopped), with its work_id and its plan item.

## Records to read
`work status <work_id>`; the plan item's `acceptance`; report paths; `step check`; the usage collection state in `ledger sync` output.

## Records to write
The plan item's final status (`plan upsert`); the work outcome (`step end --outcome …`, if not yet done); a report if the owning extension requires one, in its own format.

## Commands
1. Compare every `acceptance` line with what exists. Mark the item `completed` only when all are met.
2. `step end <step> --outcome …` if the work is still open. Exit 1 means accounting is incomplete: repeat it.
3. `step check` must show nothing open for this work.
4. Show the completed status first, then the report. List unresolved follow-ups as plan items with `open_questions`.

## Ask the user when
An acceptance line cannot be judged from the records, or a follow-up needs a decision before it can be planned.

## Extension rules first
An attached stack may define this procedure for its own stage. Run `release-ops --root <workspace> skill list`; if an attached skill covers it, read that `SKILL.md` completely first and follow it. The text below is Core's general fallback. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval. Keep the owning extension's report format and closure rules.
