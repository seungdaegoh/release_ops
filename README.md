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
ls ops/                       # attached.json, skills/, and the state folders are already present
./ops/setup                 # from my_project/; creates workspace files here
release-ops --root . doctor
# Or use the checkout-relative form:
cd ops/
./setup                     # state stays here; workspace files go in ../
release-ops --root .. doctor  # settings, state folder, and plug-ins for my_project/
```

The clone already includes `attached.json` with an empty stack list, the
`skills/` tree, and `plan/`, `autonomy/`, `work/`, `user-time/`, and `solving/`.
`./setup` uses the checkout as the Core state directory and its parent as the
workspace root, regardless of the checkout's folder name. It creates
`../ops.json`, `../todo.md`, and both agent pointers. Runtime records are
written beside the Core source; `.gitignore` excludes those generated records.
`./setup` is safe to repeat and preserves tracked source files. It supports
`--state-dir` and `--view` when paths are already in use. The generated `ops.json` is a settings
draft. Set a token limit there before asking `supervise` to start AI work; an
unset token limit keeps the Core gate closed.

## Settings

Layers, later wins, merged key by key (lists are replaced, `null` = unset):

1. built-in defaults
2. legacy `release_ops.json` and `config.json` inputs
3. `ops.json` in the project root
4. layers injected by a host program; `--config` / `$RELEASE_OPS_CONFIG` wins last

State lives in `$RELEASE_OPS_STATE_DIR`, the `state_dir` setting, or `<root>/ops/`.

## Plug-ins

List importable modules in `"extensions"`. A module exposes `register(registry)` and may declare `API_VERSION`.

## Tests

```sh
PYTHONPATH=src python -m unittest discover -s tests -t .
```

License: Apache-2.0.
