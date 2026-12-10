# Internal procedure: request-intake

Turn what the user said into a goal, an expected result, completion criteria, constraints and open decisions. The first half of a `plan` intent.

## Input
The user's words, in the order they gave them; the current plan if any.

## Records to read
`plan show` (is the item new or a revision?); `skill list` and `cycle list` for what is attached.

## Records to write
None yet. The result goes to `plan` as proposed items; keep the user's own words where they define scope.

## Commands
Ask short, specific questions only where the answer cannot be inferred. Write the goal, result, `acceptance` lines (each checkable), constraints and unresolved decisions. If the criteria are not yet known, hand over `open_questions` instead of inventing criteria. A title is not a completion criterion: for an item that is to run, ask, and keep the answer in the user's own words.

## Ask the user when
The goal, the completion criteria or a constraint is unclear; the request spans more than one item and the order matters.

## Extension rules first
An attached stack may define this procedure for its own stage. Run `release-ops --root <workspace> skill list`; if an attached skill covers it, read that `SKILL.md` completely first and follow it. The text below is Core's general fallback. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval. Domain-specific intake fields belong to the attached extension.
