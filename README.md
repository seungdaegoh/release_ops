# release_ops

A small, dependency-free core for tracking AI-assisted work: **work records**, a **weekly usage ledger**, and a
**budget gate** that decides whether new work may start. Everything specific to a team or tool is a plug-in.

> Status: `0.1.0.dev0`. The plug-in API is provisional until the first release.

## Ideas

- **Work record** — start / pause / resume / finish for one unit of work; append-only events, safe to repeat.
- **Usage ledger** — tokens and AI hours per budget week. Recording is idempotent by event id, so the same run reported
  twice (two collectors, two devices) is counted once.
- **Budget gate** — weekly and daily limits for tokens and AI hours. Every decision is appended to a decision log with the
  settings that were in force, so you can later explain why work was allowed or blocked.
- **Plug-ins** — usage collectors, status sections, hooks and commands attach through a registry. The core never imports
  a plug-in. A collector that fails is reported and never blocks work; a failure is not treated as zero usage.

## Clone, set up, and try

```sh
mkdir my_project
cd my_project/
git clone https://github.com/seungdaegoh/release_ops.git ops
ls ops/                       # skills/ and the state folders are already present
./ops/setup                 # from my_project/; creates workspace files here
release-ops --root . checkup
# Or use the checkout-relative form:
cd ops/
./setup                     # state stays here; workspace files go in ../
release-ops --root .. checkup  # settings, state folder, and plug-ins for my_project/
```

The clone already includes the `skills/` tree and `plan/`, `autonomy/`, `work/`,
`user-time/`, and `solving/`. `./setup` also creates `attached.json`, the list of
attached libraries. It stays local: Git ignores it, so what you attach is not
committed by accident.
`./setup` uses the checkout as the Core state directory and its parent as the
workspace root, regardless of the checkout's folder name. It creates
`../ops.json`, `../todo.md`, and both agent pointers. Runtime records are
written beside the Core source; `.gitignore` excludes those generated records.
`./setup` is safe to repeat and preserves tracked source files. It supports
`--state-dir` and `--view` when paths are already in use. Setup asks nothing: it
prints the limits in force. Core declares one cycle itself, `core` (step `talk` attended, step `work` autonomous), so person time is counted even with no extension attached; `talk` and `work` are reserved step names. By default a person's attended time is limited to
1h 30m a day and 7h a week (`user_time`), and tokens to 100M a week. Daily
tokens and AI hours have no limit.
Change them in the generated `ops.json` if you need to.

Updating a checkout from before `attached.json` became local, with a library
already attached (Git refuses to pull over the changed file):

```sh
cd ops/
cp attached.json ../attached.backup.json
git checkout -- attached.json
git pull
mv ../attached.backup.json attached.json
```

## Settings

Layers, later wins, merged key by key (lists are replaced, `null` = unset):

1. built-in defaults
2. legacy `release_ops.json` and `config.json` inputs
3. `ops.json` in the project root
4. layers injected by a host program; `--config` / `$RELEASE_OPS_CONFIG` wins last

State lives in `$RELEASE_OPS_STATE_DIR`, the `state_dir` setting, or `<root>/ops/`.

## Steps, status and the agent's skills

The agent skill `talk` calls Core through a few thin commands; you rarely type them yourself.

```sh
release-ops --root . step begin talk            # time rule of the step's kind + a work record (reused if open)
release-ops --root . step end talk              # finish and account the work, stop the time (autonomous: seal)
release-ops --root . status                     # read-only view: budget, time, work, plan, stacks, extension sections
release-ops --root . step check                 # time sessions and works still open; exit 1 if any
release-ops --root . plan view add --item T-1 --source <name> --skill <skill> --summary "..."   # a second reviewer's view, any plan owner
release-ops --root . skill internal             # Core's internal procedures; `skill internal <name>` prints one
```

`step begin` exits 3 at a reached time limit and 4 near it (ask the person, `time ack`, begin again) and starts no work in
both cases. `step end` closes the time even if the accounting fails (exit 1); running it again repeats only the accounting.
`checkup` and `ledger sync` also list anything left open.

## What Core cannot see

Core counts what passes through its commands. It does not watch the agent, so these go uncounted and no warning is raised:

- **A model call without `ledger gate`** — no decision is logged and no tokens are charged (usage collected by `ledger sync`
  from a usage source is still added).
- **Work done without `step begin`** — no person time, AI time or work record.
- **A work that was cut off** — until `work recover --apply`, `step check` lists it; after that it is closed as
  `interrupted` and its AI time is not added to the ledger.
- **An attended step that was never ended** — `step check` lists it, but the next start closes it with 0 minutes, so only
  the call minutes remain.

A clock that is in a week before the ledger's week is refused (exit 2) and nothing is written.

## Attaching a library

```sh
release-ops --root . stack inspect ./my_library          # read-only review summary
release-ops --root . stack attach ./my_library \
    --approve-code <code_sha256> --approve-plan          # only what you reviewed and agree to
release-ops --root . skill list
release-ops --root . stack disable <name>                # turn off without removing; `stack enable <name>` turns it on
release-ops --root . stack detach <name>                 # restores the plan entry it changed
```

A library may carry a `stack.json` that names its skill, knowledge, policy and code folders, an optional extension
module, and the plan file it wants to own. For a library without one, `stack attach` scans the folder and writes the
declaration in the state folder (`<root>/ops/stacks/<name>/stack.json`); the library itself is never written to. Skill files in `.claude/` and `.agents/`
are skipped when the library also keeps skills elsewhere. `stack sync`
rescans while that file is untouched and follows it once you edit it. `detach` removes it, or sets an edited one aside.
A turned-off library keeps its approvals and any plan file it owns. Attaching the same folder again changes nothing,
except an approval you give then for something still pending. Its code runs only while it matches the digest you approved; `stack sync`
and `stack approve` handle later changes. Core writes only the `plan` entry of `ops.json`, and only with
`--approve-plan`. While a library owns the plan file, Core reads it and never writes it.

## Plug-ins

List importable modules in `"extensions"`. A module exposes `register(registry)` and may declare `API_VERSION`.
Modules listed there are loaded without the code review that `stack attach` does.

## Tests

```sh
pip install -e '.[test]'
python -m pytest -q
```

License: Apache-2.0.
