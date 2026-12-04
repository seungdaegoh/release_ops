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

## Install and try

```sh
pip install .            # Python >= 3.9, standard library only
release-ops doctor       # settings, where each came from, state folder, plug-ins
release-ops work start chat
release-ops ledger record --id demo:1 --hours 0.5 --source demo
release-ops ledger show
release-ops ledger gate --sample 20000   # exit 0 = may start, 1 = blocked
release-ops ledger gate --module clarify --record --id call-1 --hours 0.5 --tokens 1234   # samples from the call history; record the call
```

## Settings

Layers, later wins, merged key by key (lists are replaced, `null` = unset):

1. built-in defaults
2. `release_ops.json` in the project root (or `--config`, or `$RELEASE_OPS_CONFIG`)
3. layers injected by a host program (for example per-user limits pushed by a server)
4. `config.json` in the current directory

See [release_ops.example.json](release_ops.example.json). State lives in `$RELEASE_OPS_STATE_DIR`, the `state_dir`
setting, or `<root>/.release_ops/`.

## Plug-ins

List importable modules in `"extensions"`. A module exposes `register(registry)` and may declare `API_VERSION`.

## Tests

```sh
PYTHONPATH=src python -m unittest discover -s tests -t .
```

License: Apache-2.0.
