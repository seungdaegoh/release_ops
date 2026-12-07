from release_ops.core.context import Context
from release_ops.ext.registry import Registry
from release_ops.ext.stacks import StackStore, inspect_stack


def make_ctx(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    return Context.create(root, environ={"RELEASE_OPS_STATE_DIR": str(tmp_path / "state")})


def make_stack(root):
    stack = root / "libs" / "example"
    (stack / "skills" / "review").mkdir(parents=True)
    (stack / "skills" / "review" / "SKILL.md").write_text("# Review\n", encoding="utf-8")
    (stack / "docs" / "wiki").mkdir(parents=True)
    (stack / "docs" / "wiki" / "guide.md").write_text("Reference\n", encoding="utf-8")
    (stack / "adapter.py").write_text("VALUE = 1\n", encoding="utf-8")
    (stack / "ops" / "reports").mkdir(parents=True)
    (stack / "ops" / "reports" / "generated.py").write_text("ignored = True\n", encoding="utf-8")
    return stack


def test_inspection_skips_generated_reports_and_finds_skills(tmp_path):
    ctx = make_ctx(tmp_path)
    source = make_stack(ctx.root)
    summary = inspect_stack(ctx, source)
    assert summary["name"] == "example"
    assert [skill["name"] for skill in summary["skills"]] == ["review"]
    assert len(summary["knowledge"]) == 1
    assert summary["code_files"] == 1
    assert summary["outside_root"] is False


def test_attach_requires_explicit_approval_for_code_and_keeps_skills_internal(tmp_path):
    ctx = make_ctx(tmp_path)
    source = make_stack(ctx.root)
    store = StackStore(ctx)
    registry = Registry()
    attached = store.attach(source, registry=registry)
    assert attached["code_enabled"] is False
    assert attached["approved_code_sha256"] is None
    assert len(registry.skill_dirs) == 1
    assert registry.stacks[0]["name"] == "example"
    assert not (ctx.root / ".claude" / "skills" / "review").exists()


def test_changed_code_is_disabled_until_new_approval(tmp_path):
    ctx = make_ctx(tmp_path)
    source = make_stack(ctx.root)
    store = StackStore(ctx)
    approved = store.attach(source, approve_code=True)
    assert approved["code_enabled"] is True
    (source / "adapter.py").write_text("VALUE = 2\n", encoding="utf-8")
    warnings = store.sync()
    current = store.list()[0]
    assert len(warnings) == 1
    assert current["code_enabled"] is False
    assert current["approved_code_sha256"] != current["code_sha256"]
    digest = inspect_stack(ctx, source)["code_sha256"]
    reapproved = store.approve_code("example", digest)
    assert reapproved["code_enabled"] is True
    assert reapproved["approved_code_sha256"] == digest


def test_detach_only_removes_registry_entry(tmp_path):
    ctx = make_ctx(tmp_path)
    source = make_stack(ctx.root)
    store = StackStore(ctx)
    store.attach(source)
    store.detach("example")
    assert store.list() == []
    assert source.is_dir()


def test_stack_registry_uses_state_root_and_reads_earlier_development_location(tmp_path):
    ctx = make_ctx(tmp_path)
    current = ctx.state_dir / "attached.json"
    current.parent.mkdir(parents=True)
    current.write_text('{"owner":"release-ops","schema_version":1,"stacks":[]}\n')
    legacy = ctx.state_dir / "stacks" / "attached.json"
    legacy.parent.mkdir(parents=True)
    legacy.write_text('{"owner":"release-ops","schema_version":1,"stacks":[{"name":"old-stack"}]}\n')

    store = StackStore(ctx)
    assert [item["name"] for item in store.list()] == ["old-stack"]
