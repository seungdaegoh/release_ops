"""Where release_ops keeps its state (standard library only).

State folder, first match wins: the `state_dir` setting, the RELEASE_OPS_STATE_DIR environment variable, then the
workspace default unless it conflicts with an existing non-Core directory. Existing `.release_ops` state is preserved.
The layout below the selected directory is fixed so that existing ledgers can be read as they are:
  autonomy/budget-ledger.json   weekly ledger          work/<id>/events.jsonl   work records
  autonomy/decisions.jsonl      gate decision log      other folders are owned by plug-ins
"""
import os
from pathlib import Path

ENV = "RELEASE_OPS_STATE_DIR"
DEFAULT_STATE_DIR_NAME = "ops"
LEGACY_STATE_DIR_NAME = ".release_ops"


def _owned_release_ops(path):
    marker = path / "attached.json"
    if marker.is_file():
        try:
            import json
            return json.loads(marker.read_text(encoding="utf-8")).get("owner") == "release-ops"
        except (OSError, ValueError):
            return False
    return any((path / name).is_dir() for name in ("autonomy", "work", "user-time", "solving", "plan", "stacks"))


def state_dir(root, setting=None, environ=None):
    environ = os.environ if environ is None else environ
    root = Path(root).resolve()
    if setting:
        chosen = Path(setting).expanduser()
        return (root / chosen if not chosen.is_absolute() else chosen).resolve()
    chosen = environ.get(ENV)
    if chosen:
        return Path(chosen).expanduser().resolve()
    default = root / DEFAULT_STATE_DIR_NAME
    legacy = root / LEGACY_STATE_DIR_NAME
    if legacy.exists() and _owned_release_ops(legacy):
        return legacy
    if legacy.exists() and not default.exists():
        return legacy
    if default.exists() and not _owned_release_ops(default):
        return legacy
    return default
