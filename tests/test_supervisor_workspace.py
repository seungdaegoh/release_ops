from release_ops.core.context import Context
from release_ops.supervisor.workspace import initialize_workspace


def make_ctx(root, state):
    root.mkdir(parents=True, exist_ok=True)
    return Context.create(root, environ={"RELEASE_OPS_STATE_DIR": str(state)})


def test_initialization_installs_only_talk_and_copies_internal_skills(tmp_path):
    root = tmp_path / "project"
    (root / ".claude").mkdir(parents=True)
    (root / ".agents").mkdir()
    ctx = make_ctx(root, tmp_path / "state")

    first = initialize_workspace(ctx)
    second = initialize_workspace(ctx)

    assert len(first["pointers"]) == 2
    assert first == second
    assert (ctx.state_dir / "skills" / "talk" / "SKILL.md").is_file()
    assert (ctx.state_dir / "skills" / "internal" / "retry-workflow" / "SKILL.md").is_file()
    assert len(list(root.glob(".claude/skills/*/SKILL.md"))) == 1
    assert len(list(root.glob(".agents/skills/*/SKILL.md"))) == 1


def test_initialization_does_not_overwrite_an_unowned_talk_skill(tmp_path):
    root = tmp_path / "project"
    pointer = root / ".claude" / "skills" / "talk" / "SKILL.md"
    pointer.parent.mkdir(parents=True)
    pointer.write_text("# User skill\n", encoding="utf-8")
    ctx = make_ctx(root, tmp_path / "state")

    result = initialize_workspace(ctx)

    assert result["pointers"] == [str(root / ".agents" / "skills" / "talk" / "SKILL.md")]
    assert result["conflicts"] == [str(pointer)]
    assert pointer.read_text(encoding="utf-8") == "# User skill\n"


def test_a_pointer_that_core_installed_as_supervise_is_replaced_by_talk(tmp_path):
    root = tmp_path / "project"
    old = root / ".claude" / "skills" / "supervise" / "SKILL.md"
    old.parent.mkdir(parents=True)
    old.write_text("---\nname: supervise\n---\n<!-- pointer made by release-ops; master: x sha256: y -->\n", encoding="utf-8")
    ctx = make_ctx(root, tmp_path / "state")

    result = initialize_workspace(ctx)

    assert not old.exists() and not old.parent.exists()
    assert (root / ".claude" / "skills" / "talk" / "SKILL.md").is_file()
    assert str(root / ".claude" / "skills" / "talk" / "SKILL.md") in result["pointers"]
    assert not (ctx.state_dir / "skills" / "supervise").exists()


def test_a_user_owned_supervise_skill_is_left_alone_and_talk_is_still_installed(tmp_path):
    root = tmp_path / "project"
    mine = root / ".claude" / "skills" / "supervise" / "SKILL.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("# my own supervise\n", encoding="utf-8")
    ctx = make_ctx(root, tmp_path / "state")

    result = initialize_workspace(ctx)

    assert mine.read_text(encoding="utf-8") == "# my own supervise\n"
    assert (root / ".claude" / "skills" / "talk" / "SKILL.md").is_file()
    assert result["conflicts"] == []


def test_the_name_supervise_is_never_installed_as_a_pointer(tmp_path):
    root = tmp_path / "project"
    ctx = make_ctx(root, tmp_path / "state")

    initialize_workspace(ctx)

    assert not list(root.glob(".claude/skills/supervise"))
    assert not list(root.glob(".agents/skills/supervise"))


def test_plan_show_tells_when_the_edited_copy_of_the_view_is_waiting(tmp_path, capsys):
    import json
    from release_ops import cli
    root = tmp_path / "project"
    root.mkdir()
    (root / "ops.json").write_text(json.dumps({"state_dir": str(tmp_path / "state")}), encoding="utf-8")
    assert cli.main(["--root", str(root), "plan", "show"]) == 0
    assert "edited_views" not in json.loads(capsys.readouterr().out)
    waiting = tmp_path / "state" / "plan" / "todo.edited.md"
    waiting.parent.mkdir(parents=True, exist_ok=True)
    waiting.write_text("# my change\n", encoding="utf-8")
    assert cli.main(["--root", str(root), "plan", "show"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["edited_views"] == [str(waiting)]
