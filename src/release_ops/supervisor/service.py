"""Internal Core lifecycle calls used by the agent-facing talk procedure."""
from release_ops.ledger import gate, usage, user_time
from release_ops.plan import PlanStore, sync_view
from release_ops.plan.owner import PlanConflict, plan_owner
from release_ops.supervisor.workflow import step_kind


def begin_step(ctx, registry, name):
    """Apply the declared time rule; fail closed when a requested step is undeclared."""
    kind = step_kind(registry, name)
    if kind is None:
        raise ValueError("step %r is not declared by an attached cycle" % name)
    command = "start" if kind == "attended" else "call"
    return user_time.run(ctx, registry, command, name)    # user_time.run emits step.counted, once


def finish_step(ctx, registry, name):
    """Stop an attended time session or seal an autonomous step after its work ends."""
    kind = step_kind(registry, name)
    if kind is None:
        raise ValueError("step %r is not declared by an attached cycle" % name)
    command = "stop" if kind == "attended" else "seal"
    return user_time.run(ctx, registry, command, name)


def prepare_gate(ctx, registry, module, calls=1, samples=None):
    """The one budget-gate evaluation, shared by `ledger gate` and `gate_ai_call`: collect product usage, take the samples
    (given, or the recent calls of `module`), and evaluate. Returns (result, ledger, values)."""
    ledger, collection = usage.sync(ctx, registry)
    basis, found = None, []
    if samples:
        values = list(samples)
    else:
        values, basis, found = gate.collect_samples(ctx, registry, module, ledger)
    result = gate.evaluate(ctx, values, calls=calls, collection=collection, ledger=ledger, registry=registry, basis=basis, warnings=found)
    return result, ledger, values


def gate_ai_call(ctx, registry, module, calls=1):
    """Collect product usage, evaluate the Core budget gate, and return its evidence.

    The agent must not make the model call when `result['allowed']` is false.
    UsageSource collection is automatic and no manual token entry is involved. `release-ops ledger gate` runs the same code.
    """
    return prepare_gate(ctx, registry, module, calls)[0]


def save_plan_item(ctx, item):
    """Persist a plan revision and refresh its generated read-only view."""
    owner = plan_owner(ctx.config)
    if owner:
        raise PlanConflict("the plan file belongs to %r; update it by that stack's rules" % owner)
    store = PlanStore(ctx)
    saved = store.upsert(item, ctx.now)
    view = sync_view(ctx, store.list())
    return saved, view
