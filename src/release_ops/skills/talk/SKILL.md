---
name: talk
description: Talk through ideas with the user and carry the work forward: gather goals, completion criteria and constraints into a plan, run it, show status, and recover, using the configured Ops Core and extensions.
---

# Talk

This is the only user-facing Ops Core skill. It is where ideas are gathered and where the work is carried through to the end; the name does not mean the skill only chats. The name `supervise` is reserved for a possible future skill and is not installed. Understand the user's request and current plan/work state, then apply the matching procedure from `skills/internal/`. Do not ask the user to invoke internal skills or accounting commands.

Commands below are `release-ops --root <workspace> ...` (`python3 -m release_ops.cli` is the same program).

## Handling a request

1. Find out what exists: `skill list` for skills of attached stacks, `cycle list` for declared stages, `plan show` for who owns the plan file.
2. If an attached skill fits the request, read its `SKILL.md` completely **before** starting time recording, budget checks, or work. If more than one fits and the difference matters, ask the user.
3. A stage the attached stack defines follows that stack's rules. Every other stage follows the Core procedure. An extension can deepen a stage; it cannot change limits, work records, or the need for user approval.
4. Inside an attached skill, tool paths such as `ops/<tool>.py` are relative to that skill's `library_root`, not to the workspace, and `python3 -m <module>` commands need `PYTHONPATH=<library_root>`. When the two folders differ, pass the workspace paths (`--todo`, `--workspace`, `--root`) explicitly. If a module belongs to a library that is not attached, say so instead of running it.

## Plan file

`plan show` names the owner. When Core owns it, change the plan with `plan upsert`; the file is a generated view. When a stack owns it, Core only reads it: change it only by that stack's rules.

## Records and limits

Never ask the user to choose or set limits, during setup or before work. Show the limits in force and continue; an unset limit does not apply.

Open one work record per unit of work (`work start`, then `work finish --outcome ...`) and keep plan, work, and attempt history linked by stable IDs. Core itself declares the cycle `core`: step `talk` (attended) and step `work` (autonomous), so time counts even when no extension is attached. One conversation is one `talk` session: start it when the conversation starts (`time start talk`), run `time check talk` before each question to the user, and stop it in the closing answer (`time stop talk`); a session left open is closed with 0 minutes at the next start, so it is counted too low. Autonomous work is `time call work`. For a stage an extension declares, use that stage's name the same way: `time start|stop <step>` (attended) or `time call|seal <step>` (autonomous). A stack's own records are separate from these; keep both.

Before an AI call, apply the configured budget gate through the Core integration (`ledger gate`). If it refuses, do not make the call. Let registered lifecycle hooks and UsageSource collectors capture usage automatically; never ask the user to type token totals during ordinary work.

## Finishing

For a completed run, update the extension's active work state, show the completed status first, then show the report. Report any `warning:` line the commands print. If the required cycle or collector is unavailable, report that limitation and continue only with the Core-only behavior the user requested.
