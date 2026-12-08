# Internal procedure: attach-stack

Attach an extension or another library. Commands are `release-ops --root <workspace> stack ...`. Never edit the library or `ops.json` yourself.

1. `stack inspect <folder>` (read-only). Summarize for the user: source, whether it is outside the workspace, skills, knowledge, policy files, number of code files, and `plan_source` against `current_plan`.
2. Ask for approval, separately for each of these that applies:
   - running the stack's code (the user approves the shown `code_sha256`);
   - handing the plan file to the stack (`plan_source`, relative to the workspace root).
3. `stack attach <folder>`, adding `--approve-code <code_sha256>` and `--approve-plan` only for what the user approved.
4. Verify with `stack list`, `skill list` and `doctor`, and report anything pending or any warning.

Later: `stack sync` after the library changed (changed code stays off until `stack approve <name> --sha <new digest>` is approved), `stack detach <name>` to remove it (restores the previous plan entry). If a command reports a conflict, put the choice to the user.

Keep every attached skill internal; the only tool-facing Ops pointer remains `supervise`.
