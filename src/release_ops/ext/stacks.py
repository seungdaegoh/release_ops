"""Read-only discovery and local attachment of skill/document stacks."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from release_ops.core.lock import lock_exclusive, replace_atomic, unlock

_SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "build", "dist", "reports"}
_MAX_DEPTH = 8


def _name(value):
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "").strip()).strip(".-_")
    if not value:
        raise ValueError("stack name must contain letters or digits")
    return value[:80]


def _files(source):
    for current, directories, filenames in os.walk(source):
        current_path = Path(current)
        rel_dir = current_path.relative_to(source)
        depth = len(rel_dir.parts)
        directories[:] = sorted(name for name in directories if name not in _SKIP_DIRS and depth < _MAX_DEPTH)
        for filename in sorted(filenames):
            path = current_path / filename
            relative = path.relative_to(source)
            if path.is_symlink() or filename == ".DS_Store" or filename.endswith((".pyc", ".pyo", ".lock")):
                continue
            yield path, relative.as_posix()


def _digest(files, predicate):
    digest = hashlib.sha256()
    found = False
    for path, relative in files:
        if not predicate(path, relative):
            continue
        found = True
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest() if found else None


def inspect_stack(ctx, source, name=None):
    """Inspect a stack without writing to it; return a deterministic review summary."""
    root = Path(ctx.root).resolve()
    source = Path(source).expanduser()
    if not source.is_absolute():
        source = root / source
    source = source.resolve()
    if not source.is_dir():
        raise FileNotFoundError("stack directory not found: %s" % source)
    files = list(_files(source))
    skills, knowledge, policies, code = [], [], [], []
    for path, relative in files:
        if path.name == "SKILL.md":
            skill_name = path.parent.name
            skills.append({"name": skill_name, "path": str(path), "sha256": _sha(path)})
        if path.name in ("AGENTS.md", "CLAUDE.md"):
            policies.append(str(path))
        if path.suffix.lower() == ".py":
            code.append((path, relative))
        if path.suffix.lower() in (".md", ".rst", ".txt") and any(part.lower() in ("docs", "wiki", "knowledge") for part in Path(relative).parts[:-1]):
            knowledge.append(str(path))
    skills.sort(key=lambda row: (row["name"].lower(), row["path"]))
    knowledge.sort()
    policies.sort()
    code.sort(key=lambda row: row[1])
    return {
        "name": _name(name or source.name),
        "source": str(source),
        "outside_root": not source.is_relative_to(root),
        "skills": skills,
        "knowledge": knowledge,
        "policies": policies,
        "code_sha256": _digest(files, lambda path, rel: path.suffix.lower() == ".py"),
        "code_files": len(code),
        "api_version": 1,
    }


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class StackStore:
    """Store reviewed attachments under Core's state directory; never edit a source stack."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.path = ctx.state_dir / "attached.json"
        self.lock_path = self.path.with_suffix(".lock")

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = None
        legacy = self.ctx.state_dir / "stacks" / "attached.json"
        if data is None:
            # Read the earlier development layout once, then all writes use
            # the canonical state-root registry documented in DESIGN §10.1.
            try:
                data = json.loads(legacy.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return {"owner": "release-ops", "schema_version": 1, "stacks": []}
        if data.get("owner") != "release-ops" or data.get("schema_version") != 1:
            raise ValueError("unsupported or unowned stack registry")
        if legacy.is_file() and legacy != self.path:
            try:
                old = json.loads(legacy.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                old = None
            if old and old.get("owner") == "release-ops" and old.get("schema_version") == 1:
                names = {item.get("name") for item in data["stacks"]}
                data["stacks"].extend(item for item in old.get("stacks", []) if item.get("name") not in names)
        return data

    def list(self):
        return list(self.read()["stacks"])

    def attach(self, source, name=None, approve_code=False, registry=None):
        summary = inspect_stack(self.ctx, source, name)
        has_code = bool(summary["code_files"])
        if has_code and not approve_code:
            summary["code_enabled"] = False
            summary["approved_code_sha256"] = None
        else:
            summary["code_enabled"] = has_code
            summary["approved_code_sha256"] = summary["code_sha256"] if has_code else None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as lock:
            lock_exclusive(lock)
            try:
                data = self.read()
                if any(item["name"] == summary["name"] for item in data["stacks"]):
                    raise ValueError("stack %r is already attached" % summary["name"])
                data["stacks"].append(summary)
                self._write(data)
            finally:
                unlock(lock)
        if registry is not None:
            self.register(summary, registry)
        return summary

    @staticmethod
    def register(stack, registry):
        registry.add_stack(stack)
        for skill in stack["skills"]:
            registry.add_skill_dir(Path(skill["path"]).parent)
        registry.add_knowledge(stack["source"])

    def detach(self, name):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as lock:
            lock_exclusive(lock)
            try:
                data = self.read()
                kept = [item for item in data["stacks"] if item["name"] != name]
                if len(kept) == len(data["stacks"]):
                    raise KeyError("unknown stack: %s" % name)
                data["stacks"] = kept
                self._write(data)
            finally:
                unlock(lock)

    def approve_code(self, name, reviewed_sha256):
        """Enable stack code only when the reviewed digest still matches the source tree."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as lock:
            lock_exclusive(lock)
            try:
                data = self.read()
                stack = next((item for item in data["stacks"] if item["name"] == name), None)
                if stack is None:
                    raise KeyError("unknown stack: %s" % name)
                summary = inspect_stack(self.ctx, stack["source"], name)
                current = summary["code_sha256"]
                if not current or current != reviewed_sha256:
                    raise ValueError("reviewed code digest does not match the current stack")
                stack["code_sha256"] = current
                stack["approved_code_sha256"] = current
                stack["code_enabled"] = True
                self._write(data)
                return dict(stack)
            finally:
                unlock(lock)

    def sync(self):
        """Refresh document hashes and disable code whose approved digest changed."""
        warnings = []
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as lock:
            lock_exclusive(lock)
            try:
                data = self.read()
                for stack in data["stacks"]:
                    summary = inspect_stack(self.ctx, stack["source"], stack["name"])
                    stack["skills"] = summary["skills"]
                    stack["knowledge"] = summary["knowledge"]
                    stack["policies"] = summary["policies"]
                    stack["outside_root"] = summary["outside_root"]
                    current = summary["code_sha256"]
                    if current != stack.get("code_sha256"):
                        stack["code_sha256"] = current
                        stack["code_enabled"] = False
                        warnings.append("stack %s code changed; code is disabled until reviewed again" % stack["name"])
                self._write(data)
            finally:
                unlock(lock)
        return warnings

    def _write(self, data):
        fd, temporary = tempfile.mkstemp(prefix=".attached-", suffix=".tmp", dir=str(self.path.parent))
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
