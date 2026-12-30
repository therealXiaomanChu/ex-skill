"""Bidirectional archive checks using only synthetic, temporary project data."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from ex_skill.errors import ExSkillError
from ex_skill.storage import Store, _writer


TOOLS = Path(__file__).resolve().parents[1] / "tools"


class ArchiveCompatibility(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name) / "中文 project"
        self.project.mkdir()
        self.base = self.project / "exes"
        self.store = Store(self.base)

    def legacy(self, script, action, *args):
        # Call the actual legacy entry point, from outside the installation.
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(TOOLS / script),
             "--action", action, *args],
            cwd=self.project, check=True, capture_output=True, encoding="utf-8", timeout=20,
        ).stdout

    def fixture(self, slug, meta):
        folder = self.base / slug
        folder.mkdir(parents=True)
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return folder

    def test_read_operations_do_not_initialize_empty_project(self):
        self.assertEqual(self.store.list(), [])
        self.store.check_new("sample")
        with self.assertRaises(ExSkillError):
            self.store.read("missing")
        self.assertFalse(self.base.exists())

    def test_frozen_writer_dispatch(self):
        for action in ("init", "combine"):
            with self.subTest(action=action), patch.object(sys, "frozen", True, create=True):
                with patch("ex_skill.storage.subprocess.run") as run:
                    _writer(action, self.base, "demo")
                    self.assertEqual(run.call_args.args[0], [
                        sys.executable, "--internal-writer", action, str(self.base), "demo"
                    ])

    def test_oversize_archive_part_is_skipped_without_truncating(self):
        folder = self.fixture("large", {"name": "demo"})
        memory = folder / "memory.md"
        with memory.open("wb") as stream:
            stream.truncate(8 * 1024 * 1024 + 1)
        (folder / "persona.md").write_bytes(b"\xef\xbb\xbfA\r\nB")
        result = self.store.read("large")
        self.assertEqual(result["memory"], "")
        self.assertEqual(result["persona"], "A\nB")
        self.assertIn("8 MiB", " ".join(result["issues"]))
        self.assertEqual(memory.stat().st_size, 8 * 1024 * 1024 + 1)

    def test_new_archive_round_trips_through_old_tools(self):
        data = self.store.create("demo", "小明 #1 🐱", "周日见", "爱问为什么")
        self.assertEqual(data, self.store.read("demo"))
        self.assertEqual(data["issues"], [])
        self.assertEqual(data["version"], "v1")
        self.assertIn("name: ex-demo", data["skill"])
        self.assertIn("## PART A：关系记忆", data["skill"])
        self.assertIn("## PART B：人物性格", data["skill"])
        folder = self.base / "demo"
        for name in ("versions", "memories/chats", "memories/photos", "memories/social"):
            self.assertTrue((folder / name).is_dir())
        self.assertIn("/demo", self.legacy("skill_writer.py", "list"))
        self.legacy("skill_writer.py", "combine", "--slug", "demo")
        self.assertEqual(data, self.store.read("demo"))
        self.legacy("version_manager.py", "backup", "--slug", "demo")
        snapshot, = (folder / "versions").iterdir()
        for name in ("memory.md", "persona.md", "meta.json", "SKILL.md"):
            self.assertEqual((snapshot / name).read_bytes(), (folder / name).read_bytes())

    def test_existing_archive_reads_without_rewriting(self):
        meta = {"name": "旧角色", "version": "v3_beta", "extra": {"unrecognized": 3}}
        folder = self.fixture("old role", meta)
        (folder / "memory.md").write_bytes("记忆".encode())
        (folder / "persona.md").write_bytes("性格".encode())
        self.legacy("skill_writer.py", "combine", "--slug", folder.name)
        before = {p: p.read_bytes() for p in folder.iterdir()}
        record = self.store.read(folder.name)
        self.assertEqual(record["meta"], meta)
        self.assertEqual(record["memory"], "记忆")
        self.assertEqual(record["persona"], "性格")
        self.assertEqual(self.store.list(), [
            {"slug": folder.name, "name": "旧角色", "version": "v3_beta", "issues": []}
        ])
        self.assertEqual(before, {p: p.read_bytes() for p in folder.iterdir()})

    def test_meta_only_is_readable_and_not_silently_repaired(self):
        folder = self.fixture("partial", {"name": "陈小姐"})
        record = self.store.read("partial")
        self.assertEqual(record["name"], "陈小姐")
        for key in ("version", "memory", "persona", "skill"):
            self.assertEqual(record[key], "")
        self.assertEqual(len(record["issues"]), 3)
        self.assertEqual(self.store.list()[0]["issues"], record["issues"])
        self.assertEqual([p.name for p in folder.iterdir()], ["meta.json"])

    def test_bad_entry_does_not_hide_others(self):
        self.fixture("z", {"name": "示例", "version": 2})
        self.fixture("a", ["unexpected"])
        bad = self.fixture("b", {})
        (bad / "memory.md").write_bytes(b"\xff")
        (bad / "meta.json").write_bytes(b'{"name":"sensitive"')
        (self.base / "c").mkdir()
        (self.base / "notes.txt").write_bytes(b"unrelated")
        rows = self.store.list()
        self.assertEqual([r["slug"] for r in rows], ["a", "b", "c", "z"])
        self.assertEqual(rows[-1]["version"], "2")
        self.assertNotIn("sensitive", repr(rows))
        for row in rows[:3]:
            self.assertIn("meta.json", " ".join(row["issues"]))
        self.assertEqual(self.store.read("b")["memory"], "")

    def test_new_slug_must_work_on_windows_and_unix(self):
        unsafe = ("", ".", "..", "-x", ".hidden", "a/b", "a\\b", "a:b", "b ",
                  "a.", "a\x00", "cOn", "nUl", "PRN", "AUX", "COM1", "lpT²", "C:/abc")
        for slug in unsafe:
            with self.subTest(slug=slug), self.assertRaises(ExSkillError):
                self.store.check_new(slug)
        self.store.check_new("demo_名字-2")
        self.assertFalse(self.base.exists())

    def test_no_replacement_on_portable_name_collision(self):
        folder = self.fixture("Alex", {"name": "first"})
        for slug in ("Alex", "alex", "ＡＬＥＸ"):
            with self.subTest(slug=slug), self.assertRaises(ExSkillError):
                self.store.create(slug, "new", "memory", "persona")
        self.assertEqual(self.store.read(folder.name)["name"], "first")
        self.assertEqual([p.name for p in folder.iterdir()], ["meta.json"])

    def test_links_cannot_import_unrelated_files(self):
        outside = self.project / "outside"
        outside.write_bytes(b"private")
        folder = self.fixture("demo", {})
        try:
            (folder / "memory.md").symlink_to(outside)
            os.link(outside, folder / "persona.md")
            (self.base / "alias").symlink_to(self.project, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("Link creation unavailable")
        data = self.store.read("demo")
        self.assertNotIn("private", repr(data))
        self.assertEqual(data["memory"], "")
        self.assertEqual(data["persona"], "")
        with self.assertRaises(ExSkillError):
            self.store.read("alias")
        with self.assertRaises(ExSkillError):
            Store(self.base / "alias").create("outside2", "x", "m", "p")
        self.assertFalse((self.project / "outside2").exists())

    def test_failure_does_not_publish_or_leak_details(self):
        error = subprocess.CalledProcessError(1, ["tool"], stderr=b"private")
        with patch("ex_skill.storage._writer", side_effect=[None, error]):
            with self.assertRaises(ExSkillError) as caught:
                self.store.create("demo", "private", "m", "p")
        self.assertNotIn("private", str(caught.exception))
        self.assertEqual(list(self.base.iterdir()), [])

    def test_partial_result_and_concurrent_save_are_not_published(self):
        with patch("ex_skill.storage._writer"):
            with self.assertRaises(ExSkillError):
                self.store.create("demo", "name", "m", "p")
        self.assertEqual(list(self.base.iterdir()), [])
        lock = self.base / ".ex-skill-publish"
        lock.mkdir()
        with self.assertRaisesRegex(ExSkillError, "异常退出.*ex-skill-publish"):
            self.store.create("demo", "name", "m", "p")
        self.assertEqual(list(self.base.iterdir()), [lock])
        self.assertEqual(self.store.list(), [])
