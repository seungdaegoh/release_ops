"""`ledger record` with an id that already exists with other content: a clean one-line error, the first record kept."""
import json
import subprocess
import sys
from pathlib import Path

from tests.helpers import TZ, TempRoot

SRC = Path(__file__).resolve().parents[1] / "src"


class LedgerRecordConflictTest(TempRoot):
    def cli(self, *args):
        self.write_settings()
        return subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), "--now", "2026-11-30T09:00:00" + TZ, *args],
                              cwd=self.cwd, env={"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)

    def test_other_content_under_a_used_id_is_refused_without_a_traceback(self):
        base = ("ledger", "record", "--id", "e1", "--hours", "0.5", "--source", "dev1", "--at", "2026-11-30T08:00:00" + TZ)
        self.assertEqual(self.cli(*base, "--tokens", "5").returncode, 0)
        self.assertEqual(self.cli(*base, "--tokens", "5").returncode, 0)          # same content: counted once
        other = self.cli(*base, "--tokens", "9")
        self.assertEqual(other.returncode, 2)
        self.assertNotIn("Traceback", other.stderr)
        self.assertIn("already exists", other.stderr)
        self.assertEqual(json.loads(self.cli("ledger", "show").stdout)["actual"]["tokens"], 5)
