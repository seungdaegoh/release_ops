# Internal procedure: plan

Create or revise plan items. Check the owner first with `release-ops --root <workspace> plan show`.

## Input
Proposed items from `request-intake` or an edit the user asks for; for a review, the changes from `review-plan`.

## Records to read
`plan show` (owner, items, `edited_views`); `cycle list`; for a stack-owned plan, the plan file as a document.

## Records to write
Core owns the plan: structured items through `plan upsert` (prior revisions are kept; the read-only view is regenerated). A stack owns it: Core only reads; do not run `plan upsert`; change it by that stack's own rules. Views from a second reviewer: `plan view add` (stored separately, whoever owns the plan).

## Commands
- The first time a plan is made from an existing todo or task list, save every item it holds: finished ones as `completed` (their summary or title as `acceptance`), waiting ones as `blocked`, open ones as `ready` or `planned`. Keep their ids.
- A title is not a completion criterion. When an item is to run and neither the source nor the user gives one, ask; save the answer as an `acceptance` line in the user's own words, without rewording or adding lines they did not say.
- Every item has `id`, `title`, `status`. `acceptance` (the completion criteria) is required when the status is `ready`, `in_progress` or `completed`. A `planned` or `blocked` item that is not yet clear may carry `open_questions` (things still to ask) instead. Do not invent criteria to fill the gap; ask, then replace the questions with criteria.
- `plan show` also lists `edited_views` when someone changed the generated view by hand and Core kept that copy aside (`todo.edited*.md` in the state folder's `plan/`). Tell the user at once, ask what they changed, save it with `plan upsert`, and only then remove the kept copy.
- An existing `todo.md` is never overwritten. While Core owns the plan, make the generated view in another file (`setup --view todo.core.md`) and leave `todo.md` as it is. If the user says that `todo.md` is the real source of the plan, hand it over as a stack-owned plan file: show the path and what will change, get approval, and only then use `--approve-plan` (or `stack approve --plan`).
- Planning is a judgment step: Core's quiet check of the records, the extension's review if one is attached, merge, then save items and views.

## Ask the user when
A decision cannot be inferred from the request or from attached stack policy; the existing `todo.md` question above; two reviewers' views differ in scope, order or cost.

## Extension rules first
An attached stack may define this procedure for its own stage. Run `release-ops --root <workspace> skill list`; if an attached skill covers it, read that `SKILL.md` completely first and follow it. The text below is Core's general fallback. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval.
