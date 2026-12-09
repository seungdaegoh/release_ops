"""Where plug-ins attach. Core only reads from it; it never imports a plug-in."""


from release_ops.ext.api import Cycle, Step

# Core's own use case: the entry skill `talk` (a person is present) hands a plan item to `work` (the AI alone). The names are
# Core's own stage names, not a domain's. They are reserved: an extension may declare them with the same kind, never another.
BUILTIN_CYCLE = Cycle("core", [Step("talk", "attended"), Step("work", "autonomous")], handoff="plan item id", builtin=True)

CORE_SETTING_KEYS = ("limits", "daily_limits", "timezone", "reset", "user_time", "mode", "state_dir", "extensions",
                     "policy_version", "plan")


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
        self.stacks = []           # attached stack metadata; source trees are never copied into Core
        self.skill_dirs = []       # skill documents selected internally by talk, never tool pointers
        self.knowledge_dirs = []   # read-only reference directories selected by talk
        self.span_resolvers = []   # callables (ctx, usage_event) -> [(start, end)] or None, for events stored without spans
        self.deductions = []       # callables (ctx, work_state, start, end) -> {week_start_iso: hours}
        self.config_blocks = {}    # name -> defaults dict: a plug-in's own settings block (its keys are the known keys)
        self.loaded = []           # (module, status, detail)
        self.warnings = []
        self.add_cycle(BUILTIN_CYCLE)   # Core's own talk -> work cycle comes first; extensions attach on top of it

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
            raise ValueError("cycle %r is already declared%s" % (cycle.id, " (built into Core)" if cycle.id == BUILTIN_CYCLE.id else ""))
        self.cycles.append(cycle)

    def add_stack(self, stack):
        if any(item.get("name") == stack.get("name") for item in self.stacks):
            raise ValueError("stack %r is already registered" % stack.get("name"))
        self.stacks.append(dict(stack))

    def add_skill_dir(self, path):
        path = str(path)
        if path not in self.skill_dirs:
            self.skill_dirs.append(path)

    def add_knowledge(self, path):
        path = str(path)
        if path not in self.knowledge_dirs:
            self.knowledge_dirs.append(path)

    def add_config_block(self, name, defaults):
        """Declare a settings block owned by a plug-in. `block(config, name)` returns defaults overridden by the known keys only;
        `release-ops checkup` warns about any other key in that block (a typo must not pass silently)."""
        if name in CORE_SETTING_KEYS:
            raise ValueError("%r is a Core setting and cannot be declared by a plug-in" % name)
        if name in self.config_blocks:
            raise ValueError("settings block %r is already declared" % name)
        self.config_blocks[name] = dict(defaults)

    def block(self, config, name):
        values = dict(self.config_blocks[name])
        given = config.get(name) or {}
        values.update({k: v for k, v in given.items() if k in values})
        return values

    def unknown_config_keys(self, config):
        found = ["%s.%s" % (n, k) for n, d in self.config_blocks.items() for k in (config.get(n) or {}) if k not in d]
        if "enabled" in (config.get("user_time") or {}):
            found.append("user_time.enabled (removed: set daily_minutes/weekly_minutes to null for no limit)")
        return found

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
