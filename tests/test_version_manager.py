#!/usr/bin/env python3
"""Offline tests for tools/version_manager.py."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import version_manager  # noqa: E402


CORE_FILES = ("memory.md", "persona.md", "SKILL.md", "meta.json")


class VersionManagerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base_dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def _call(self, fn, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        exit_code = None
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                result = fn(*args)
            except SystemExit as exc:
                exit_code = exc.code if exc.code is not None else 0
                result = None
        return exit_code, stdout.getvalue(), stderr.getvalue(), result

    def _write_skill(self, slug, version="v9", marker="current"):
        skill = Path(self.base_dir) / slug
        skill.mkdir(parents=True, exist_ok=True)
        self._write_snapshot(skill, version, marker)
        return skill

    def _write_snapshot(self, directory, version, marker):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "memory.md").write_text(f"memory:{marker}\n", encoding="utf-8")
        (directory / "persona.md").write_text(f"persona:{marker}\n", encoding="utf-8")
        (directory / "SKILL.md").write_text(f"skill:{marker}\n", encoding="utf-8")
        meta = {"version": version, "marker": marker}
        (directory / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )

    def _write_version(self, skill, name, marker, version=None):
        if version is None:
            version = name.split("_", 1)[0]
        self._write_snapshot(Path(skill) / "versions" / name, version, marker)

    def _assert_restored(self, skill, marker):
        self.assertEqual((skill / "memory.md").read_text(encoding="utf-8"), f"memory:{marker}\n")
        self.assertEqual((skill / "persona.md").read_text(encoding="utf-8"), f"persona:{marker}\n")
        self.assertEqual((skill / "SKILL.md").read_text(encoding="utf-8"), f"skill:{marker}\n")
        meta = json.loads((skill / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["marker"], marker)

    def _assert_clean_error(self, exit_code, stdout, stderr):
        combined = stdout + stderr
        self.assertEqual(exit_code, 1)
        self.assertIn("找不到版本", combined)
        self.assertNotIn("Traceback", combined)
        self.assertNotIn("FileNotFoundError", combined)
        self.assertNotIn("NotADirectoryError", combined)

    def test_rollback_v1_does_not_match_v10_or_v11(self):
        skill = self._write_skill("xiaoming", version="v12", marker="current")
        self._write_version(skill, "v10_20260102_000000", "from-v10")
        self._write_version(skill, "v11_20260102_000001", "from-v11")
        self._write_version(skill, "v1_20260101_000000", "from-v1")

        exit_code, stdout, stderr, _ = self._call(
            version_manager.rollback, self.base_dir, "xiaoming", "v1"
        )

        self.assertIsNone(exit_code, stderr)
        self.assertIn("已回滚到版本 v1", stdout)
        self._assert_restored(skill, "from-v1")
        self.assertNotIn("from-v10", (skill / "memory.md").read_text(encoding="utf-8"))
        self.assertNotIn("from-v11", (skill / "memory.md").read_text(encoding="utf-8"))

    def test_rollback_selects_newest_backup_of_same_version(self):
        skill = self._write_skill("xiaoming", version="v3", marker="current")
        self._write_version(skill, "v1_20260101_000000", "v1-older")
        self._write_version(skill, "v1_20260103_120000", "v1-newer")
        self._write_version(skill, "v10_20260102_000000", "from-v10")

        exit_code, stdout, stderr, _ = self._call(
            version_manager.rollback, self.base_dir, "xiaoming", "v1"
        )

        self.assertIsNone(exit_code, stderr)
        self.assertIn("已回滚到版本 v1", stdout)
        self._assert_restored(skill, "v1-newer")

    def test_rollback_exact_directory_name(self):
        skill = self._write_skill("xiaoming", version="v3", marker="current")
        self._write_version(skill, "v1_20260101_000000", "exact-older")
        self._write_version(skill, "v1_20260103_120000", "exact-newer")

        exit_code, stdout, stderr, _ = self._call(
            version_manager.rollback, self.base_dir, "xiaoming", "v1_20260101_000000"
        )

        self.assertIsNone(exit_code, stderr)
        self.assertIn("已回滚到版本 v1_20260101_000000", stdout)
        self._assert_restored(skill, "exact-older")

    def test_rollback_exact_directory_without_timestamp(self):
        skill = self._write_skill("xiaoming", version="v3", marker="current")
        self._write_version(skill, "v1", "plain-v1", version="v1")
        self._write_version(skill, "v10_20260102_000000", "from-v10")

        exit_code, stdout, stderr, _ = self._call(
            version_manager.rollback, self.base_dir, "xiaoming", "v1"
        )

        self.assertIsNone(exit_code, stderr)
        self._assert_restored(skill, "plain-v1")

    def test_rollback_missing_slug_prints_clean_error(self):
        exit_code, stdout, stderr, _ = self._call(
            version_manager.rollback, self.base_dir, "missing-person", "v1"
        )

        self._assert_clean_error(exit_code, stdout, stderr)
        self.assertIn("尚未创建任何历史版本", stderr)
        self.assertIn("v1", stderr)

    def test_rollback_missing_versions_dir_prints_clean_error(self):
        self._write_skill("xiaoming", version="v1", marker="current")

        exit_code, stdout, stderr, _ = self._call(
            version_manager.rollback, self.base_dir, "xiaoming", "v1"
        )

        self._assert_clean_error(exit_code, stdout, stderr)
        self.assertIn("尚未创建任何历史版本", stderr)
        self.assertFalse((Path(self.base_dir) / "xiaoming" / "versions").exists())

    def test_rollback_versions_path_is_file_prints_clean_error(self):
        skill = self._write_skill("xiaoming", version="v1", marker="current")
        (skill / "versions").write_text("not a directory", encoding="utf-8")

        exit_code, stdout, stderr, _ = self._call(
            version_manager.rollback, self.base_dir, "xiaoming", "v1"
        )

        self._assert_clean_error(exit_code, stdout, stderr)
        self.assertIn("尚未创建任何历史版本", stderr)

    def test_cli_rollback_missing_slug_exits_nonzero(self):
        argv = [
            "version_manager.py",
            "--action", "rollback",
            "--slug", "missing-person",
            "--base-dir", self.base_dir,
            "--version", "v1",
        ]
        stdout, stderr = io.StringIO(), io.StringIO()
        old_argv = sys.argv
        sys.argv = argv
        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as ctx:
                    version_manager.main()
        finally:
            sys.argv = old_argv

        self.assertEqual(ctx.exception.code, 1)
        combined = stdout.getvalue() + stderr.getvalue()
        self.assertIn("找不到版本", combined)
        self.assertIn("尚未创建任何历史版本", combined)
        self.assertNotIn("Traceback", combined)
        self.assertNotIn("FileNotFoundError", combined)

    def test_rollback_unknown_version_keeps_not_found_message(self):
        skill = self._write_skill("xiaoming", version="v3", marker="current")
        self._write_version(skill, "v1_20260101_000000", "from-v1")

        exit_code, stdout, stderr, _ = self._call(
            version_manager.rollback, self.base_dir, "xiaoming", "v2"
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("错误：找不到版本 v2", stderr)
        self.assertNotIn("尚未创建任何历史版本", stderr + stdout)
        self.assertIn("v1_20260101_000000", stdout)
        self.assertNotIn("Traceback", stderr + stdout)
        self._assert_restored(skill, "current")

    def test_backup_copies_core_files_and_names_snapshot(self):
        skill = self._write_skill("xiaoming", version="v2", marker="live")

        exit_code, stdout, stderr, backup_name = self._call(
            version_manager.backup, self.base_dir, "xiaoming"
        )

        self.assertIsNone(exit_code, stderr)
        self.assertIsNotNone(backup_name)
        self.assertTrue(backup_name.startswith("v2_"), backup_name)
        self.assertIn(f"已备份版本 {backup_name}", stdout)
        backup_dir = skill / "versions" / backup_name
        self.assertTrue(backup_dir.is_dir())
        for fname in CORE_FILES:
            self.assertEqual(
                (backup_dir / fname).read_text(encoding="utf-8"),
                (skill / fname).read_text(encoding="utf-8"),
                fname,
            )

    def test_backup_missing_meta_exits_cleanly(self):
        skill = Path(self.base_dir) / "xiaoming"
        skill.mkdir()
        (skill / "memory.md").write_text("memory only\n", encoding="utf-8")

        exit_code, stdout, stderr, result = self._call(
            version_manager.backup, self.base_dir, "xiaoming"
        )

        self.assertEqual(exit_code, 1)
        self.assertIsNone(result)
        self.assertIn("meta.json 不存在", stderr)
        self.assertNotIn("Traceback", stderr + stdout)
        self.assertFalse((skill / "versions").exists())

    def test_list_missing_or_empty_versions(self):
        exit_code, stdout, stderr, _ = self._call(
            version_manager.list_versions, self.base_dir, "nobody"
        )
        self.assertIsNone(exit_code, stderr)
        self.assertIn("没有历史版本。", stdout)

        self._write_skill("xiaoming", version="v1", marker="live")
        exit_code, stdout, stderr, _ = self._call(
            version_manager.list_versions, self.base_dir, "xiaoming"
        )
        self.assertIsNone(exit_code, stderr)
        self.assertIn("没有历史版本。", stdout)

        skill = Path(self.base_dir) / "xiaoming"
        (skill / "versions").mkdir()
        exit_code, stdout, stderr, _ = self._call(
            version_manager.list_versions, self.base_dir, "xiaoming"
        )
        self.assertIsNone(exit_code, stderr)
        self.assertIn("没有历史版本。", stdout)

    def test_list_prints_versions_newest_first(self):
        skill = self._write_skill("xiaoming", version="v3", marker="live")
        for name in (
            "v1_20260101_000000",
            "v10_20260103_000000",
            "v2_20260102_000000",
        ):
            self._write_version(skill, name, name)

        exit_code, stdout, stderr, _ = self._call(
            version_manager.list_versions, self.base_dir, "xiaoming"
        )

        self.assertIsNone(exit_code, stderr)
        listed = [line.strip() for line in stdout.splitlines() if line.strip().startswith("v")]
        # list_versions uses sorted(..., reverse=True): lexicographic, so
        # v1_... sorts ahead of v10_... ('_' > '0').
        self.assertEqual(
            listed,
            [
                "v2_20260102_000000",
                "v1_20260101_000000",
                "v10_20260103_000000",
            ],
        )
        self.assertIn("共 3 个", stdout)

    def test_cli_list_and_backup(self):
        skill = self._write_skill("xiaoming", version="v4", marker="cli")
        self._write_version(skill, "v1_20260101_000000", "old")

        def _main(action, extra=()):
            argv = [
                "version_manager.py",
                "--action", action,
                "--slug", "xiaoming",
                "--base-dir", self.base_dir,
                *extra,
            ]
            stdout, stderr = io.StringIO(), io.StringIO()
            old_argv = sys.argv
            sys.argv = argv
            try:
                with redirect_stdout(stdout), redirect_stderr(stderr):
                    try:
                        version_manager.main()
                        code = None
                    except SystemExit as exc:
                        code = exc.code if exc.code is not None else 0
            finally:
                sys.argv = old_argv
            return code, stdout.getvalue(), stderr.getvalue()

        code, stdout, stderr = _main("list")
        self.assertIsNone(code, stderr)
        self.assertIn("v1_20260101_000000", stdout)

        code, stdout, stderr = _main("backup")
        self.assertIsNone(code, stderr)
        self.assertIn("已备份版本 v4_", stdout)
        backups = [
            name for name in os.listdir(skill / "versions")
            if name.startswith("v4_")
        ]
        self.assertEqual(len(backups), 1)
        self.assertIn("cli", (skill / "versions" / backups[0] / "memory.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
