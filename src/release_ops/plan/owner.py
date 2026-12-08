"""Who writes the plan file: Core by default, an attached stack only after the user approved its declaration.

The only part of the user's settings file that Core ever changes is the `plan` entry, and only on that approval.
"""
import json
import os
import tempfile
from pathlib import Path

from release_ops.core.config import read_json_object
from release_ops.core.lock import replace_atomic

CORE = "core"
SETTINGS_NAME = "ops.json"


class PlanConflict(ValueError):
    pass


def plan_owner(config):
    """Name of the stack that owns the plan file, or None when Core owns it."""
    owner = (config.get("plan") or {}).get("owner")
    return None if owner in (None, "", CORE) else owner


def settings_path(root):
    return Path(root) / SETTINGS_NAME


def read_plan(root):
    """The `plan` entry of the user's settings file, or None."""
    path = settings_path(root)
    return read_json_object(path).get("plan") if path.is_file() else None


def write_plan(root, value):
    """Replace only the `plan` entry (None removes it); every other setting is kept."""
    path = settings_path(root)
    if not path.is_file():
        raise PlanConflict("%s not found; run setup first" % path)
    data = read_json_object(path)
    if value is None:
        data.pop("plan", None)
    else:
        data["plan"] = value
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + "-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        replace_atomic(temporary, str(path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def server_defines_plan(config):
    """True when server-owned settings fix the plan entry: a workspace change could not take effect."""
    return any(label == "server settings" and path and "plan" in read_json_object(path) for label, path in config.sources)


def claim_value(ctx, owner, source):
    """Check that `owner` may take the plan file and return (previous entry, new entry)."""
    if server_defines_plan(ctx.config):
        raise PlanConflict("server settings define the plan entry; ask the administrator")
    previous = read_plan(ctx.root)
    current = (previous or {}).get("owner")
    if current not in (None, "", CORE, owner):
        raise PlanConflict("the plan file is already owned by %r; detach it or choose which file to use" % current)
    value = dict(previous or {})
    value.update(owner=owner, source=source)
    return previous, value
