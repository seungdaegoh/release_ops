"""Append-history structured plan store with atomic updates."""
import json
import os
import tempfile

from release_ops.core.lock import lock_exclusive, replace_atomic, unlock


class PlanStore:
    SCHEMA_VERSION = 1

    def __init__(self, ctx):
        self.path = ctx.state_dir / "plan" / "items.json"
        self.lock_path = self.path.with_suffix(".lock")

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema_version": self.SCHEMA_VERSION, "items": []}
        if data.get("schema_version") != self.SCHEMA_VERSION:
            raise ValueError("unsupported plan schema_version: %r" % data.get("schema_version"))
        if not isinstance(data.get("items"), list):
            raise ValueError("plan items must be a list")
        return data

    def list(self):
        return list(self.read()["items"])

    def upsert(self, item, at):
        """Create or revise an item while preserving every prior revision."""
        if any(not item.get(key) for key in ("id", "title", "status")):
            raise ValueError("plan item requires id, title, and status")
        if item["status"] not in ("planned", "ready", "in_progress", "blocked", "completed", "cancelled"):
            raise ValueError("unsupported plan status: %r" % item["status"])
        questions = item.get("open_questions")
        if questions is not None and not (isinstance(questions, list) and all(isinstance(q, str) and q for q in questions)):
            raise ValueError("open_questions must be a list of non-empty text")
        if item["status"] in ("ready", "in_progress", "completed") and not item.get("acceptance"):
            raise ValueError("a %s plan item requires acceptance criteria" % item["status"])
        if item["status"] in ("planned", "blocked") and not (item.get("acceptance") or questions):
            raise ValueError("a %s plan item requires acceptance or open_questions" % item["status"])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as lock:
            lock_exclusive(lock)
            try:
                data = self.read()
                items = data["items"]
                prior = next((row for row in items if row["id"] == item["id"]), None)
                updated = dict(item)
                updated.setdefault("depends_on", [])
                updated.setdefault("work_ids", list(prior.get("work_ids", [])) if prior else [])    # a link Core made survives a status change
                updated["updated_at"] = at.isoformat()
                if prior:
                    updated["revision"] = int(prior.get("revision", 1)) + 1
                    history = list(prior.get("history", []))
                    history.append({key: value for key, value in prior.items() if key != "history"})
                    updated["history"] = history
                    index = items.index(prior)
                    items[index] = updated
                else:
                    updated["revision"] = 1
                    updated["history"] = []
                    items.append(updated)
                self._write(data)
                return updated
            finally:
                unlock(lock)

    def link_work(self, item_id, work_id, at):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as lock:
            lock_exclusive(lock)
            try:
                data = self.read()
                item = next((row for row in data["items"] if row["id"] == item_id), None)
                if item is None:
                    raise KeyError("unknown plan item: %s" % item_id)
                if work_id not in item["work_ids"]:
                    previous = {key: value for key, value in item.items() if key != "history"}
                    item["work_ids"].append(work_id)
                    item["updated_at"] = at.isoformat()
                    item["revision"] = int(item.get("revision", 1)) + 1
                    history = list(item.get("history", []))
                    history.append(previous)
                    item["history"] = history
                    self._write(data)
                return item
            finally:
                unlock(lock)

    def _write(self, data):
        fd, temporary = tempfile.mkstemp(prefix=".items-", suffix=".tmp", dir=str(self.path.parent))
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
