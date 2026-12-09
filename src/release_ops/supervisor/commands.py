"""`stack`, `skill` and `plan` commands: what the talk skill calls. Output is JSON for the agent.

Exit codes: 0 done, 1 refused (an approval does not match, or a conflict the user must settle), 2 usage error.
"""
import json
import sys
from pathlib import Path

from release_ops.ext.stacks import StackStore, inspect_stack
from release_ops.plan import PlanStore
from release_ops.plan.views import ViewStore
from release_ops.plan.owner import PlanConflict, plan_owner, read_plan
from release_ops.supervisor import steps
from release_ops.supervisor.service import save_plan_item
from release_ops.supervisor.skills import internal_skill_names, internal_skill_summary, list_attached_skills, read_internal_skill


def add_arguments(top):
    stack = top.add_parser("stack", help="attach skill and code libraries").add_subparsers(dest="stack_cmd", required=True)
    p = stack.add_parser("inspect", help="read-only review summary of a folder")
    p.add_argument("source")
    p.add_argument("--name")
    p = stack.add_parser("attach", help="attach a folder; code and the plan file need their own approval")
    p.add_argument("source")
    p.add_argument("--name")
    p.add_argument("--approve-code", metavar="SHA256", help="the code digest the user reviewed (see inspect)")
    p.add_argument("--approve-plan", action="store_true", help="hand the plan file to the stack as it declares")
    stack.add_parser("list", help="attached stacks and whether their code runs")
    stack.add_parser("sync", help="read the stacks again; changed code is disabled")
    stack.add_parser("disable", help="turn a stack off without removing it").add_argument("name")
    stack.add_parser("enable", help="turn a stack on again; code still needs its approval").add_argument("name")
    p = stack.add_parser("approve", help="approve changed code or the declared plan file")
    p.add_argument("name")
    p.add_argument("--sha", help="reviewed code digest")
    p.add_argument("--plan", action="store_true")
    p = stack.add_parser("detach", help="remove a stack and restore the plan entry it changed")
    p.add_argument("name")
    p.add_argument("--keep-plan", action="store_true", help="leave a plan entry that was edited after attach")

    skill = top.add_parser("skill", help="skills of the attached stacks").add_subparsers(dest="skill_cmd", required=True)
    skill.add_parser("list")
    skill.add_parser("show").add_argument("name")
    p = skill.add_parser("internal", help="Core's own procedures: the list, or the text of one (never a tool skill)")
    p.add_argument("name", nargs="?")

    step = top.add_parser("step", help="begin, end and check one step: time rule, work record and accounting in one call").add_subparsers(dest="step_cmd", required=True)
    p = step.add_parser("begin", help="apply the time rule of the step's kind and start (or reuse) its work; prints work_id")
    p.add_argument("step")
    p.add_argument("--task", action="append", help="plan item id (repeat); the work is linked to it")
    p.add_argument("--title")
    p.add_argument("--mode")
    p = step.add_parser("end", help="finish and account the work, then stop the time (attended) or seal it (autonomous)")
    p.add_argument("step")
    p.add_argument("--outcome", choices=("completed", "failed", "abandoned"), default="completed")
    p.add_argument("--report", action="append")
    p.add_argument("--note")
    p.add_argument("--work-id", help="needed only when several works of this step are open")
    step.add_parser("check", help="list time sessions and works that are still open (read-only; exit 1 when any)")

    plan = top.add_parser("plan", help="the plan and who owns its file").add_subparsers(dest="plan_cmd", required=True)
    plan.add_parser("show")
    views = plan.add_parser("view", help="views of a second reviewer, kept apart from the plan items (any plan owner)").add_subparsers(dest="view_cmd", required=True)
    p = views.add_parser("add", help="append one view; the summary is stored as given")
    p.add_argument("--item", required=True, help="the plan's own id string for the item")
    p.add_argument("--source", required=True, help="who reviewed: the extension or stack name")
    p.add_argument("--skill", required=True, help="the skill that reviewed")
    p.add_argument("--summary", required=True)
    p.add_argument("--differs", action="store_true", help="the view differs from Core's own")
    views.add_parser("list").add_argument("--item")
    p = plan.add_parser("upsert", help="save one plan item (JSON); only while Core owns the plan file")
    p.add_argument("--item", help="JSON object; default: standard input")


def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _brief(stack):
    """The review summary without long file lists."""
    out = {k: v for k, v in stack.items() if k not in ("knowledge", "skills", "plan_previous", "plan_written")}
    out["skills"] = [item["name"] for item in stack["skills"]]
    out["knowledge_files"] = len(stack.get("knowledge", []))
    return out


def _stack(ctx, registry, args):
    store = StackStore(ctx)
    if args.stack_cmd == "inspect":
        summary = _brief(inspect_stack(ctx, args.source, args.name))
        summary["current_plan"] = read_plan(ctx.root)
        _print(summary)
        return 0
    if args.stack_cmd == "attach":
        summary = inspect_stack(ctx, args.source, args.name)
        if args.approve_code and args.approve_code != summary["code_sha256"]:
            print("release-ops: the approved code digest does not match the current stack; inspect it again", file=sys.stderr)
            return 1
        stack = store.attach(args.source, name=args.name, approve_code=bool(args.approve_code), approve_plan=args.approve_plan)
        out = _brief(stack)
        out["pending"] = [text for text, waiting in (
            ("code approval", stack["code_files"] and not stack["code_enabled"]),
            ("plan file approval", stack["plan_source"] and stack.get("plan_written") is None)) if waiting]
        out["plan"] = read_plan(ctx.root)
        _print(out)
        return 0
    if args.stack_cmd == "list":
        rows = []
        for stack in store.list():
            reason = store.code_block_reason(stack) if stack["status"] == "ok" and stack.get("code_files") else None
            declaration = store.declaration_path(stack["name"])
            rows.append({"name": stack["name"], "source": stack["source"], "status": stack["status"], "enabled": stack["enabled"],
                         "declaration": str(declaration) if declaration.is_file() else None, "code_sha256": stack.get("code_sha256"),
                         "skills": len(stack["skills"]), "code": None if not stack.get("code_files") else (reason or "enabled"),
                         "plan_owner": plan_owner(ctx.config) == stack["name"]})
        _print({"stacks": rows, "loaded": [list(item) for item in registry.loaded]})
        return 0
    if args.stack_cmd in ("disable", "enable"):
        stack = store.set_enabled(args.name, args.stack_cmd == "enable")
        current = store.get(args.name)
        _print({"name": stack["name"], "enabled": stack["enabled"], "plan_owner": plan_owner(ctx.config) == stack["name"],
                "code": (store.code_block_reason(current) or "enabled") if current.get("code_files") else None})
        return 0
    if args.stack_cmd == "sync":
        _print({"warnings": store.sync()})
        return 0
    if args.stack_cmd == "approve":
        if not args.sha and not args.plan:
            print("release-ops: approve needs --sha or --plan", file=sys.stderr)
            return 2
        if args.sha:
            store.approve_code(args.name, args.sha)
        if args.plan:
            store.approve_plan(args.name)
        _print({"name": args.name, "plan": read_plan(ctx.root), "code": store.code_block_reason(store.get(args.name)) or "enabled"})
        return 0
    kept = store.detach(args.name, keep_plan=args.keep_plan)
    _print({"detached": args.name, "plan": read_plan(ctx.root), "kept_declaration": kept})
    return 0


def _internal_skill(args):
    if not args.name:
        _print({"internal_skills": [{"name": name, "summary": internal_skill_summary(name)} for name in internal_skill_names()]})
        return 0
    try:
        sys.stdout.write(read_internal_skill(args.name))
    except (KeyError, ValueError) as exc:
        print("release-ops: %s" % (exc.args[0] if isinstance(exc, KeyError) else exc), file=sys.stderr)
        return 1
    return 0


def _skill(ctx, registry, args):
    if args.skill_cmd == "internal":
        return _internal_skill(args)
    skills = list_attached_skills(registry)
    libraries = {item["name"]: item["source"] for item in registry.stacks}
    for item in skills:
        item["stack"] = next((name for name, source in libraries.items()
                              if Path(item["path"]).is_relative_to(Path(source).resolve())), None)
        item["library_root"] = libraries.get(item["stack"])
    if args.skill_cmd == "list":
        _print({"workspace_root": str(ctx.root), "skills": skills})
        return 0
    found = [item for item in skills if item["name"] == args.name]
    if len(found) != 1:
        print("release-ops: %s skill named %r" % ("no" if not found else "more than one", args.name), file=sys.stderr)
        return 1
    _print(dict(found[0], workspace_root=str(ctx.root)))
    return 0


def _plan_view(ctx, args):
    store = ViewStore(ctx)
    if args.view_cmd == "list":
        _print({"views": store.list(args.item)})
        return 0
    saved = store.add({"item_id": args.item, "source": args.source, "skill": args.skill, "summary": args.summary,
                       "differs_from_core": args.differs}, ctx.now)
    _print({"view": saved})
    return 0


def _plan(ctx, args):
    if args.plan_cmd == "view":
        return _plan_view(ctx, args)
    owner = plan_owner(ctx.config)
    if args.plan_cmd == "show":
        if owner:
            _print({"owner": owner, "source": str(ctx.root / (ctx.config["plan"].get("source") or "")), "core_may_write": False})
        else:
            shown = {"owner": "core", "core_may_write": True, "items": PlanStore(ctx).list()}
            # A person edited the generated view: the edit was kept aside. Say so until it has been taken into the plan.
            edited = sorted(str(path) for path in (ctx.state_dir / "plan").glob("todo.edited*.md"))
            if edited:
                shown["edited_views"] = edited
            _print(shown)
        return 0
    try:
        item = json.loads(args.item if args.item is not None else sys.stdin.read())
    except ValueError as exc:
        print("release-ops: the item is not valid JSON: %s" % exc, file=sys.stderr)
        return 2
    saved, view = save_plan_item(ctx, item)
    _print({"item": saved, "view": view})
    return 0


def _step(ctx, registry, args):
    if args.step_cmd == "begin":
        return steps.begin(ctx, registry, args.step, tasks=args.task, title=args.title, mode=args.mode)
    if args.step_cmd == "end":
        return steps.end(ctx, registry, args.step, outcome=args.outcome, reports=args.report, note=args.note, work_id=args.work_id)
    return steps.check(ctx, registry)


def run(ctx, registry, args):
    try:
        if args.group == "stack":
            return _stack(ctx, registry, args)
        if args.group == "skill":
            return _skill(ctx, registry, args)
        if args.group == "step":
            return _step(ctx, registry, args)
        return _plan(ctx, args)
    except PlanConflict as exc:
        print("release-ops: %s" % exc, file=sys.stderr)
        return 1
    except (KeyError, ValueError, OSError) as exc:
        print("release-ops: %s" % (exc.args[0] if isinstance(exc, KeyError) else exc), file=sys.stderr)
        return 2
