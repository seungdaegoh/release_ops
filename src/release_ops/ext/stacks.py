"""Read-only discovery and local attachment of skill/document stacks."""
import hashlib
import importlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from release_ops import __version__
from release_ops.core.lock import lock_exclusive, replace_atomic, unlock
from release_ops.ext.api import API_VERSION
from release_ops.ext.registry import CORE_SETTING_KEYS
from release_ops.plan import owner as plan_owner_mod

_SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", "build", "dist", "reports"}
_MAX_DEPTH = 8
_POINTER_DIRS = {".claude", ".agents"}  # tool folders; their SKILL.md files usually point at a master elsewhere
DECLARATION = "stack.json"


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


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _version_key(text):
    match = re.match(r"^(\d+(?:\.\d+)*)(?:\.dev(\d+))?$", text.strip())
    if not match:
        raise ValueError("unsupported version: %r" % text)
    numbers = [int(part) for part in match.group(1).split(".")]
    numbers += [0] * (3 - len(numbers))
    dev = match.group(2)
    return (tuple(numbers), 0 if dev is not None else 1, int(dev or 0))


def _inside(source, relative):
    """A declared path, which must exist below the stack folder."""
    if not isinstance(relative, str) or not relative:
        raise ValueError("declared paths must be non-empty strings")
    path = (source / relative).resolve()
    if path != source and not path.is_relative_to(source):
        raise ValueError("declared path leaves the stack folder: %s" % relative)
    if not path.exists():
        raise ValueError("declared path not found: %s" % relative)
    return path


def read_declaration(source):
    """The stack's own `stack.json`, validated; None when it has none."""
    path = Path(source) / DECLARATION
    if not path.is_file():
        return None
    return _validated(_load_json(path), path)


def _load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError("%s is not valid JSON: %s" % (path, exc))


def _validated(data, path):
    if not isinstance(data, dict) or data.get("api_version") != API_VERSION:
        raise ValueError("%s needs api_version %s" % (path, API_VERSION))
    if not data.get("sources"):
        raise ValueError("%s needs at least one entry in sources" % path)
    taken = set(data.get("config_blocks") or {}) & set(CORE_SETTING_KEYS)
    if taken:
        raise ValueError("a stack cannot define Core settings: %s" % ", ".join(sorted(taken)))
    for requirement in data.get("requires") or []:
        match = re.match(r"^release_ops\s*>=\s*(\S+)$", requirement)
        if not match:
            raise ValueError("unsupported requirement: %r" % requirement)
        if _version_key(__version__) < _version_key(match.group(1)):
            raise ValueError("stack requires %s; this is %s" % (requirement, __version__))
    plan_source = data.get("plan_source")
    if plan_source is not None:
        chosen = Path(plan_source)
        if chosen.is_absolute() or ".." in chosen.parts or not chosen.name:
            raise ValueError("plan_source must be a path below the workspace root")
    return data


def _external_declaration(ctx, path, source):
    """A declaration Core wrote in its state folder and the user then edited. Its folder paths are relative to the workspace
    root (or absolute); they are turned into paths relative to the stack folder and may not leave it."""
    data = _validated(_load_json(path), path)
    root = Path(ctx.root).resolve()

    def below(value):
        if not isinstance(value, str) or not value:
            raise ValueError("declared paths must be non-empty strings")
        chosen = (root / value).resolve()
        if chosen != source and not chosen.is_relative_to(source):
            raise ValueError("declared path is outside the stack folder: %s" % value)
        return chosen.relative_to(source).as_posix()

    for entry in data["sources"]:
        entry["path"] = below(entry.get("path"))
    if data.get("module"):
        data["module"] = dict(data["module"], path=below(data["module"].get("path")))
    if data.get("code"):
        data["code"] = [below(item) for item in data["code"]]
    return data


def generated_declaration(ctx, summary):
    """The declaration for a folder that has none, from what the scan found. A module or a plan file is never chosen
    here: only the user names those."""
    root, source = Path(ctx.root).resolve(), Path(summary["source"])

    def relative(path):
        return Path(path).relative_to(source).as_posix()

    knowledge = set()
    for path in summary["knowledge"]:
        parts = Path(relative(path)).parts[:-1]
        depth = next(i for i, part in enumerate(parts) if part.lower() in ("docs", "wiki", "knowledge"))
        knowledge.add("/".join(parts[:depth + 1]))
    entry = {"path": source.relative_to(root).as_posix() if source.is_relative_to(root) else str(source)}
    for key, values in (("skills", {relative(Path(item["path"]).parent) for item in summary["skills"]}),
                        ("knowledge", knowledge), ("policy", {relative(item) for item in summary["policies"]})):
        if values:
            entry[key] = sorted(values)
    return {"name": summary["name"], "api_version": API_VERSION, "sources": [entry]}


def _skill_name(path):
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.startswith("---\n"):
        for line in text.split("---\n", 2)[1].splitlines():
            if line.startswith("name:"):
                return line.split(":", 1)[1].strip().strip("\"'") or path.parent.name
    return path.parent.name


def _declared(source, data):
    """Skills, knowledge and policies named by the declaration, and nothing else."""
    skills, knowledge, policies = {}, set(), set()
    for entry in data["sources"]:
        base = _inside(source, entry.get("path", "."))
        for item in entry.get("skills") or []:
            folder = _inside(base, item)
            found = [folder / "SKILL.md"] if (folder / "SKILL.md").is_file() else sorted(folder.glob("*/SKILL.md"))
            for path in found:
                if not path.is_symlink():
                    skills[str(path)] = {"name": _skill_name(path), "path": str(path), "sha256": _sha(path)}
        for item in entry.get("knowledge") or []:
            folder = _inside(base, item)
            knowledge.update(str(path) for path, _ in _files(folder) if path.suffix.lower() in (".md", ".rst", ".txt"))
        for item in entry.get("policy") or []:
            policies.add(str(_inside(base, item)))
    return list(skills.values()), sorted(knowledge), sorted(policies)


def _code_files(source, data):
    """(path, relative) of every Python file whose content must be reviewed before stack code runs."""
    module = (data or {}).get("module")
    roots = (data or {}).get("code")
    if module:
        if not module.get("name") or not module.get("path"):
            raise ValueError("module needs a name and a path")
        module_path = _inside(source, module["path"])
    if not roots:
        return [(path, rel) for path, rel in _files(source) if path.suffix.lower() == ".py"]
    folders = [_inside(source, item) for item in roots]
    if module and not any(module_path == folder or module_path.is_relative_to(folder) for folder in folders):
        raise ValueError("module.path must be inside the declared code folders")
    found = {}
    for folder in folders:
        for path, _ in _files(folder):
            if path.suffix.lower() == ".py":
                found[path.relative_to(source).as_posix()] = path
    return [(found[rel], rel) for rel in sorted(found)]


def _scanned(source):
    """Without a declaration: look at the whole folder."""
    masters, pointers, knowledge, policies = [], [], [], []
    for path, relative in _files(source):
        if path.name == "SKILL.md":
            found = pointers if _POINTER_DIRS & set(Path(relative).parts) else masters
            found.append({"name": path.parent.name, "path": str(path), "sha256": _sha(path)})
        if path.name in ("AGENTS.md", "CLAUDE.md"):
            policies.append(str(path))
        if path.suffix.lower() in (".md", ".rst", ".txt") and any(part.lower() in ("docs", "wiki", "knowledge") for part in Path(relative).parts[:-1]):
            knowledge.append(str(path))
    return masters or pointers, sorted(knowledge), sorted(policies)


def inspect_stack(ctx, source, name=None, external=None):
    """Inspect a stack without writing to it; return a deterministic review summary."""
    root = Path(ctx.root).resolve()
    source = Path(source).expanduser()
    if not source.is_absolute():
        source = root / source
    source = source.resolve()
    if not source.is_dir():
        raise FileNotFoundError("stack directory not found: %s" % source)
    data = read_declaration(source)
    declared, declaration_file = data is not None, source / DECLARATION
    if data is None and external is not None:
        data, declaration_file = _external_declaration(ctx, Path(external), source), Path(external)
    skills, knowledge, policies = _declared(source, data) if data else _scanned(source)
    skills.sort(key=lambda row: (row["name"].lower(), row["path"]))
    code = _code_files(source, data)
    digest_input = list(code)
    if data and code:  # a changed declaration (module name, code folders) needs a new review too
        digest_input.append((declaration_file, DECLARATION))
    return {
        "name": _name(name or (data or {}).get("name") or source.name),
        "source": str(source),
        "outside_root": not source.is_relative_to(root),
        "declared": declared,
        "module": (data or {}).get("module"),
        "plan_source": (data or {}).get("plan_source"),
        "skills": skills,
        "knowledge": knowledge,
        "policies": policies,
        "code_sha256": _digest(digest_input, lambda path, rel: True) if code else None,
        "code_files": len(code),
        "api_version": API_VERSION,
    }


class StackStore:
    """Store reviewed attachments under Core's state directory; never edit a source stack."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.path = ctx.state_dir / "attached.json"
        self.lock_path = self.path.with_suffix(".lock")

    # Paths below the workspace root are stored relative to it, so the workspace can be moved or cloned.
    def _convert(self, data, convert):
        data = json.loads(json.dumps(data))
        for stack in data.get("stacks", []):
            if "source" in stack:  # entries from the earlier development layout may be partial
                stack["source"] = convert(stack["source"])
            for skill in stack.get("skills", []):
                skill["path"] = convert(skill["path"])
            for key in ("knowledge", "policies"):
                if key in stack:
                    stack[key] = [convert(item) for item in stack[key]]
        return data

    def _stored(self, value):
        path, root = Path(value), Path(self.ctx.root).resolve()
        return path.relative_to(root).as_posix() if path.is_absolute() and path.is_relative_to(root) else str(value)

    def _resolved(self, value):
        path = Path(value)
        return str(path if path.is_absolute() else (Path(self.ctx.root).resolve() / path))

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
        return self._convert(data, self._resolved)

    # --- the declaration Core writes for a folder without one (state folder, never the stack's own folder)
    def declaration_path(self, name):
        return self.ctx.state_dir / "stacks" / name / DECLARATION

    def _edited_declaration(self, stack):
        """The generated declaration, when the user changed it: it is then what describes the stack. Else None."""
        path = self.declaration_path(stack["name"])
        if stack.get("declared") or not stack.get("declaration_sha256") or not path.is_file():
            return None
        if stack.get("declaration_edited") or _sha(path) != stack["declaration_sha256"]:
            return path
        return None

    def _write_declaration(self, stack):
        path = self.declaration_path(stack["name"])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(generated_declaration(self.ctx, stack), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        stack["declaration_sha256"] = _sha(path)
        stack.pop("declaration_edited", None)

    def _drop_declaration(self, stack):
        """Remove a generated declaration; an edited one is moved aside and its new path returned."""
        path = self.declaration_path(stack["name"])
        if not path.is_file():
            return None
        if stack.get("declaration_edited") or _sha(path) != stack.get("declaration_sha256"):
            kept = path.with_name("stack.edited.json")
            replace_atomic(str(path), str(kept))
            return str(kept)
        path.unlink()
        return None

    def _inspect_attached(self, stack):
        return inspect_stack(self.ctx, stack["source"], stack["name"], external=self._edited_declaration(stack))

    def set_enabled(self, name, enabled):
        """Turn a stack off or on without removing it. Approvals and plan ownership stay as they are."""
        with self._locked() as data:
            stack = next((item for item in data["stacks"] if item["name"] == name), None)
            if stack is None:
                raise KeyError("unknown stack: %s" % name)
            stack["enabled"] = bool(enabled)
            self._write(data)
            return dict(stack)

    def list(self):
        stacks = self.read()["stacks"]
        for stack in stacks:
            stack.setdefault("skills", [])
            stack.setdefault("enabled", True)
            if not stack.get("source") or not Path(stack["source"]).is_dir():
                stack["status"] = "missing"
            else:
                stack["status"] = "ok"
        return stacks

    def get(self, name):
        stack = next((item for item in self.list() if item["name"] == name), None)
        if stack is None:
            raise KeyError("unknown stack: %s" % name)
        return stack

    @contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+") as lock:
            lock_exclusive(lock)
            try:
                yield self.read()
            finally:
                unlock(lock)

    @staticmethod
    def _name_skills(stacks):
        """The first stack keeps a skill name; a later stack's same name is prefixed with its stack name."""
        taken = set()
        for stack in stacks:
            mine = set()
            for skill in stack.get("skills", []):
                declared = skill.get("declared_name", skill["name"])
                if declared in taken:
                    skill["declared_name"], skill["name"] = declared, "%s-%s" % (stack["name"], declared)
                else:
                    skill["name"] = declared
                    skill.pop("declared_name", None)
                mine.add(declared)
            taken |= mine

    def attach(self, source, name=None, approve_code=False, registry=None, approve_plan=False):
        summary = inspect_stack(self.ctx, source, name)
        has_code = bool(summary["code_files"])
        summary["code_enabled"] = bool(has_code and approve_code)
        summary["approved_code_sha256"] = summary["code_sha256"] if summary["code_enabled"] else None
        claim = None
        if approve_plan:
            if not summary["plan_source"]:
                raise plan_owner_mod.PlanConflict("stack %r declares no plan file" % summary["name"])
            claim = plan_owner_mod.claim_value(self.ctx, summary["name"], summary["plan_source"])
            if not plan_owner_mod.settings_path(self.ctx.root).is_file():
                raise plan_owner_mod.PlanConflict("settings file not found; run setup first")
            summary["plan_previous"], summary["plan_written"] = claim
        existing = next((item for item in self.list() if item["name"] == summary["name"]), None)
        if existing is not None:
            return self._attach_again(existing, summary, approve_code, approve_plan)
        with self._locked() as data:
            if any(item["name"] == summary["name"] for item in data["stacks"]):
                raise ValueError("stack %r is already attached" % summary["name"])
            summary["enabled"] = True
            if not summary["declared"]:
                if self.declaration_path(summary["name"]).is_file():       # left over from an earlier attach: do not lose it
                    self._drop_declaration(summary)
                self._write_declaration(summary)
            data["stacks"].append(summary)
            self._name_skills(data["stacks"])
            self._write(data)
            if claim:
                try:
                    plan_owner_mod.write_plan(self.ctx.root, claim[1])
                except Exception:
                    data["stacks"].pop()
                    self._write(data)
                    if not summary["declared"]:
                        self._drop_declaration(summary)
                    raise
        if registry is not None:
            self.register(summary, registry)
        return summary

    def _attach_again(self, existing, summary, approve_code, approve_plan):
        """Connecting the same folder once more changes nothing, except an approval given now for what was pending (§10.6).
        Changes in the folder are `sync`'s job."""
        if not existing.get("source") or Path(existing["source"]).resolve() != Path(summary["source"]):
            raise ValueError("stack %r is already attached from %s" % (summary["name"], existing.get("source")))
        name = summary["name"]
        if approve_plan and summary["plan_source"] != existing.get("plan_source"):
            raise plan_owner_mod.PlanConflict("stack %r now declares another plan file; run `stack sync` first" % name)
        if approve_code and summary["code_files"] and self.code_block_reason(existing):
            self.approve_code(name, summary["code_sha256"])        # only the digest the user reviewed
        if approve_plan and existing.get("plan_written") is None:
            self.approve_plan(name)
        return dict(self.get(name), already_attached=True)

    @staticmethod
    def register(stack, registry):
        registry.add_stack(stack)
        for skill in stack["skills"]:
            registry.add_skill_dir(Path(skill["path"]).parent)
        registry.add_knowledge(stack["source"])

    def code_block_reason(self, stack):
        """Why the stack's code must not run now, or None."""
        if not stack.get("code_enabled"):
            return "code is not approved"
        try:
            current = self._inspect_attached(stack)["code_sha256"]
        except (OSError, ValueError) as exc:
            return str(exc)
        if current != stack.get("approved_code_sha256"):
            return "code changed since it was approved"
        return None

    def restore(self, registry):
        """Put attached stacks back into the registry of a new process. Reads only; code runs only if still approved."""
        for stack in self.list():
            name = stack["name"]
            if stack["status"] == "missing":
                registry.warnings.append("stack %s: source folder is missing: %s" % (name, stack.get("source")))
                continue
            module = stack.get("module")
            label = module["name"] if module else name
            if not stack["enabled"]:
                if module:
                    registry.loaded.append((label, "disabled", "stack is turned off"))
                continue
            try:
                self.register(stack, registry)
                if not module:
                    continue
                if any(item[0] == label for item in registry.loaded):
                    registry.warnings.append("stack %s: %s is also loaded by the settings, without the code review" % (name, label))
                    continue
                reason = self.code_block_reason(stack)
                if reason:
                    registry.loaded.append((label, "disabled", reason))
                    registry.warnings.append("stack %s: %s" % (name, reason))
                    continue
                self._load(stack, module, registry)
            except Exception as exc:  # noqa: BLE001  a broken stack must not stop Core
                registry.loaded.append((label, "failed", "%s: %s" % (type(exc).__name__, exc)))
                registry.warnings.append("stack %s not loaded: %s: %s" % (name, type(exc).__name__, exc))
            else:
                registry.loaded.append((label, "ok", "stack %s" % name))

    @staticmethod
    def _load(stack, module, registry):
        folder = (Path(stack["source"]) / module["path"]).resolve()
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
        imported = importlib.import_module(module["name"])
        origin = getattr(imported, "__file__", None)
        if not origin or not Path(origin).resolve().is_relative_to(folder):
            raise RuntimeError("module %s was found outside the reviewed folder: %s" % (module["name"], origin))
        if getattr(imported, "API_VERSION", API_VERSION) != API_VERSION:
            raise RuntimeError("unsupported extension API version")
        imported.register(registry)

    def detach(self, name, keep_plan=False):
        with self._locked() as data:
            stack = next((item for item in data["stacks"] if item["name"] == name), None)
            if stack is None:
                raise KeyError("unknown stack: %s" % name)
            written = stack.get("plan_written")
            if written is not None:
                if plan_owner_mod.read_plan(self.ctx.root) == written:
                    plan_owner_mod.write_plan(self.ctx.root, stack.get("plan_previous"))
                elif not keep_plan:
                    raise plan_owner_mod.PlanConflict("the plan entry changed after attach; detach with --keep-plan to leave it as it is")
            data["stacks"] = [item for item in data["stacks"] if item["name"] != name]
            self._name_skills(data["stacks"])
            self._write(data)
            return None if stack.get("declared") else self._drop_declaration(stack)

    def approve_code(self, name, reviewed_sha256):
        """Enable stack code only when the reviewed digest still matches the source tree."""
        with self._locked() as data:
            stack = next((item for item in data["stacks"] if item["name"] == name), None)
            if stack is None:
                raise KeyError("unknown stack: %s" % name)
            summary = self._inspect_attached(stack)
            current = summary["code_sha256"]
            if not current or current != reviewed_sha256:
                raise ValueError("reviewed code digest does not match the current stack")
            stack.update(code_sha256=current, approved_code_sha256=current, code_enabled=True,
                         module=summary["module"], code_files=summary["code_files"])
            self._write(data)
            return dict(stack)

    def approve_plan(self, name):
        """Hand the plan file to this stack after the user approved its declaration."""
        with self._locked() as data:
            stack = next((item for item in data["stacks"] if item["name"] == name), None)
            if stack is None:
                raise KeyError("unknown stack: %s" % name)
            if not stack.get("plan_source"):
                raise plan_owner_mod.PlanConflict("stack %r declares no plan file" % name)
            previous, value = plan_owner_mod.claim_value(self.ctx, name, stack["plan_source"])
            before = stack.get("plan_previous") if stack.get("plan_written") is not None else previous
            plan_owner_mod.write_plan(self.ctx.root, value)
            stack["plan_previous"], stack["plan_written"] = before, value
            self._write(data)
            return dict(stack)

    def sync(self):
        """Refresh document hashes and disable code whose approved digest changed."""
        warnings = []
        with self._locked() as data:
            for stack in data["stacks"]:
                try:
                    edited = self._edited_declaration(stack)
                    summary = inspect_stack(self.ctx, stack["source"], stack["name"], external=edited)
                except (KeyError, OSError, ValueError) as exc:
                    stack["code_enabled"] = False
                    warnings.append("stack %s cannot be read; code is disabled: %s" % (stack["name"], exc))
                    continue
                for key in ("skills", "knowledge", "policies", "outside_root", "declared", "module", "plan_source", "code_files"):
                    stack[key] = summary[key]
                if edited:
                    stack["declaration_edited"] = True
                elif summary["declared"]:                                   # the folder got its own stack.json: that one counts
                    if stack.pop("declaration_sha256", None):
                        self._drop_declaration(stack)
                else:
                    self._write_declaration(stack)
                if summary["code_sha256"] != stack.get("code_sha256"):
                    stack["code_sha256"] = summary["code_sha256"]
                    stack["code_enabled"] = False
                    warnings.append("stack %s code changed; code is disabled until reviewed again" % stack["name"])
                written = stack.get("plan_written")
                if written is not None and written.get("source") != summary["plan_source"]:
                    warnings.append("stack %s now declares another plan file; approve it again" % stack["name"])
            self._name_skills(data["stacks"])
            self._write(data)
        return warnings

    def _write(self, data):
        data = self._convert(data, self._stored)
        for stack in data["stacks"]:
            stack.pop("status", None)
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
