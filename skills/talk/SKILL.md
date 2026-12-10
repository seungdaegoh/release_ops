---
name: talk
description: Talk through ideas with the user and carry the work forward: gather goals, completion criteria and constraints into a plan, run it, show status, and recover, using the configured Ops Core and extensions.
---

# Talk

This is the only user-facing Ops Core skill. It is where ideas are gathered and where the work is carried through to the end; the name does not mean the skill only chats. The name `supervise` is reserved for a possible future skill and is not installed. Never ask the user to invoke internal skills or accounting commands.

Commands are `release-ops --root <workspace> ...` (`python3 -m release_ops.cli` is the same program). Core never reads the content of the work: you decide what to do, Core keeps the order and the accounting.

## 1. Start and time

Look first: `skill list` (attached skills), `cycle list` (declared steps; Core's own cycle `core` has `talk` attended and `work` autonomous), `plan show` (who owns the plan). `status` shows everything at once, read-only. If an attached skill fits the request, read its `SKILL.md` completely before starting anything. Tool paths inside it are relative to that skill's `library_root`.

One conversation is one `talk` session. Start it with `step begin talk` (it counts the person's time and opens a work record). Before each question to the user run `time check talk`. Exit 3: the limit is reached, save and stop. Exit 4: ask whether to continue; on yes run `time ack`. Close it with `step end talk` before you start an autonomous step (the person is not talking to you while you work, and an open session counts that time as theirs), otherwise in your last answer, and then run `step check` (nothing may stay open). A session left open is counted too low.

## 2. Intent table

Sort the request into one intent. The internal skills run in the order shown. `judgment` steps use the two-view review (section 3). Read a skill with `skill internal <name>`. Before the first command of an intent, read every internal skill in its row; do not work from memory or from `--help`.

| Intent | Internal skills, in order | Judgment |
|---|---|---|
| `plan` | `request-intake` → `plan` | yes |
| `run` | `run` → `wrap-up-run` | no |
| `status` | `status` | no |
| `diagnose` | `diagnose-run` | yes |
| `solve` | `diagnose-run` → `solve-problem` → `wrap-up-run` | yes |
| `review-plan` | `review-plan` | yes |
| `improve-extension` | `improve-extension-skill` | no |
| `attach` | `attach-stack` | no |
| `list-stacks` | `attach-stack` | no |
| `sync` | `attach-stack` | no |
| `detach` | `attach-stack` | no |
| `retry` | `retry-workflow` → target: `run` (target `run` or `execution`), `review-plan` (`plan`), `solve-problem` (`problem`) | by target |

`retry` is reached three ways: the user asks; after a failed, blocked or stopped result you offer the targets and they pick; `status` shows a target with new evidence. Retry never starts by itself. If the target is unclear, ask.

## 3. Common rules

- Criteria: completion criteria come from the source or from the user's own words. A title is not a completion criterion: when an item is to run and none is given, ask the user, and do not run it until they answer.
- Limits: never ask the user to set limits. Show those in force and go on. Before every AI call run `ledger gate --module <kind>`; if it refuses, do not make the call. Usage is collected automatically; never ask for token totals.
- Work: one work record per unit of work, linked to the plan item (`step begin … --task <id>`, `step end`). Plan, work and attempt history stay linked by stable IDs.
- Approval: never run code, attach a stack or hand over a plan file without the user's approval of exactly what was shown.
- Plan: `plan show` names the owner. Core owns it: change it with `plan upsert`. A stack owns it: Core only reads.
- Judgment steps: first a quiet Core check of the records, then the extension's review if one is attached and approved, then merge and save with `plan upsert` / `plan view add`. Without an extension, Core's view alone.
- A stage the attached stack defines follows that stack's rules. Every other stage follows the Core procedure.

## 4. Reading the internal skills

`skill internal` lists them; `skill internal <name>` prints one. They are not tool skills and are never shown to the user. Each has the same header: input, records to read, records to write, commands, when to ask, extension rules first.

## 5. Finishing

Show the status first, then the report. Report every `warning:` line the commands printed. If the required cycle or collector is unavailable, say so and continue only with the Core-only behaviour the user asked for. Then `step end talk` if it is still open.
