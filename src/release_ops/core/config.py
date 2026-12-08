"""One configuration loader for every module and plug-in (standard library only).

Layers, later ones win, merged key by key (dicts merge, lists are replaced as a whole, `null` = unset, not unlimited):
  1. built-in DEFAULTS
  2. legacy workspace `release_ops.json`
  3. legacy `config.json` in the current directory
  4. workspace `ops.json` (the user's settings)
  5. injected layers and `--config` / $RELEASE_OPS_CONFIG (server-owned settings win)

Token limits can be written in millions (`tokens_m: 100`) or raw (`tokens: 100000000`); inside one layer `tokens_m` wins.
Each layer is normalized to raw tokens *before* merging, so a later `tokens` correctly replaces an earlier `tokens_m`.
A broken JSON file or an invalid number raises ConfigError instead of being ignored, so a typo cannot loosen a limit.
"""
import copy
import json
import math
import os
from pathlib import Path

MILLION = 1_000_000
LIMIT_BLOCKS = ("limits", "daily_limits")      # weekly and daily budgets
LIMIT_KEYS = ("tokens", "execution_hours")

DEFAULTS = {
    "timezone": "UTC",
    "policy_version": "default",
    "mode": "autonomous",
    "limits": {"tokens": 100 * MILLION, "execution_hours": None},
    "daily_limits": {"tokens": None, "execution_hours": None},
    "reset": {"day": "Monday", "time": "00:00"},
    "fixed_zones": {},
    "state_dir": None,
    "extensions": [],
    "entry_points": False,       # true: also load plug-ins installed with an entry point in group release_ops.extensions
    "user_time": {},
}


class ConfigError(ValueError):
    pass


def _number(value, name):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ConfigError("%s must be a non-negative number or null, got %r" % (name, value))
    return value


def normalize_limits(limits):
    """A copy of `limits` with `tokens_m` (millions) replaced by raw `tokens`; only keys that are present are returned."""
    if limits is None:
        return {}
    if not isinstance(limits, dict):
        raise ConfigError("limits must be a JSON object")
    out = {k: v for k, v in limits.items() if k != "tokens_m"}
    if "tokens_m" in limits:
        m = _number(limits["tokens_m"], "limits.tokens_m")
        out["tokens"] = None if m is None else int(round(m * MILLION))
    elif "tokens" in limits:
        out["tokens"] = _number(limits["tokens"], "limits.tokens")
    if "execution_hours" in limits:
        out["execution_hours"] = _number(limits["execution_hours"], "limits.execution_hours")
    return out


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _normalized(layer):
    layer = dict(layer)
    for block in LIMIT_BLOCKS:
        if block in layer:
            layer[block] = normalize_limits(layer[block])
    return layer


def read_json_object(path):
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ConfigError("%s is not valid JSON: %s" % (path, e))
    if not isinstance(data, dict):
        raise ConfigError("%s must be a JSON object" % path)
    return data


class Config:
    """The merged settings plus where each layer came from (`sources`: list of (label, path or None))."""

    def __init__(self, data, sources):
        self.data = data
        self.sources = sources

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)

    def limits(self, block="limits"):
        return {k: self.data.get(block, {}).get(k) for k in LIMIT_KEYS}


def load_config(root, config_path=None, layers=(), cwd=None, environ=None):
    """Load user settings first and server-injected settings last.

    `layers` are trusted injected layers. `config_path` and RELEASE_OPS_CONFIG
    are also trusted server-owned overlays and therefore cannot be overridden
    by a workspace file.
    """
    environ = os.environ if environ is None else environ
    data = copy.deepcopy(DEFAULTS)
    sources = [("defaults", None)]
    root = Path(root)
    legacy = root / "release_ops.json"
    modern = root / "ops.json"
    if legacy.is_file():
        data = deep_merge(data, _normalized(read_json_object(legacy)))
        sources.append(("legacy settings", legacy.resolve()))
    local = Path(cwd if cwd is not None else Path.cwd()) / "config.json"
    if local.is_file():
        data = deep_merge(data, _normalized(read_json_object(local)))
        sources.append(("./config.json", local.resolve()))
    if modern.is_file():
        data = deep_merge(data, _normalized(read_json_object(modern)))
        sources.append(("ops.json", modern.resolve()))
    for label, layer in layers:
        data = deep_merge(data, _normalized(layer))
        sources.append((label, None))
    chosen = config_path or environ.get("RELEASE_OPS_CONFIG")
    if chosen:
        server_path = Path(chosen)
        if not server_path.is_file():
            raise ConfigError("settings file not found: %s" % server_path)
        if not any(path == server_path.resolve() for _, path in sources if path):
            data = deep_merge(data, _normalized(read_json_object(server_path)))
            sources.append(("server settings", server_path.resolve()))
    data["limits"] = normalize_limits(data.get("limits"))
    data["daily_limits"] = normalize_limits(data.get("daily_limits"))
    return Config(data, sources)
