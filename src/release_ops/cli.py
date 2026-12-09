"""release-ops command line: `work`, `ledger`, `ext`, `checkup` (alias `doctor`). Plug-in commands are added from the registry."""
import argparse
import json
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from release_ops.core.config import ConfigError, load_config
from release_ops.core.context import Context
from release_ops.ext.loader import load_extensions
from release_ops.ext.stacks import StackStore
from release_ops.ledger import ai_time
from release_ops.ledger import gate as gate_mod
from release_ops.ledger import ledger as led
from release_ops.ledger import usage as usage_mod
from release_ops.ledger import user_time
from release_ops.plan.owner import plan_owner
from release_ops.supervisor import commands as talk_commands
from release_ops.supervisor import status as status_mod
from release_ops.supervisor.service import prepare_gate
from release_ops.supervisor.steps import open_items_warning
from release_ops.supervisor.setup import SetupConflict, setup_workspace
from release_ops.work import record as work


def build_parser(registry=None):
    ap = argparse.ArgumentParser(prog="release-ops", description=__doc__)
    ap.add_argument("--root", type=Path, default=Path.cwd(), help="project root (default: current directory)")
    ap.add_argument("--config", help="server-owned settings overlay (default: $RELEASE_OPS_CONFIG)")
    ap.add_argument("--now", help=argparse.SUPPRESS)  # tests: a fixed timezone-aware ISO time
    top = ap.add_subparsers(dest="group", required=True)
    setup = top.add_parser("setup", help="create ops/, ops.json, todo.md, and the talk skill pointer")
    setup.add_argument("--state-dir", help="choose a different Core state directory if ops/ is already in use")
    setup.add_argument("--view", help="choose a different generated plan view path if todo.md already exists")
    setup.add_argument("--tools", choices=("auto", "claude", "agents", "none"), default="auto",
                       help="agent skill pointer to install (default: Claude Code and Agents; none disables pointers)")
    w = top.add_parser("work", help="start / pause / finish a unit of work")
    work.add_arguments(w.add_subparsers(dest="work_cmd", required=True))
    lg = top.add_parser("ledger", help="usage ledger")
    ls = lg.add_subparsers(dest="ledger_cmd", required=True)
    ls.add_parser("sync", help="roll to the current week and collect usage from the plug-ins")
    r = ls.add_parser("record", help="record one usage event (idempotent by --id)")
    r.add_argument("--id", required=True)
    r.add_argument("--hours", type=float, required=True)
    r.add_argument("--tokens", type=int, help="omitted = unknown (the token total is unchanged)")
    r.add_argument("--at")
    r.add_argument("--source", required=True)
    ls.add_parser("show", help="this week's totals")
    ls.add_parser("time", help="AI time: A (sum) and B (overlaps once) for this week and today")
    g = ls.add_parser("gate", help="may new work start? exit 0 = yes, 1 = no (with --record: records the call, exit 0)")
    src = g.add_mutually_exclusive_group(required=True)
    src.add_argument("--sample", type=int, action="append", help="tokens of a recent call (repeat)")
    src.add_argument("--module", help="kind of request: its recent calls are the samples (see the plug-ins' call history)")
    g.add_argument("--calls", type=int, default=1, help="planned number of calls")
    g.add_argument("--record", action="store_true", help="also record the call (needs --id and --hours)")
    g.add_argument("--id", help="unique id of the call, for --record (repeating it does not count twice)")
    g.add_argument("--hours", type=float, help="AI hours of the call, for --record")
    g.add_argument("--tokens", type=int, help="reported tokens of the call, for --record (omitted: the estimate)")
    t = top.add_parser("time", help="human time budget (attended steps; autonomous steps are only counted)")
    t.add_argument("time_cmd", choices=("start", "check", "stop", "call", "seal", "ack", "status", "add"))
    t.add_argument("step", nargs="?")
    t.add_argument("--mode")
    t.add_argument("--minutes", type=float)
    t.add_argument("--note")
    cy = top.add_parser("cycle", help="use cases: the built-in core cycle and those declared by plug-ins")
    cs = cy.add_subparsers(dest="cycle_cmd", required=True)
    cs.add_parser("list")
    cs.add_parser("show").add_argument("id")
    e = top.add_parser("ext", help="plug-ins")
    e.add_subparsers(dest="ext_cmd", required=True).add_parser("list")
    top.add_parser("status", help="one read-only view: budget, time, work, plan, stacks, collection, extension sections")
    top.add_parser("checkup", aliases=["doctor"], help="settings and where they came from, state folder, plug-ins, collection problems")
    talk_commands.add_arguments(top)
    if registry:
        for command in registry.commands:
            command.add_cli(top)
    return ap


def _ledger(ctx, registry, args):
    if args.ledger_cmd == "sync":
        ledger, report = usage_mod.sync(ctx, registry)
        print(json.dumps({"week_start": ledger["week_start"], "actual": ledger["actual"], "sources": report}, indent=2))
        for line in open_items_warning(ctx, registry):       # a forgotten `step end` shows here too
            print("warning: " + line, file=sys.stderr)
        return 0
    if args.ledger_cmd == "record":
        at = datetime.fromisoformat(args.at) if args.at else ctx.now
        if at.tzinfo is None or at > ctx.now:
            print("--at must be timezone-aware and not in the future", file=sys.stderr)
            return 2
        event = {"id": args.id, "tokens": args.tokens or 0, "execution_hours": args.hours, "at": at.isoformat(), "source": args.source}
        if args.tokens is None:
            event["tokens_known"] = False
        try:
            ledger = led.write_ledger(ctx, event)
        except ValueError as exc:        # the same id with other content: the first record stays, say so in one line
            print("release-ops: %s (id %s); the first record was kept" % (exc, args.id), file=sys.stderr)
            return 2
    else:
        ledger = led.write_ledger(ctx)
    if args.ledger_cmd == "time":
        t = ai_time.compute(ctx, registry, ledger)
        for name in ("week", "day"):
            w = t[name]
            print("%-4s %s  sum (A) %.4f h  wall-clock (B) %.4f h  parallel x%.2f  (%d events, %d estimated)" % (
                name, w["start"][:16], w["a"], w["b"], w["parallel"], w["events"], w["estimated"]))
        return 0
    if args.ledger_cmd == "gate":
        return _gate(ctx, registry, args)
    print(json.dumps({"week_start": ledger["week_start"], "next_reset": ledger["next_reset"], "actual": ledger["actual"],
                      "limits": ledger["limits"], "archived_weeks": len(ledger["history"])}, indent=2))
    return 0


def _gate(ctx, registry, args):
    if args.calls < 1:
        print("release-ops: --calls must be positive", file=sys.stderr)
        return 2
    if args.record and (not args.id or args.hours is None):
        print("release-ops: --record requires --id and --hours", file=sys.stderr)
        return 2
    result, ledger, values = prepare_gate(ctx, registry, args.module, args.calls, samples=args.sample)
    if args.record and args.tokens is None and not values:
        print("release-ops: no samples; --tokens is required to record", file=sys.stderr)
        return 2
    if args.record:
        try:
            gate_mod.record_usage(ctx, ledger, result, args.module or "samples", args.id, args.hours, args.tokens)
        except ValueError as e:
            print("release-ops: %s" % e, file=sys.stderr)
            return 2
    print(json.dumps(result, indent=2))
    for warning in result["warnings"]:
        print("warning: " + warning, file=sys.stderr)
    return 0 if args.record or result["allowed"] else 1


def _cycle(registry, args):
    if args.cycle_cmd == "list":
        for c in registry.cycles:
            line = "%s\t%s" % (c.id, " -> ".join("%s(%s)" % (st.name, st.kind) for st in c.steps))
            print(line + "\tbuilt-in" if c.builtin else line)
        return 0
    found = [c for c in registry.cycles if c.id == args.id]
    if not found:
        print("release-ops: no cycle %r" % args.id, file=sys.stderr)
        return 2
    c = found[0]
    print("cycle %s   handoff: %s%s" % (c.id, c.handoff or "-", "   (built into Core)" if c.builtin else ""))
    for st in c.steps:
        print("  %-24s %-11s trigger=%s" % (st.name, st.kind, st.trigger))
    return 0


def _checkup(ctx, registry):
    print("root:       %s" % ctx.root)
    print("state dir:  %s" % ctx.state_dir)
    print("time zone:  %s   reset: %s" % (ctx.config["timezone"], ctx.config["reset"]))
    print("limits:     week %s   day %s" % (ctx.config.limits(), ctx.config.limits("daily_limits")))
    for label, path in ctx.config.sources:
        print("setting layer: %-16s %s" % (label, path or ""))
        if label == "legacy settings":
            print("warning:    release_ops.json is a legacy name; move workspace settings to ops.json")
        elif label == "./config.json":
            print("warning:    config.json is a legacy workspace override; move user settings to ops.json")
    owner = plan_owner(ctx.config)
    plan = ctx.config.get("plan") or {}
    plan_file = ctx.root / ((plan.get("source") if owner else plan.get("view", "todo.md")) or "todo.md")
    print("plan file:  %s   owner: %s%s" % (plan_file, owner or "core", "" if plan_file.is_file() else "   (not found)"))
    for stack in StackStore(ctx).list():
        print("stack:      %-24s %s%s  skills %d  %s" % (stack["name"], stack["status"], "" if stack["enabled"] else " (turned off)",
                                                         len(stack["skills"]), stack["source"]))
    for name, status, detail in registry.loaded:
        print("plug-in:    %-40s %s %s" % (name, status, detail))
    if not registry.loaded:
        print("plug-ins:   none (core only)")
    # Code named in settings (`extensions`, `entry_points`) runs without an approval step. This is a fact to show, not a warning.
    unapproved = [name for name, status, detail in registry.loaded if status == "ok" and not detail.startswith("stack ")]
    print("code loaded without approval: %d%s" % (len(unapproved), "  (%s)" % ", ".join(unapproved) if unapproved else ""))
    for c in registry.cycles:
        print("cycle:      %s  %s" % (c.id, " -> ".join("%s(%s)" % (st.name, st.kind) for st in c.steps)))
    for line in open_items_warning(ctx, registry):
        print("warning:    " + line)
    for warning in registry.warnings:
        print("warning:    " + warning)
    for key in registry.unknown_config_keys(ctx.config):
        print("warning:    unknown or removed setting: " + key)
    return 0


def main(argv=None, id_factory=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    pre = argparse.ArgumentParser(add_help=False)          # settings are needed first: plug-ins may add commands
    pre.add_argument("--root", type=Path, default=Path.cwd())
    pre.add_argument("--config")
    pre.add_argument("--now")
    known, _ = pre.parse_known_args(argv)
    argv, command = work.split_exec(argv)                  # a command after `--` (work exec) is never parsed as options
    try:
        config = load_config(known.root, config_path=known.config)
        registry = load_extensions(config)
        now = datetime.fromisoformat(known.now) if known.now else None
        ctx = Context.create(known.root, config=config, now=now)
        before = len(registry.warnings)
        try:
            StackStore(ctx).restore(registry)
        except (OSError, ValueError) as e:
            registry.warnings.append("attached stacks not restored: %s" % e)
        args = build_parser(registry).parse_args(argv)
        args.command = command
    except ConfigError as e:
        print("release-ops: %s" % e, file=sys.stderr)
        return 2
    try:
        code = _dispatch(ctx, registry, args, id_factory)
    except led.ClockMovedBackwards as e:
        print("release-ops: %s (this clock reads %s; check the machine's date and time)" % (e, ctx.now.isoformat()), file=sys.stderr)
        return 2                                           # not 1: that would read as "the gate refused"
    if args.group not in ("checkup", "doctor"):          # checkup already lists every warning
        # a stack that is off, or a failed hook, must not look like success (e.g. usage that was not collected)
        for warning in registry.warnings[before:]:
            print("warning: " + warning, file=sys.stderr)
    return code


def _duration(minutes):
    if minutes is None:
        return "no limit"
    hours, rest = divmod(minutes, 60)
    parts = ["%gh" % hours] if hours else []
    if rest or not hours:
        parts.append("%gm" % rest)
    return " ".join(parts)


def _print_limits(ctx):
    """The limits in force, for information only: setup never asks for them."""
    person = user_time.deep_settings(ctx)
    day, week = ctx.config.limits("daily_limits"), ctx.config.limits()
    print("user time:  daily %s, weekly %s" % (_duration(person["daily_minutes"]), _duration(person["weekly_minutes"])))
    for label, key, show in (("tokens:", "tokens", "{:,}".format), ("AI hours:", "execution_hours", "{:g}h".format)):
        values = ["no limit" if block[key] is None else show(block[key]) for block in (day, week)]
        print("%-11s daily %s, weekly %s" % (label, values[0], values[1]))


def _dispatch(ctx, registry, args, id_factory):
    if args.group in ("stack", "skill", "plan", "step"):
        return talk_commands.run(ctx, registry, args)
    if args.group == "work":
        return work.run(ctx, registry, args, id_factory)
    if args.group == "setup":
        try:
            result = setup_workspace(args.root, ctx, tools=args.tools, state_dir=args.state_dir, view=args.view)
        except (SetupConflict, OSError, ValueError) as e:
            print("release-ops setup: %s" % e, file=sys.stderr)
            return 2
        print("workspace:  %s" % result["root"])
        print("state dir:  %s" % result["state_dir"])
        print("ops.json:   %s" % ("created" if result["config_created"] else "kept existing file"))
        if result["plan_owner"]:
            print("plan file:  owned by %s; left as it is" % result["plan_owner"])
        else:
            print("plan view:  %s (%s)" % (result["todo_path"], "created/updated" if result["todo_created"] else "kept existing file"))
        for pointer in result["skills"]["pointers"]:
            print("skill:      %s" % pointer)
        for conflict in result["skills"]["conflicts"]:
            print("warning:    kept existing skill: %s" % conflict, file=sys.stderr)
        if result["todo_conflict"]:
            print("warning:    kept existing todo.md; choose another view path to enable the generated plan", file=sys.stderr)
        _print_limits(replace(ctx, config=load_config(args.root, config_path=args.config)))
        print("next: invoke talk in your agent tool")
        return 0
    if args.group == "ledger":
        return _ledger(ctx, registry, args)
    if args.group == "time":
        if args.time_cmd in ("start", "check", "stop", "call", "seal", "add") and not args.step:
            print("release-ops: step is required", file=sys.stderr)
            return 2
        if args.time_cmd == "add" and args.minutes is None:
            print("release-ops: add requires --minutes", file=sys.stderr)
            return 2
        r = user_time.run(ctx, registry, args.time_cmd, args.step, args.mode, args.minutes, args.note)
        for line in r.out:
            print(line)
        for line in r.err:
            print(line, file=sys.stderr)
        return r.code
    if args.group == "cycle":
        return _cycle(registry, args)
    if args.group == "ext":
        for name, status, detail in registry.loaded:
            print("%s\t%s\t%s" % (name, status, detail))
        return 0
    if args.group == "status":
        shown = status_mod.build(ctx, registry)
        print(json.dumps(shown, ensure_ascii=False, indent=2))
        for warning in shown["warnings"]:
            print("warning: " + warning, file=sys.stderr)
        return 0
    if args.group in ("checkup", "doctor"):             # `doctor` is the earlier name, kept as a quiet alias
        return _checkup(ctx, registry)
    return getattr(args, "func", lambda *_: 2)(ctx, registry, args)


if __name__ == "__main__":
    sys.exit(main())
