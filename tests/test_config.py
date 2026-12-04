import json
import unittest

from release_ops.core.config import ConfigError, load_config, normalize_limits
from tests.helpers import TempRoot


class ConfigTest(TempRoot):
    def load(self, **kw):
        return load_config(self.root, cwd=self.cwd, environ={}, **kw)

    def test_defaults_without_any_file(self):
        c = self.load()
        self.assertEqual(c["timezone"], "UTC")
        self.assertEqual(c.limits(), {"tokens": None, "execution_hours": None})
        self.assertEqual(c.sources, [("defaults", None)])

    def test_tokens_in_millions_and_raw(self):
        self.assertEqual(normalize_limits({"tokens_m": 100})["tokens"], 100_000_000)
        self.assertEqual(normalize_limits({"tokens": 5, "tokens_m": 1})["tokens"], 1_000_000)  # tokens_m wins inside one layer
        self.assertEqual(normalize_limits({"tokens": 5})["tokens"], 5)

    def test_layer_order_and_later_raw_tokens_replace_earlier_millions(self):
        self.write_settings()
        (self.cwd / "config.json").write_text(json.dumps({"limits": {"tokens": 7}}), encoding="utf-8")
        c = self.load(layers=[("server", {"limits": {"execution_hours": 9}})])
        self.assertEqual(c.limits(), {"tokens": 7, "execution_hours": 9})
        self.assertEqual([s[0] for s in c.sources], ["defaults", "settings file", "server", "./config.json"])

    def test_lists_replace_and_null_unsets(self):
        self.settings["extensions"] = ["a", "b"]
        self.write_settings()
        (self.cwd / "config.json").write_text(json.dumps({"extensions": ["c"], "limits": {"execution_hours": None}}), encoding="utf-8")
        c = self.load()
        self.assertEqual(c["extensions"], ["c"])
        self.assertIsNone(c.limits()["execution_hours"])
        self.assertEqual(c.limits()["tokens"], 100_000_000)

    def test_only_the_current_directory_config_json_is_read(self):
        (self.root / "config.json").write_text(json.dumps({"limits": {"tokens": 1}}), encoding="utf-8")
        self.assertIsNone(self.load().limits()["tokens"])

    def test_broken_json_and_bad_numbers_stop(self):
        (self.cwd / "config.json").write_text("{oops", encoding="utf-8")
        with self.assertRaises(ConfigError):
            self.load()
        (self.cwd / "config.json").write_text(json.dumps({"limits": {"tokens": -1}}), encoding="utf-8")
        with self.assertRaises(ConfigError):
            self.load()
        (self.cwd / "config.json").write_text("[]", encoding="utf-8")
        with self.assertRaises(ConfigError):
            self.load()

    def test_explicit_missing_settings_file_stops(self):
        with self.assertRaises(ConfigError):
            load_config(self.root, config_path=self.root / "nope.json", cwd=self.cwd, environ={})


if __name__ == "__main__":
    unittest.main()
