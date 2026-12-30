"""Regression tests for restoring independent version labels and concurrent names."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import version_manager as vm


class RollbackBoundaries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.skill = self.base / "example"
        self.skill.mkdir()
        self.memory = self.skill / "memory.md"
        self.versions = self.skill / "versions"
        self.write_live("v1", "original")
        clock = patch.object(vm, "datetime")
        clock.start().now.return_value = datetime(2026, 1, 1, 12)
        self.addCleanup(clock.stop)
        output = redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def write_live(self, version, text):
        (self.skill / "meta.json").write_text(
            json.dumps({"version": version}), encoding="utf-8"
        )
        self.memory.write_text(text, encoding="utf-8")

    def save(self):
        return vm.backup(self.base, "example")

    def restore(self, version):
        vm.rollback(self.base, "example", version)
        return self.memory.read_text(encoding="utf-8")

    def test_underscore_label_is_independent(self):
        self.save()
        self.write_live("v1_beta", "preview")
        self.save()
        self.write_live("v2", "current")
        self.assertEqual(self.restore("v1"), "original")
        self.assertEqual(self.restore("v1_beta"), "preview")

    def test_same_second_rollback_preserves_both_snapshots(self):
        target = self.save()
        self.memory.write_text("edited", encoding="utf-8")
        self.assertEqual(self.restore(target), "original")
        self.assertEqual(len(list(self.versions.iterdir())), 2)
        self.assertEqual(self.restore("v1"), "edited")
        self.assertEqual(self.restore(target), "original")

    def test_latest_of_many_same_second_backups_and_explicit_suffix(self):
        names = []
        for index in range(12):
            self.write_live("v1", str(index))
            names.append(self.save())
        self.assertEqual(len(set(names)), 12)
        self.write_live("v2", "current")
        self.assertEqual(self.restore("v1"), "11")
        self.assertEqual(self.restore(names[1]), "1")

    def test_label_with_regex_metacharacters(self):
        self.write_live("v1.0+release", "stable")
        self.save()
        self.write_live("v1X00release", "different")
        self.save()
        self.write_live("v2", "current")
        self.assertEqual(self.restore("v1.0+release"), "stable")


if __name__ == "__main__":
    unittest.main()
