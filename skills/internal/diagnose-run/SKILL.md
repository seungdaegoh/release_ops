# Internal procedure: diagnose-run

Explain why a work ended as it did, from records, and say what would change the result. A judgment procedure: see the two-view review in the entry skill.

## Input
A work_id or plan item the user asks about, or a failed or stopped work found by `status`.

## Records to read
`work status <work_id>` (events, checkpoints); the plan item and its revisions; gate decisions in `ledger gate` output and the budget ledger; time messages; attached extensions' evidence.

## Records to write
A diagnosis attached to the item: `plan upsert` with a short note in `open_questions` or the item text, and a `plan view add` entry when the extension view differs from Core's. History is never rewritten.

## Commands
`work status`, `plan show`, `ledger show`, `ledger time`, `skill list`. Then: (1) Core's quiet check of the records, (2) the extension's review if one is attached, (3) merge, keeping both views, (4) save with `plan view add` (see `plan`).

## Ask the user when
The evidence supports two causes that need different actions, or a fix would change scope or limits.

## Extension rules first
An attached stack may define this procedure for its own stage. Run `release-ops --root <workspace> skill list`; if an attached skill covers it, read that `SKILL.md` completely first and follow it. The text below is Core's general fallback. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval. Separate observed facts from likely causes in everything you write.
