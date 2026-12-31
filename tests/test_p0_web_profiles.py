"""Existing profile edits, backup compatibility and consent, using temporary archives."""

import base64
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from ex_skill.core import MAX_PROFILE
from ex_skill.errors import ExSkillError
from ex_skill.storage import Store, _writer
from ex_skill.web_contacts import checked_identity
from ex_skill.web_profiles import read_profile, update_profile


class ArchiveEditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="旧档案 ")
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "exes")
        self.slug = "old role"
        self.folder = self.store.base_dir / self.slug
        self.folder.mkdir(parents=True)
        self.versions = self.folder / "versions"
        self.meta = {"name": "小蓝", "version": "v3_beta", "extra": {"source": 23}}
        (self.folder / "meta.json").write_bytes(json.dumps(self.meta).encode())
        (self.folder / "memory.md").write_bytes(b"\xef\xbb\xbf  before\r\n\r\n")
        (self.folder / "persona.md").write_bytes(b"style  \r\n")
        (self.folder / "SKILL.md").write_bytes(b"manual edits")
        self.original = self.files(self.folder)
        self.fields = read_profile(self.store, self.slug)

    @staticmethod
    def files(folder):
        return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}

    def save(self, **changes):
        return update_profile(self.store, self.slug, **{**self.fields, **changes})

    def test_read_and_noop_save_preserve_whitespace_and_do_not_regenerate(self):
        self.assertEqual(set(self.fields), {"memory", "persona", "revision"})
        self.assertEqual(self.fields["memory"], "  before\n\n")
        self.assertEqual(self.fields["persona"], "style  \n")
        with patch("ex_skill.web_profiles._writer") as writer:
            self.assertEqual(self.save(), self.store.read(self.slug))
            writer.assert_not_called()
        self.assertEqual(self.files(self.folder), self.original)
        self.assertFalse(self.versions.exists())

    def test_legacy_archive_keeps_identity_and_supports_real_rollback(self):
        contact = checked_identity(self.store, self.slug)
        (self.folder / "memories").mkdir()
        note = self.folder / "memories" / "note.txt"
        note.write_bytes(b"original note")
        # Existing documents may exceed the creation wizard's per-field limit.
        text = "  " + "記" * (MAX_PROFILE - 3) + "\n"
        record = self.save(memory=text)
        self.assertEqual(record, self.store.read(self.slug))
        self.assertNotEqual(read_profile(self.store, self.slug)["revision"], self.fields["revision"])
        self.assertEqual(record["memory"], text)
        self.assertIn(text, record["skill"])
        self.assertIn(self.fields["persona"], record["skill"])
        self.assertEqual((self.folder / "persona.md").read_bytes(), self.original["persona.md"])
        self.assertEqual(record["meta"]["extra"], self.meta["extra"])
        self.assertNotIn("created_at", record["meta"])
        self.assertEqual(checked_identity(self.store, self.slug), contact)
        self.assertEqual(note.read_bytes(), b"original note")
        snapshot, = self.versions.iterdir()
        self.assertRegex(snapshot.name, r"^v3_beta_\d{8}_\d{6}$")
        self.assertEqual(self.files(snapshot), self.original)
        if os.name == "posix":
            for name in ("memory.md", "SKILL.md", "meta.json"):
                self.assertEqual((self.folder / name).stat().st_mode & 0o077, 0)
        manager = Path(__file__).resolve().parents[1] / "tools" / "version_manager.py"
        subprocess.run([sys.executable, "-B", "-X", "utf8", str(manager), "--action", "rollback",
                        "--base-dir", str(self.store.base_dir), "--slug", self.slug,
                        "--version", "v3_beta"], check=True, capture_output=True, timeout=20)
        self.assertEqual(self.files(self.folder), self.original)
        self.assertEqual(checked_identity(self.store, self.slug), contact)

    def test_stale_revision_covers_all_four_files_including_line_endings(self):
        for name, raw in self.original.items():
            with self.subTest(name=name):
                path = self.folder / name
                changed = raw.replace(b"\r\n", b"\n") if b"\r\n" in raw else raw + b" "
                path.write_bytes(changed)
                with self.assertRaises(ExSkillError):
                    self.save(persona="new")
                self.assertEqual(path.read_bytes(), changed)
                path.write_bytes(raw)
        self.assertFalse(self.versions.exists())

    def test_replaced_legacy_directory_rejects_even_an_identical_copy(self):
        self.folder.rename(self.store.base_dir / "original")
        self.folder.mkdir()
        for name, raw in self.original.items():
            (self.folder / name).write_bytes(raw)
        with self.assertRaises(ExSkillError):
            self.save(memory="new")
        self.assertEqual(self.files(self.folder), self.original)

    def test_concurrent_edits_have_one_winner_and_one_backup(self):
        assembled = Barrier(2, timeout=15)

        def assemble(*args):
            _writer(*args)
            assembled.wait()

        with patch("ex_skill.web_profiles._writer", side_effect=assemble), ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.save, memory=text) for text in ("first", "second")]
        success, = [job.result() for job in jobs if job.exception() is None]
        failure, = [job.exception() for job in jobs if job.exception() is not None]
        self.assertIsInstance(failure, ExSkillError)
        self.assertEqual(self.store.read(self.slug), success)
        snapshot, = self.versions.iterdir()
        self.assertEqual(self.files(snapshot), self.original)

    def test_failed_last_replace_restores_originals_and_keeps_backup(self):
        replace = os.replace

        def fail_last(source, destination):
            if destination == self.folder / "meta.json":
                raise PermissionError("synthetic failure")
            return replace(source, destination)

        with patch("ex_skill.web_profiles.os.replace", side_effect=fail_last):
            with self.assertRaises(ExSkillError):
                self.save(memory="new", persona="new")
        self.assertEqual(self.files(self.folder), self.original)
        snapshot, = self.versions.iterdir()
        self.assertEqual(self.files(snapshot), self.original)
        self.assertEqual(list(self.store.base_dir.iterdir()), [self.folder])

    def test_failed_writer_or_backup_never_publish(self):
        for step in ("_writer", "_backup"):
            with self.subTest(step=step), patch("ex_skill.web_profiles." + step, side_effect=OSError):
                with self.assertRaises(ExSkillError):
                    self.save(memory="new")
                self.assertEqual(self.files(self.folder), self.original)
                self.assertEqual(list(self.store.base_dir.iterdir()), [self.folder])

    def test_invalid_or_incomplete_input_never_publishes(self):
        with patch("ex_skill.web_profiles._writer") as writer:
            for key in ("memory", "persona"):
                for value in (" \n", None, "x" * (MAX_PROFILE + 1), "x\0"):
                    with self.assertRaises(ExSkillError):
                        self.save(**{key: value})
            for name, raw in self.original.items():
                path = self.folder / name
                path.unlink()
                with self.assertRaises(ExSkillError):
                    self.save(memory="new")
                path.write_bytes(raw)
            (self.folder / "meta.json").write_bytes(b'{"version":"../outside"}')
            self.fields = read_profile(self.store, self.slug)
            with self.assertRaises(ExSkillError):
                self.save(memory="new")
            writer.assert_not_called()
        self.assertFalse(self.versions.exists())

    def test_linked_file_and_backup_directory_are_rejected(self):
        outside = self.store.base_dir.parent / "outside"
        outside.mkdir()
        source = outside / "source"
        source.write_bytes(self.original["memory.md"])
        memory = self.folder / "memory.md"
        try:
            memory.unlink()
            memory.symlink_to(source)
            with self.assertRaises(ExSkillError):
                self.save(memory="new")
            memory.unlink()
            os.link(source, memory)
            with self.assertRaises(ExSkillError):
                self.save(memory="new")
            memory.unlink()
            memory.write_bytes(self.original["memory.md"])
            self.versions.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("Links unavailable")
        with self.assertRaises(ExSkillError):
            self.save(memory="new")
        self.assertEqual(list(outside.iterdir()), [source])
        self.assertEqual(self.files(self.folder), self.original)


@unittest.skipUnless(find_spec("fastapi"), "Optional FastAPI unavailable")
class ProfileApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "exes"
        model = patch("ex_skill.web_api.Provider.complete", return_value="合成回复")
        self.complete = model.start()
        self.addCleanup(model.stop)
        self.slug = self.post("add-contact", handle="@private-07", confirmed=True)["slug"]
        self.key = {"slug": self.slug, "mode": "memory"}

    def post(self, action, **data):
        from ex_skill.web_api import _execute
        return _execute(Store(self.base), action, data)

    def create(self):
        self.post("save", slug=self.slug, name="小蓝", memory="三月游湖", persona="习惯用短句",
                  background="旧同学", sources=["notes"], confirmed=True)

    def test_edit_cannot_create_a_pending_profile(self):
        with self.assertRaises(ExSkillError):
            self.post("get-profile", slug=self.slug)
        with self.assertRaises(ExSkillError):
            self.post("update-profile", **self.key, memory="新记忆", persona="新性格",
                      revision="fake", confirmed=True)
        self.assertFalse((self.base / self.slug).exists())
        self.complete.assert_not_called()

    def test_edit_and_send_have_separate_approvals_and_revisions(self):
        self.create()
        original = self.post("get-profile", slug=self.slug)
        self.assertEqual(original, dict(memory="三月游湖", persona="习惯用短句", revision=original["revision"]))
        old = self.post("preview", **self.key)
        chat = dict(self.key, message="保留这条消息", confirmed=True, config={"provider": "ollama"},
                    revision=old["revision"])
        with self.assertRaises(ExSkillError):
            self.post("chat", **dict(chat, revision=original["revision"]))
        change = dict(original, **self.key, memory="四月去看花", persona="不发给仅记忆模式", confirmed=True)
        for flag in (False, 1, "true", None):
            with self.assertRaises(ExSkillError):
                self.post("update-profile", **dict(change, confirmed=flag))
        for bad in ({"mode": "other"}, {"revision": old["revision"]}, {"persona": "  "},
                    {"memory": None}, {"slug": "../outside"}):
            with self.assertRaises(ExSkillError):
                self.post("update-profile", **dict(change, **bad))
        self.assertEqual(self.post("get-profile", slug=self.slug), original)
        self.assertEqual(list((self.base / self.slug / "versions").iterdir()), [])
        result = self.post("update-profile", **change)
        self.assertEqual(result, self.post("preview", **self.key))
        self.assertEqual(json.loads(result["preview"]), {"name": "小蓝", "memory": change["memory"]})
        with self.assertRaises(ExSkillError):
            self.post("update-profile", **dict(change, memory="过期修改"))
        with self.assertRaises(ExSkillError):
            self.post("chat", **chat)
        self.complete.assert_not_called()
        self.post("chat", **dict(chat, revision=result["revision"]))
        self.complete.assert_called_once()
        messages = self.complete.call_args.args[0]
        self.assertIn(change["memory"], messages[0]["content"])
        for private in (change["persona"], original["memory"], "@private-07"):
            self.assertNotIn(private, str(messages))

    @unittest.skipUnless(find_spec("PIL"), "Optional Pillow unavailable")
    def test_contact_history_and_photos_survive_edits(self):
        from PIL import Image

        self.create()
        identity = checked_identity(Store(self.base), self.slug)
        contact = {"slug": self.slug, "confirmed": True}
        self.post("remark", **contact, remark="本地备注")
        buf = BytesIO()
        Image.new("RGB", (256, 256), "green").save(buf, format="JPEG")
        uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        photo = self.post("avatar", **contact, avatar=uri)["avatar"]
        paper = self.post("background", **contact, background=uri)["background"]
        old = self.post("preview", **self.key)
        self.post("chat", **self.key, config={"provider": "ollama"}, message="保留这条消息",
                  confirmed=True, revision=old["revision"])
        self.complete.reset_mock()
        history = self.post("history", **self.key)
        self.assertEqual(len(history["lines"]), 2)
        fields = self.post("get-profile", slug=self.slug)
        fields["persona"] = "好きな言葉を記録する。"
        self.post("update-profile", **self.key, **fields, confirmed=True, name="不能改名")
        self.assertEqual(checked_identity(Store(self.base), self.slug), identity)
        self.assertEqual(self.post("get-profile", slug=self.slug)["persona"], fields["persona"])
        self.assertEqual(self.post("history", **self.key), history)
        row, = self.post("list")["profiles"]
        self.assertEqual((row["name"], row["remark"], row["handle"]), ("小蓝", "本地备注", "@private-07"))
        self.assertEqual(row["recent"]["content"], "合成回复")
        self.assertEqual(row["avatar"], photo)
        self.assertEqual(self.post("get-background", slug=self.slug)["background"], paper)
        self.complete.assert_not_called()
