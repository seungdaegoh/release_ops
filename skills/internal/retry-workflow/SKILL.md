# Internal procedure: retry-workflow

Identify whether the user wants to retry execution, revise a plan, or resume problem solving. Route to `run`, `review-plan`, or `solve-problem` respectively. Preserve earlier plans, work IDs, checkpoints, reports, and attempt history. Check for duplicate external side effects before repeating an action; defer to an attached extension's retry policy.
