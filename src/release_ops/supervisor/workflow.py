"""Select internal procedures without exposing them as user-facing skills.

The agent-facing `supervise` skill interprets natural-language requests and asks
this module for the matching procedure sequence. This module does not infer an
attended/autonomous step; an attached use case must declare it in a Cycle.
"""

_ROUTES = {
    "plan": ("request-intake", "plan"),
    "run": ("run", "wrap-up-run"),
    "status": ("status",),
    "diagnose": ("diagnose-run",),
    "solve": ("diagnose-run", "solve-problem", "wrap-up-run"),
    "review-plan": ("review-plan",),
    "improve-extension": ("improve-extension-skill",),
    "attach": ("attach-stack",),
    "list-stacks": ("attach-stack",),
    "sync": ("attach-stack",),
    "detach": ("attach-stack",),
}

_RETRY_TARGETS = {
    "run": ("run", "wrap-up-run"),
    "execution": ("run", "wrap-up-run"),
    "plan": ("review-plan",),
    "problem": ("solve-problem", "wrap-up-run"),
}


def route_request(intent, retry_target=None):
    """Return internal skill names for a normalized request intent.

    `intent` is supplied by the `supervise` agent procedure, not guessed from
    runtime state. Retrying requires an explicit target so a whole cycle is
    never replayed by default.
    """
    if intent == "retry":
        if retry_target not in _RETRY_TARGETS:
            raise ValueError("retry requires target run, execution, plan, or problem")
        return _RETRY_TARGETS[retry_target]
    try:
        return _ROUTES[intent]
    except KeyError:
        raise ValueError("unknown supervise intent: %s" % intent)


def step_kind(registry, step_name):
    """Return the unique declared kind for a step, or None if no cycle declares it."""
    found = {step.kind for cycle in registry.cycles for step in cycle.steps if step.name == step_name}
    if len(found) > 1:
        raise ValueError("step %r has conflicting cycle declarations" % step_name)
    return next(iter(found)) if found else None


def present_completed_run(result, status_renderer, report_renderer):
    """Render final state before the report, after the run has already completed."""
    status_renderer(result)
    report_renderer(result)
