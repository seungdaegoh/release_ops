"""Where release_ops keeps its state (standard library only).

State folder, first match wins: the `state_dir` setting, the RELEASE_OPS_STATE_DIR environment variable, then
`<root>/.release_ops`. The layout below it is fixed so that existing ledgers can be read as they are:
  autonomy/budget-ledger.json   weekly ledger          work/<id>/events.jsonl   work records
  autonomy/decisions.jsonl      gate decision log      other folders are owned by plug-ins
"""
import os
from pathlib import Path

ENV = "RELEASE_OPS_STATE_DIR"


def state_dir(root, setting=None, environ=None):
    environ = os.environ if environ is None else environ
    chosen = setting or environ.get(ENV)
    if chosen:
        return Path(chosen).expanduser().resolve()
    return Path(root).resolve() / ".release_ops"
