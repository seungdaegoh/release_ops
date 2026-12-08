import json
from pathlib import Path

from release_ops.cli import main
from release_ops.core.paths import state_dir


def test_setup_creates_design_10_1_layout_and_is_idempotent(tmp_path, capsys):
    root = tmp_path / "project"

    assert main(["--root", str(root), "setup", "--tools", "none"]) == 0
    first = capsys.readouterr()
    assert "ops.json:   created" in first.out
    assert (root / "ops.json").is_file()
    assert (root / "todo.md").is_file()
    assert "release-ops: generated plan view" in (root / "todo.md").read_text()
    assert json.loads((root / "ops" / "attached.json").read_text())["owner"] == "release-ops"
    assert (root / "ops" / "README.md").is_file()

    assert main(["--root", str(root), "setup", "--tools", "none"]) == 0
    second = capsys.readouterr()
    assert "ops.json:   kept existing file" in second.out
    assert (root / "ops.json").is_file()


def test_setup_shows_the_default_limits_without_asking(tmp_path, capsys):
    root = tmp_path / "project"

    assert main(["--root", str(root), "setup", "--tools", "none"]) == 0
    out = capsys.readouterr().out
    assert "user time:  daily 1h 30m, weekly 7h" in out
    assert "tokens:     daily no limit, weekly 100,000,000" in out
    assert "set a token limit" not in out
    config = json.loads((root / "ops.json").read_text())
    assert config["user_time"] == {"daily_minutes": 90, "weekly_minutes": 420}
    assert config["limits"]["tokens_m"] == 100 and config["daily_limits"]["tokens_m"] is None

    config["user_time"]["daily_minutes"] = None
    config["limits"]["tokens_m"] = None
    (root / "ops.json").write_text(json.dumps(config))
    assert main(["--root", str(root), "setup", "--tools", "none"]) == 0
    out = capsys.readouterr().out
    assert "user time:  daily no limit, weekly 7h" in out
    assert "tokens:     daily no limit, weekly no limit" in out


def test_setup_refuses_to_claim_existing_ops_and_preserves_everything(tmp_path, capsys):
    root = tmp_path / "project"
    state = root / "ops"
    state.mkdir(parents=True)
    user_file = state / "keep.txt"
    user_file.write_text("user data\n")

    assert main(["--root", str(root), "setup", "--tools", "none"]) == 2
    result = capsys.readouterr()
    assert "not marked as release-ops state" in result.err
    assert user_file.read_text() == "user data\n"
    assert not (root / "ops.json").exists()
    assert not (root / "todo.md").exists()


def test_setup_refuses_existing_unowned_todo_before_creating_workspace_files(tmp_path, capsys):
    root = tmp_path / "project"
    root.mkdir()
    todo = root / "todo.md"
    todo.write_text("# User plan\n")

    assert main(["--root", str(root), "setup", "--tools", "none"]) == 2
    result = capsys.readouterr()
    assert "rerun setup with --view" in result.err
    assert todo.read_text() == "# User plan\n"
    assert not (root / "ops.json").exists()
    assert not (root / "ops").exists()


def test_setup_state_dir_option_preserves_existing_ops_folder(tmp_path, capsys):
    root = tmp_path / "project"
    (root / "ops").mkdir(parents=True)
    (root / "ops" / "keep.txt").write_text("user data\n")
    alternate = root / "ops-state"

    assert main(["--root", str(root), "setup", "--state-dir", "ops-state", "--tools", "none"]) == 0
    capsys.readouterr()
    assert json.loads((root / "ops.json").read_text())["state_dir"] == "ops-state"
    assert json.loads((alternate / "attached.json").read_text())["owner"] == "release-ops"
    assert (root / "ops" / "keep.txt").read_text() == "user data\n"


def test_setup_view_option_is_persisted_and_preserves_existing_todo(tmp_path, capsys):
    root = tmp_path / "project"
    root.mkdir()
    todo = root / "todo.md"
    todo.write_text("# My existing todo\n")

    assert main(["--root", str(root), "setup", "--view", "plans/core.md", "--tools", "none"]) == 0
    capsys.readouterr()
    config = json.loads((root / "ops.json").read_text())
    assert config["plan"]["view"] == "plans/core.md"
    assert todo.read_text() == "# My existing todo\n"
    assert (root / "plans/core.md").is_file()


def test_setup_uses_cloned_ops_checkout_as_state_and_parent_as_workspace(tmp_path, capsys):
    root = tmp_path / "my_project"
    checkout = root / "ops"
    (checkout / ".git").mkdir(parents=True)
    (checkout / "src" / "release_ops").mkdir(parents=True)
    (checkout / "src" / "release_ops" / "cli.py").write_text("# core\n")
    (checkout / "pyproject.toml").write_text('[project]\nname = "release_ops"\n')
    (checkout / "README.md").write_text("# Core source README\n")

    assert main(["--root", str(root), "setup", "--state-dir", str(checkout)]) == 0
    capsys.readouterr()

    config = json.loads((root / "ops.json").read_text())
    assert config["state_dir"] == "ops"
    assert (root / "todo.md").is_file()
    attached = json.loads((checkout / "attached.json").read_text())
    assert attached["owner"] == "release-ops"
    assert attached["stacks"] == []
    assert (checkout / "skills" / "supervise" / "SKILL.md").is_file()
    internal_names = {
        "plan", "run", "status", "request-intake", "diagnose-run", "wrap-up-run",
        "solve-problem", "retry-workflow", "review-plan", "improve-extension-skill", "attach-stack",
    }
    installed_internal = {
        path.parent.name
        for path in (checkout / "skills" / "internal").glob("*/SKILL.md")
    }
    assert installed_internal == internal_names
    assert (checkout / "plan").is_dir()
    assert (checkout / "autonomy").is_dir()
    assert (checkout / "work").is_dir()
    assert (checkout / "user-time").is_dir()
    assert (checkout / "solving").is_dir()
    assert (checkout / "README.md").read_text() == "# Core source README\n"
    assert (checkout / "pyproject.toml").read_text() == '[project]\nname = "release_ops"\n'
    assert not (checkout / "ops").exists()
    assert (root / ".claude" / "skills" / "supervise" / "SKILL.md").is_file()
    assert (root / ".agents" / "skills" / "supervise" / "SKILL.md").is_file()


def test_the_stack_registry_is_local_and_a_clone_without_it_still_owns_its_state(tmp_path):
    core = Path(__file__).resolve().parents[1]
    assert "/attached.json" in (core / ".gitignore").read_text(encoding="utf-8").splitlines()

    checkout = tmp_path / "project" / "ops"
    (checkout / "work").mkdir(parents=True)          # as cloned: state folders, no registry yet
    assert state_dir(checkout.parent, environ={}) == checkout.resolve()
