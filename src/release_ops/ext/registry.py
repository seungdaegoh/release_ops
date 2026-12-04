"""Where plug-ins attach. Core only reads from it; it never imports a plug-in."""


class Registry:
    def __init__(self):
        self.usage_sources = []
        self.span_sources = []
        self.activation_checks = []
        self.watched_files = []
        self.status_sections = []
        self.hooks = {}            # event -> [callable]
        self.commands = []
        self.cycles = []           # Cycle objects: the use cases
        self.span_resolvers = []   # callables (ctx, usage_event) -> [(start, end)] or None, for events stored without spans
        self.deductions = []       # callables (ctx, work_state, start, end) -> {week_start_iso: hours}
        self.loaded = []           # (module, status, detail)
        self.warnings = []

    def add_usage_source(self, source):
        self.usage_sources.append(source)

    def add_span_source(self, source):
        self.span_sources.append(source)

    def add_activation_check(self, check):
        self.activation_checks.append(check)

    def add_watched_file(self, watched):
        self.watched_files.append(watched)

    def add_status_section(self, section):
        self.status_sections.append(section)

    def add_span_resolver(self, resolver):
        self.span_resolvers.append(resolver)

    def add_deduction(self, provider):
        self.deductions.append(provider)

    def add_cycle(self, cycle):
        """Declare a use case. A step name keeps one kind everywhere: the same name as attended in one cycle and autonomous in
        another is refused (the person-time rules would be ambiguous)."""
        kinds = {st.name: st.kind for c in self.cycles for st in c.steps}
        for st in cycle.steps:
            if kinds.get(st.name, st.kind) != st.kind:
                raise ValueError("step %r is already declared as %s" % (st.name, kinds[st.name]))
        if any(c.id == cycle.id for c in self.cycles):
            raise ValueError("cycle %r is already declared" % cycle.id)
        self.cycles.append(cycle)

    def add_command(self, command):
        self.commands.append(command)

    def on(self, event, callback):
        self.hooks.setdefault(event, []).append(callback)

    def emit(self, event, ctx, payload=None):
        """Call every hook of `event`. A failing hook is reported as a warning and never stops the caller.
        Returns how many hooks failed, so a caller whose step is *required* can decide to repeat it later."""
        failed = 0
        for callback in self.hooks.get(event, []):
            try:
                callback(event, ctx, dict(payload or {}))
            except Exception as e:  # noqa: BLE001  plug-in code must not break accounting
                failed += 1
                self.warnings.append("hook %s failed on %s: %s: %s" % (getattr(callback, "__name__", callback), event, type(e).__name__, e))
        return failed
