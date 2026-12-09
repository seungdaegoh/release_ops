"""Views: what a second reviewer (usually an extension's skill) said about a plan item, kept as it was said.

Core never interprets a summary. Views are stored apart from the plan items, so they work the same whoever owns the plan file:
when an extension owns it, Core writes no plan item and no todo file, only views.
"""
import json
import os
import tempfile

from release_ops.core.lock import lock_exclusive, replace_atomic, unlock


class ViewStore:
    SCHEMA_VERSION = 1

    def __init__(self, ctx):
        self.path = ctx.state_dir / "plan" / "views.json"
        self.lock_path = self.path.with_suffix(".lock")

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema_version": self.SCHEMA_VERSION, "views": []}
        if data.get("schema_version") != self.SCHEMA_VERSION or not isinstance(data.get("views"), list):
            raise ValueError("unsupported plan views file: %s" % self.path)
        return data

    def list(self, item_id=None):
        return [v for v in self.read()["views"] if item_id is None or v["item_id"] == item_id]

    def add(self, view, at):
        """Append one view: item_id, source, skill, summary, differs_from_core. Never changes an earlier view."""
        for key in ("item_id", "source", "skill", "summary"):
            if not isinstance(view.get(key), str) or not view[key].strip():
                raise ValueError("a view needs %s" % key)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as lock:
            lock_exclusive(lock)
            try:
                data = self.read()
                saved = {"view_id": "V-%04d" % (len(data["views"]) + 1), "item_id": view["item_id"], "source": view["source"],
                         "skill": view["skill"], "summary": view["summary"], "differs_from_core": bool(view.get("differs_from_core")),
                         "at": at.isoformat()}
                data["views"].append(saved)
                self._write(data)
                return saved
            finally:
                unlock(lock)

    def _write(self, data):
        fd, temporary = tempfile.mkstemp(prefix=".views-", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            replace_atomic(temporary, str(self.path))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
