# Internal procedure: plan

Check the owner first with `release-ops --root <workspace> plan show`.

Core owns the plan file: create or revise structured plan items with a stable ID, title, acceptance criteria, dependencies, and linked work IDs, and save them with `plan upsert`. Prior revisions are preserved and the read-only `todo.md` view is regenerated from the plan store.

A stack owns the plan file: Core only reads it. Plan and change it by that stack's own planning skill; do not run `plan upsert`.

## Plan items

- Every item has `id`, `title`, `status`. `acceptance` (the completion criteria) is required when the status is `ready`, `in_progress` or `completed`. A `planned` or `blocked` item that is not yet clear may carry `open_questions` (a list of things still to ask) instead. Do not invent criteria to fill the gap; ask, then replace the questions with criteria.
- `plan show` also lists `edited_views` when someone changed the generated view by hand and Core kept that copy aside (`todo.edited*.md` in the state folder's `plan/`). Tell the user at once, ask what they changed, save it with `plan upsert`, and only then remove the kept copy.

## A `todo.md` that already exists

- Never overwrite or rewrite the user's own `todo.md`. While Core owns the plan, make the generated view in another file (`setup --view todo.core.md`) and leave `todo.md` as it is.
- If the user says that `todo.md` is the real source of the plan, hand it over as a stack-owned plan file: show the path and what will change, get approval, and only then use `--approve-plan` (or `stack approve --plan`). Never pass those flags without that approval.

Ask the user only for decisions that cannot be inferred from the request or attached stack policy.
