from release_ops.core.paths import state_dir


def test_defaults_to_ops_in_an_empty_workspace(tmp_path):
    assert state_dir(tmp_path, environ={}) == (tmp_path / "ops").resolve()


def test_preserves_existing_skill_forge_ops_and_uses_separate_state(tmp_path):
    (tmp_path / "ops").mkdir()
    assert state_dir(tmp_path, environ={}) == (tmp_path / ".release_ops").resolve()


def test_preserves_legacy_release_ops_state_until_migrated(tmp_path):
    (tmp_path / ".release_ops" / "work").mkdir(parents=True)
    (tmp_path / "ops").mkdir()
    assert state_dir(tmp_path, environ={}) == (tmp_path / ".release_ops").resolve()


def test_explicit_state_setting_wins(tmp_path):
    assert state_dir(tmp_path, setting=str(tmp_path / "custom"), environ={}) == (tmp_path / "custom").resolve()


def test_relative_state_setting_is_resolved_from_workspace_root(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert state_dir(tmp_path / "project", setting="ops", environ={}) == (tmp_path / "project" / "ops").resolve()
