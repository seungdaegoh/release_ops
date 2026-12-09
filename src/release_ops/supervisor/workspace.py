"""Install Core skill masters and the single talk pointer, preserving user files."""
import hashlib
import os
import tempfile
from pathlib import Path

from release_ops.core.lock import replace_atomic
from release_ops.supervisor.skills import core_skill_root

_MARKER = "<!-- pointer made by release-ops;"
_RETIRED_ENTRY_NAMES = ("supervise",)   # earlier names of the entry skill; reserved, never installed


def initialize_workspace(ctx, tools="auto"):
    """Copy bundled skill sources to the state directory and install talk pointers.

    Existing unowned tool skills are never overwritten. Internal skills are only
    copied to the state directory and are never exposed as tool pointers.
    """
    state_skills = ctx.state_dir / "skills"
    source_root = core_skill_root()
    for source in source_root.rglob("SKILL.md"):
        relative = source.relative_to(source_root)
        _write_if_changed(state_skills / relative, source.read_bytes())

    if tools == "auto":
        selected = ["claude", "agents"]
    else:
        selected = list(tools) if isinstance(tools, (list, tuple)) else [tools]
    invalid = set(selected) - {"claude", "agents"}
    if invalid:
        raise ValueError("unsupported agent tool: %s" % sorted(invalid)[0])

    _remove_retired_entry(ctx, state_skills, selected)
    master = state_skills / "talk" / "SKILL.md"
    digest = hashlib.sha256(master.read_bytes()).hexdigest()
    installed, conflicts = [], []
    for tool in selected:
        pointer = ctx.root / ("." + tool) / "skills" / "talk" / "SKILL.md"
        if pointer.exists() and (not pointer.is_file() or _MARKER not in pointer.read_text(encoding="utf-8", errors="replace")):
            conflicts.append(str(pointer))
            continue
        relative_master = os.path.relpath(master, pointer.parent)
        body = ("---\nname: talk\ndescription: Plan, run, inspect, and recover work with Ops Core.\n---\n\n"
                "%s master: %s sha256: %s -->\n"
                "Read and follow this Core skill source, including its internal procedure references. "
                "Internal procedures are not separate agent skills.\n" % (_MARKER, relative_master, digest[:16]))
        _write_if_changed(pointer, body.encode("utf-8"))
        installed.append(str(pointer))
    return {"state_skills": str(state_skills), "master": str(master), "pointers": installed, "conflicts": conflicts}


def _write_if_changed(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_bytes() == content:
        return
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + "-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        replace_atomic(temporary, str(path))
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _remove_retired_entry(ctx, state_skills, selected):
    """Drop what Core itself installed under a retired entry name. Pointers without Core's marker are never touched."""
    for name in _RETIRED_ENTRY_NAMES:
        stale = state_skills / name
        if stale.is_dir():   # Core's own copy in the state folder
            for path in sorted(stale.rglob("*"), reverse=True):
                path.unlink() if path.is_file() else path.rmdir()
            stale.rmdir()
        for tool in selected:
            pointer = ctx.root / ("." + tool) / "skills" / name / "SKILL.md"
            if pointer.is_file() and _MARKER in pointer.read_text(encoding="utf-8", errors="replace"):
                pointer.unlink()
                try:
                    pointer.parent.rmdir()
                except OSError:
                    pass   # the folder holds something else of the user's
