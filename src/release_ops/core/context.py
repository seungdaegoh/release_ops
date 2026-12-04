"""The single object core modules and plug-ins receive: nothing computes paths, settings or the clock on its own."""
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from release_ops.core import paths, tz
from release_ops.core.config import Config, load_config


@dataclass(frozen=True)
class Context:
    root: Path
    state_dir: Path
    config: Config
    now: datetime            # timezone-aware; fixed for the whole command so results are reproducible

    @property
    def tz(self):
        return tz.zone(self.config["timezone"], self.config.get("fixed_zones"))

    def with_now(self, now):
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        return replace(self, now=now)

    @staticmethod
    def create(root, config=None, now=None, config_path=None, layers=(), cwd=None, environ=None):
        root = Path(root).resolve()
        config = config or load_config(root, config_path=config_path, layers=layers, cwd=cwd, environ=environ)
        now = now or datetime.now().astimezone()
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        return Context(root, paths.state_dir(root, config.get("state_dir"), environ), config, now)
