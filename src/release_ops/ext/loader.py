"""Load plug-ins named in the settings (`"extensions": ["package.module", ...]`).

A plug-in that cannot be loaded is reported (registry.loaded / registry.warnings) and skipped: usage collection is
best-effort. A bad *setting* (extensions is not a list of names) stops the command: a typo must not silently drop a limit.
"""
import importlib

from release_ops.core.config import ConfigError
from release_ops.ext.api import API_VERSION
from release_ops.ext.registry import Registry


def _entry_points():
    from importlib import metadata
    found = metadata.entry_points()
    return list(found.select(group=GROUP)) if hasattr(found, "select") else list(found.get(GROUP, []))


GROUP = "release_ops.extensions"


def load_extensions(config, registry=None):
    registry = registry or Registry()
    names = config.get("extensions", [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
        raise ConfigError("extensions must be a list of module names")
    for name in names:
        try:
            module = importlib.import_module(name)
            version = getattr(module, "API_VERSION", API_VERSION)
            if version != API_VERSION:
                raise RuntimeError("needs extension API %s, core provides %s" % (version, API_VERSION))
            module.register(registry)
        except Exception as e:  # noqa: BLE001
            registry.loaded.append((name, "failed", "%s: %s" % (type(e).__name__, e)))
            registry.warnings.append("extension %s not loaded: %s: %s" % (name, type(e).__name__, e))
        else:
            registry.loaded.append((name, "ok", ""))
    if config.get("entry_points"):     # plug-ins installed as packages (entry point group release_ops.extensions)
        for ep in _entry_points():
            try:
                register = ep.load()
                register(registry)
            except Exception as e:  # noqa: BLE001
                registry.loaded.append((ep.name, "failed", "%s: %s" % (type(e).__name__, e)))
                registry.warnings.append("extension %s not loaded: %s: %s" % (ep.name, type(e).__name__, e))
            else:
                registry.loaded.append((ep.name, "ok", "entry point"))
    user_cfg = config.get("user_time")
    wait_activity = user_cfg.get("wait_activity") if isinstance(user_cfg, dict) else None
    if wait_activity:       # waiting time announced by finished works is added to the human time budget
        def add_wait_hook(event, ctx, payload):
            from release_ops.ledger import user_time
            user_time.add_wait(ctx, wait_activity, payload["wait_minutes"], payload["event_id"], "wait in %s" % payload["work_id"])
        registry.on("work.accounted", add_wait_hook)
    return registry
