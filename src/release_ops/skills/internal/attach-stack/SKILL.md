# Internal procedure: attach-stack

Attach an extension or another library. Commands are `release-ops --root <workspace> stack ...`. Never edit the library or `ops.json` yourself.

## Input
The user's request to attach, list, sync, turn off or on, or detach a stack, with the folder or the stack name.

## Records to read
`stack inspect <folder>` (read-only: source, whether it is outside the workspace, skills, knowledge, policy files, number of code files, `plan_source` against `current_plan`); `stack list`; `plan show`.

## Records to write
Only through the commands: `stack attach`, `stack sync`, `stack approve`, `stack disable`, `stack enable`, `stack detach` (they write the local stack list and, with approval, the `plan` entry of `ops.json`). For a folder without `stack.json`, `stack attach` also writes one in the state folder (`stack list` shows its path); edit it only when the user asks for a different selection, a module or a plan file, then run `stack sync`.

## Commands
1. `stack inspect <folder>`. Summarize it for the user.
2. Ask for approval, separately for each that applies: running the stack's code (the user approves the shown `code_sha256`); handing the plan file to the stack (`plan_source`, relative to the workspace root).
3. `stack attach <folder>`, adding `--approve-code <code_sha256>` and `--approve-plan` only for what the user approved.
4. Verify with `stack list`, `skill list` and `checkup`; report anything pending or any warning.
5. Later: `stack sync` after the library changed (changed code stays off until `stack approve <name> --sha <new digest>`), `stack disable <name>` to turn it off without removing it and `stack enable <name>` to turn it on again, `stack detach <name>` to remove it (restores the previous plan entry). A turned-off stack still owns a plan file it was given; only `detach` gives it back, so tell the user.

## Ask the user when
Always before running code or handing over the plan file, and whenever a command reports a conflict. Never pass `--approve-code` or `--approve-plan` without the user's approval of exactly what was shown.

## Extension rules first
An attached stack may define this procedure for its own stage. Run `release-ops --root <workspace> skill list`; if an attached skill covers it, read that `SKILL.md` completely first and follow it. The text below is Core's general fallback. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval.

Keep every attached skill internal; the only tool-facing Ops pointer remains `talk`.
