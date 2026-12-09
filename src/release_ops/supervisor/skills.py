"""Access Core and attached skills without exposing them as tool pointers."""
import os
import re
from pathlib import Path


_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_SKIP = {".git", "__pycache__", "reports", "node_modules", ".venv", "venv"}


def core_skill_root():
    return Path(__file__).resolve().parent.parent / "skills"


def internal_skill_names():
    root = core_skill_root() / "internal"
    return sorted(path.parent.name for path in root.glob("*/SKILL.md") if path.is_file())


def read_internal_skill(name):
    if not _SAFE.match(name or ""):
        raise ValueError("invalid internal skill name")
    path = core_skill_root() / "internal" / name / "SKILL.md"
    if not path.is_file():
        raise KeyError("unknown internal skill: %s" % name)
    return path.read_text(encoding="utf-8")


def internal_skill_summary(name):
    """The first sentence after the title of an internal skill: what it is for."""
    for line in read_internal_skill(name).splitlines()[1:]:
        if line.strip() and not line.startswith(("#", "-", "*", "|", ">")):
            return line.strip().split(". ")[0].rstrip(".") + "."
    return ""


def list_attached_skills(registry):
    """Return attached skill metadata for supervisor selection; never creates pointers."""
    found = []
    seen = set()
    renamed = {str(Path(item["path"]).resolve()): item["name"] for stack in registry.stacks
               for item in stack.get("skills", []) if item.get("declared_name")}
    for raw_root in registry.skill_dirs:
        root = Path(raw_root)
        if not root.is_dir():
            continue
        for current, directories, filenames in os.walk(root):
            current_path = Path(current)
            depth = len(current_path.relative_to(root).parts)
            directories[:] = sorted(name for name in directories if name not in _SKIP and depth < 8)
            if "SKILL.md" not in filenames:
                continue
            path = current_path / "SKILL.md"
            if path.is_symlink():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            name = path.parent.name
            description = ""
            if text.startswith("---\n"):
                header = text.split("---\n", 2)[1]
                for line in header.splitlines():
                    if line.startswith("name:"):
                        name = line.split(":", 1)[1].strip().strip("\"'") or name
                    elif line.startswith("description:"):
                        description = line.split(":", 1)[1].strip().strip("\"'")
            name = renamed.get(str(path.resolve()), name)
            key = (name, str(path.resolve()))
            if key in seen:
                continue
            seen.add(key)
            found.append({"name": name, "description": description, "path": str(path.resolve())})
    return sorted(found, key=lambda item: (item["name"].lower(), item["path"]))
