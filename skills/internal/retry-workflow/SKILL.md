# Internal procedure: retry-workflow

Pick which earlier result to take up again, and hand it to the procedure that does the work. It is not a step and never replays a whole cycle.

## Input
A retry request from one of three paths: (1) the user asks to redo something; (2) after a `failed`, `blocked` or stopped result the entry skill offers targets and the user picks; (3) `status` showed a target with new evidence or a changed constraint and the user picks it. All three arrive as the intent `retry`.

## Records to read
`work list --all` and `work status` (outcome, newest checkpoint); `plan show` (revisions, `task_ids`); earlier attempts and their reports; the extension's retry policy.

## Records to write
Nothing itself. The target procedure writes its own records, linked to the earlier ones: earlier plans, work ids, checkpoints, reports and attempt history are never deleted.

## Commands
1. Decide the target from the request and the records: execution or interrupted work → `run` (continue from the newest valid checkpoint and the same `task_ids`); plan, criteria or order → `review-plan`; unresolved problem or new evidence → `solve-problem`.
2. Before repeating an action, check whether it can duplicate an outside effect. If safety cannot be judged, ask.
3. Hand over to the target; it applies the step's declared kind, the time rule, the gate and the hooks again. A retry is not a new step kind or cycle.
4. Never start a retry by yourself, and never loop on a failure: Core's autonomous steps must not burn the budget repeating one.

## Ask the user when
The target is not clear from the request and the records (never guess); safety of repeating is unknown; the extension's retry limit is reached.

## Extension rules first
An attached stack may define this procedure for its own stage. Run `release-ops --root <workspace> skill list`; if an attached skill covers it, read that `SKILL.md` completely first and follow it. The text below is Core's general fallback. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval. The extension's retry policy (count, interval, what is safe to repeat) wins over this text.
