"""Generate the read-only Markdown view of structured plan items."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

from release_ops.core.lock import lock_exclusive, replace_atomic, unlock
from release_ops.plan.owner import plan_owner

_MARKER = "<!-- release-ops: generated plan view; edit through talk -->"
_LEGACY_MARKERS = ("<!-- release-ops: generated plan view; edit through supervise -->",)   # views written before the rename
DEFAULT_VIEW = "todo.md"


def render_todo(items):
    lines = [_MARKER, "", "# Work plan", ""]
    if not items:
        lines.append("No plan items yet.")
    for item in items:
        lines.extend(("## %s — %s" % (item["id"], item["title"]), "", "- Status: %s" % item["status"]))
        if item.get("depends_on"):
            lines.append("- Depends on: %s" % ", ".join(item["depends_on"]))
        if item.get("work_ids"):
            lines.append("- Work: %s" % ", ".join(item["work_ids"]))
        acceptance = item.get("acceptance") or []
        if isinstance(acceptance, str):
            acceptance = [acceptance]
        if acceptance:
            lines.append("- Acceptance:")
            lines.extend("  - %s" % value for value in acceptance)
        if item.get("open_questions"):
            lines.append("- Open questions:")
            lines.extend("  - %s" % value for value in item["open_questions"])
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def sync_view(ctx, items, path=None):
    """Write an owned read-only plan view; preserve unowned files and back up manual edits."""
    plan = ctx.config.get("plan") or {}
    owner = plan_owner(ctx.config)
    if owner or ("view" in plan and plan["view"] is None):
        return {"path": None, "written": False, "conflict": False, "backup": None, "owner": owner}
    configured = plan.get("view")
    path = path or (Path(configured).expanduser() if configured else ctx.root / DEFAULT_VIEW)
    if not path.is_absolute():
        path = ctx.root / path
    path = path.resolve()
    meta = ctx.state_dir / "plan" / "view.json"
    lock_path = meta.with_suffix(".lock")
    content = render_todo(items)
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    meta.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        lock_exclusive(lock)
        try:
            previous = {}
            try:
                previous = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            if path.exists():
                old = path.read_text(encoding="utf-8", errors="replace")
                if _MARKER not in old and not any(m in old for m in _LEGACY_MARKERS):
                    return {"path": str(path), "written": False, "conflict": True, "backup": None}
                old_hash = hashlib.sha256(old.encode("utf-8")).hexdigest()
                if (previous.get("sha256") and previous["sha256"] != old_hash) or (not previous.get("sha256") and old_hash != digest):
                    backup = meta.parent / "todo.edited.md"
                    if backup.exists():
                        backup = meta.parent / ("todo.edited-%s.md" % ctx.now.strftime("%Y%m%dT%H%M%S.%f%z"))
                    _atomic_write(backup, old)
                    backup_path = str(backup)
                else:
                    backup_path = None
            else:
                backup_path = None
            _atomic_write(path, content)
            _atomic_write(meta, json.dumps({"path": str(path), "sha256": digest}, indent=2, sort_keys=True) + "\n")
            return {"path": str(path), "written": True, "conflict": False, "backup": backup_path, "items": len(items)}
        finally:
            unlock(lock)


def _atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + "-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        replace_atomic(temporary, str(path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
