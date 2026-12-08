# Internal procedure: plan

Check the owner first with `release-ops --root <workspace> plan show`.

Core owns the plan file: create or revise structured plan items with a stable ID, title, acceptance criteria, dependencies, and linked work IDs, and save them with `plan upsert`. Prior revisions are preserved and the read-only `todo.md` view is regenerated from the plan store.

A stack owns the plan file: Core only reads it. Plan and change it by that stack's own planning skill; do not run `plan upsert`.

Ask the user only for decisions that cannot be inferred from the request or attached stack policy.
