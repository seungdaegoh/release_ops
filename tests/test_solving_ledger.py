import json
import unittest

from release_ops.extensions.solving_ledger import SolvingLedger
from release_ops.ledger.audit_ledger import LedgerError, digest
from tests.helpers import TempRoot

CRIT = {"success": "x", "regression": "y", "stop": "z", "restore": "w"}


class SolvingLedgerTest(TempRoot):
    def setUp(self):
        super().setUp()
        self.t = 0
        self.led = SolvingLedger(self.root / "ledger", self.root, clock=lambda: "2026-11-29T10:00:00+09:00")

    def add(self, typ, role, body, **kw):
        self.t += 1
        return self.led.append(typ, role, "tester", body, "P-001", at="2026-11-29T10:%02d:00+09:00" % self.t, **kw)

    def cycle(self, i, improved=False):
        base = len(self.led.events())
        self.add("comparison", "director", {"cycle": i, "candidates": [{"id": "do_nothing"}, {"id": "stop"}, {"id": "c%d" % i}]})
        self.add("decision", "director", {"cycle": i, "hypothesis": "h%d" % i, "rung": "R%d" % ((i - 1) % 5 + 1), "methodology": "m%d" % i, "selected": "c",
                                          "rejected": [], "prediction": "p", "criteria": CRIT})
        self.add("action", "target", {"decision_seq": base + 2})
        self.add("outcome", "target", {"action_seq": base + 3, "predicted": "p", "actual": "a", "gap": "g", "improved": improved})

    def test_chain_verifies_and_tampering_is_found(self):
        self.led.append("problem_opened", "director", "t", {"summary": "s"})
        self.cycle(1)
        self.assertEqual(self.led.verify(), ([], []))
        lines = self.led.path.read_text().splitlines()
        e = json.loads(lines[1]); e["body"]["cycle"] = 9
        lines[1] = json.dumps(e, sort_keys=True)
        self.led.path.write_text("\n".join(lines) + "\n")
        errors, _ = self.led.verify()
        self.assertTrue(any("hash does not match" in x for x in errors))

    def test_rules_are_enforced(self):
        with self.assertRaises(LedgerError):
            self.led.append("decision", "director", "t", {}, "P-001")                   # no problem_opened yet
        self.led.append("problem_opened", "director", "t", {"summary": "s"})
        with self.assertRaises(LedgerError):
            self.add("decision", "director", {"cycle": 1})                              # criteria / comparison missing
        with self.assertRaises(LedgerError):
            self.led.append("problem_opened", "nobody", "t", {})                        # unknown role
        self.add("closed", "director", {})
        with self.assertRaises(LedgerError):
            self.add("comparison", "director", {"cycle": 2, "candidates": []})          # closed: only a lesson may follow

    def test_gate_initial_limit_then_stop(self):
        self.led.append("problem_opened", "director", "t", {"summary": "s"})
        for i in (1, 2):
            self.cycle(i)
        self.assertTrue(self.led.gate("P-001")[0])
        self.cycle(3)
        ok, why = self.led.gate("P-001")
        self.assertFalse(ok)
        self.assertIn("differentiation", why)
        self.add("lesson", "director", {"lesson": "l", "differentiation": "different rungs and methods"})
        self.assertTrue(self.led.gate("P-001")[0])           # extended up to the maximum
        self.cycle(4); self.cycle(5)
        self.assertFalse(self.led.gate("P-001", 3, 5)[0])    # maximum reached
        self.cycle(6, improved=True)
        self.assertTrue(self.led.gate("P-001")[0])           # an improvement resets the streak

    def test_ref_hash_and_strict_verify(self):
        (self.root / "ev.txt").write_text("a")
        self.led.append("problem_opened", "director", "t", {"summary": "s"}, refs=[{"path": "ev.txt"}])
        (self.root / "ev.txt").write_text("b")
        self.assertEqual(self.led.verify()[0], [])
        self.assertEqual(len(self.led.verify()[1]), 1)
        self.assertEqual(len(self.led.verify(strict=True)[0]), 1)

    def test_render_writes_markdown_views(self):
        self.led.append("problem_opened", "director", "t", {"summary": "hello"})
        self.assertEqual(self.led.render(), ["P-001"])
        self.assertIn("hello", (self.led.dir / "INDEX.md").read_text())


class FakeArchive:
    def __init__(self, held):
        self.held = held

    def has(self, path, sha):
        return (path, sha) in self.held


class ArchiveTest(TempRoot):
    def test_missing_ref_passes_only_when_the_archive_has_the_same_content(self):
        led = SolvingLedger(self.root / "ledger", self.root, clock=lambda: "2026-11-29T10:00:00+09:00")
        (self.root / "ev.txt").write_text("a")
        led.append("problem_opened", "director", "t", {"summary": "s"}, refs=[{"path": "ev.txt"}])
        sha = led.events()[0]["refs"][0]["sha256"]
        (self.root / "ev.txt").unlink()
        self.assertEqual(len(led.verify()[0]), 1)                         # no archive: does not resolve
        led.archive = FakeArchive({("ev.txt", "other")})
        self.assertEqual(len(led.verify()[0]), 1)                         # archive holds other content
        led.archive = FakeArchive({("ev.txt", sha)})
        self.assertEqual(led.verify(), ([], []))
        self.assertEqual(led.confirmed_from_archive, {("ev.txt", sha)})

    def test_git_archive_finds_a_deleted_committed_file(self):
        import shutil
        import subprocess
        from release_ops.extensions.solving_ledger import GitArchive
        if not shutil.which("git"):
            self.skipTest("git not installed")
        run = lambda *a: subprocess.run(["git", "-C", str(self.root), *a], capture_output=True, check=True)  # noqa: E731
        run("init", "-q")
        (self.root / "ev.txt").write_text("a")
        run("add", "ev.txt")
        run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
        import hashlib
        sha = hashlib.sha256(b"a").hexdigest()
        (self.root / "ev.txt").unlink()
        arch = GitArchive(self.root)
        self.assertTrue(arch.has("ev.txt", sha))
        self.assertFalse(arch.has("ev.txt", "0" * 64))
        self.assertFalse(GitArchive(self.root / "nowhere").has("ev.txt", sha))


class CoreVocabularyTest(unittest.TestCase):
    def test_core_audit_ledger_does_not_know_the_solving_vocabulary(self):
        import release_ops.ledger.audit_ledger as core
        src = open(core.__file__, encoding="utf-8").read()
        for word in ("hypotheses", "experiment_planned", "differentiation", "rung"):
            self.assertNotIn(word, src)


if __name__ == "__main__":
    unittest.main()
