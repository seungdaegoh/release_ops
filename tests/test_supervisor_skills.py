from release_ops.ext.registry import Registry
from release_ops.ext.stacks import StackStore
from pathlib import Path

from release_ops.supervisor.skills import core_skill_root, internal_skill_names, list_attached_skills, read_internal_skill
from release_ops.core.context import Context


def test_core_provides_all_internal_procedures_but_only_one_user_entry():
    names = internal_skill_names()
    assert names == sorted([
        "plan", "run", "status", "request-intake", "diagnose-run", "wrap-up-run",
        "solve-problem", "retry-workflow", "review-plan", "improve-extension-skill", "attach-stack",
    ])
    assert "only user-facing Ops Core skill" in (core_skill_root() / "supervise" / "SKILL.md").read_text(encoding="utf-8")
    assert "retry" in read_internal_skill("retry-workflow").lower()


def test_attached_skills_are_indexed_internally_without_tool_pointers(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    ctx = Context.create(root, environ={"RELEASE_OPS_STATE_DIR": str(tmp_path / "state")})
    stack = root / "lib"
    skill = stack / "skills" / "review"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: review\ndescription: Review work\n---\n# Review\n", encoding="utf-8")
    registry = Registry()
    StackStore(ctx).attach(stack, registry=registry)

    skills = list_attached_skills(registry)
    assert skills == [{"name": "review", "description": "Review work", "path": str(skill.joinpath("SKILL.md").resolve())}]
    assert not (root / ".claude" / "skills" / "review").exists()
    assert not (root / ".agents" / "skills" / "review").exists()
