from release_ops.core.context import Context
from release_ops.supervisor.workspace import initialize_workspace


def make_ctx(root, state):
    root.mkdir(parents=True, exist_ok=True)
    return Context.create(root, environ={"RELEASE_OPS_STATE_DIR": str(state)})


def test_initialization_installs_only_supervise_and_copies_internal_skills(tmp_path):
    root = tmp_path / "project"
    (root / ".claude").mkdir(parents=True)
    (root / ".agents").mkdir()
    ctx = make_ctx(root, tmp_path / "state")

    first = initialize_workspace(ctx)
    second = initialize_workspace(ctx)

    assert len(first["pointers"]) == 2
    assert first == second
    assert (ctx.state_dir / "skills" / "supervise" / "SKILL.md").is_file()
    assert (ctx.state_dir / "skills" / "internal" / "retry-workflow" / "SKILL.md").is_file()
    assert len(list(root.glob(".claude/skills/*/SKILL.md"))) == 1
    assert len(list(root.glob(".agents/skills/*/SKILL.md"))) == 1


def test_initialization_does_not_overwrite_an_unowned_supervise_skill(tmp_path):
    root = tmp_path / "project"
    pointer = root / ".claude" / "skills" / "supervise" / "SKILL.md"
    pointer.parent.mkdir(parents=True)
    pointer.write_text("# User skill\n", encoding="utf-8")
    ctx = make_ctx(root, tmp_path / "state")

    result = initialize_workspace(ctx)

    assert result["pointers"] == [str(root / ".agents" / "skills" / "supervise" / "SKILL.md")]
    assert result["conflicts"] == [str(pointer)]
    assert pointer.read_text(encoding="utf-8") == "# User skill\n"
