import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from release_ops.core.config import load_config
from release_ops.core.context import Context
from release_ops.ext.registry import Registry

TZ = "+09:00"
# A weekly reset on Sunday 06:00 in a fixed-offset zone: the same shape as a non-default deployment.
SETTINGS = {"timezone": "Asia/Seoul", "policy_version": "t1", "reset": {"day": "Sunday", "time": "06:00"},
            "limits": {"tokens_m": 100, "execution_hours": 50}}


def at(text):
    return datetime.fromisoformat(text)


class TempRoot(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.cwd = self.root / "cwd"          # no config.json here unless a test writes one
        self.cwd.mkdir()
        self.settings = dict(SETTINGS)

    def write_settings(self, data=None):
        (self.root / "release_ops.json").write_text(json.dumps(data or self.settings), encoding="utf-8")

    def ctx(self, now="2026-11-29T10:00:00" + TZ, layers=()):
        self.write_settings()
        config = load_config(self.root, layers=layers, cwd=self.cwd, environ={})
        return Context.create(self.root, config=config, now=at(now), environ={})

    def registry(self):
        return Registry()
