"""Exercise the local address book, review steps and provider consent with no network."""

import base64
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ex_skill.errors import ExSkillError
from ex_skill.storage import Store

HAS_WEB = find_spec("fastapi")
if HAS_WEB:
    from ex_skill.web_api import _execute, Provider

CONFIG = {"provider": "ollama"}
HANDLE = "@private-0123"
DRAFT = {"memory": "一起看过日落", "persona": "习惯用短句"}


@unittest.skipUnless(HAS_WEB, "Optional FastAPI unavailable")
class OnboardingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "exes"
        model = patch.object(Provider, "complete", return_value="合成回复")
        self.mock = model.start()
        self.addCleanup(model.stop)

    def post(self, action, **data):
        return _execute(Store(self.path), action, data)

    def add(self, handle=HANDLE):
        return self.post("add-contact", handle=handle, confirmed=True)["slug"]

    def profiles(self):
        return self.post("list")["profiles"]

    def test_empty_start_and_repeated_identifiers(self):
        self.assertEqual(self.profiles(), [])
        self.assertIsNone(self.post("settings")["config"])
        self.assertFalse(self.path.exists())
        handles = [HANDLE, HANDLE, "0088", "👋", "../arbitrary?", "a 微信 号", "<script>"]
        slugs = [self.add(h) for h in handles]
        self.assertEqual(len(set(slugs)), len(handles))
        self.assertCountEqual([p["handle"] for p in self.profiles()], handles)
        self.assertEqual(Store(self.path).list(), [])
        for row in self.profiles():
            self.assertTrue(row["pending"])
            self.assertNotIn("avatar", row)
            self.assertNotIn("recent", row)
            self.assertNotIn(row["handle"], row["slug"])
            self.assertFalse((self.path / row["slug"]).exists())
            for mode in ("full", "memory", "persona"):
                self.assertEqual(self.post("history", slug=row["slug"], mode=mode)["lines"], [])
        self.assertFalse((self.path / ".ex-skill-history").exists())
        self.mock.assert_not_called()

    def test_add_is_deliberate_and_local(self):
        for value in ("   ", [], True, "bad\nline", "\x00", "a" * 129):
            with self.assertRaises(ExSkillError):
                self.add(value)
        with self.assertRaises(ExSkillError):
            self.post("add-contact", handle=HANDLE)
        self.assertFalse(self.path.exists())
        self.mock.assert_not_called()

    def test_unreadable_contact_does_not_hide_other_people_or_archives(self):
        Store(self.path).create("legacy", "旧角色", "记忆", "性格")
        slug = self.add()
        other = self.add("unrelated")
        path = self.path / ".ex-skill-people" / (slug + ".json")
        path.write_text("{", encoding="utf-8")
        result = self.post("list")
        self.assertCountEqual([p["slug"] for p in result["profiles"]], ["legacy", other])
        self.assertIn(slug, result["warning"])
        self.assertNotIn(HANDLE, result["warning"])
        self.assertEqual(path.read_text(), "{")
        self.mock.assert_not_called()

    def test_existing_archive_is_discovered_without_rewriting(self):
        Store(self.path).create("original", "小雨", "记忆", "性格")
        folder = self.path / "original"
        before = {f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()}
        self.assertEqual([p["slug"] for p in self.profiles()], ["original"])
        self.add()
        self.assertEqual(len(self.profiles()), 2)
        self.assertEqual(before, {f.name: f.read_bytes() for f in folder.iterdir() if f.is_file()})
        self.mock.assert_not_called()

    def test_first_chat_and_followup_initialization_preserve_local_state(self):
        slug = self.add()
        self.post("remark", slug=slug, remark="私密备注", confirmed=True)
        key = dict(slug=slug, mode="full")
        before = self.post("preview", **key)
        self.assertNotIn(HANDLE, before["preview"])
        request = dict(**key, config=CONFIG, message="你好", revision=before["revision"], confirmed=True)
        self.post("chat", **request)
        self.assertNotIn(HANDLE, str(self.mock.call_args))
        self.assertNotIn("私密备注", str(self.mock.call_args))
        self.mock.reset_mock()
        args = dict(slug=slug, name="阿林", background="同学", impression="喜欢散步", sources=["notes"])
        self.post("intake", **args, material="不应原样保存的笔记")
        self.assertFalse((self.path / slug).exists())
        self.post("save", **args, **DRAFT, confirmed=True, created_at="2000-01-01T00:00:00+00:00")
        row, = self.profiles()
        self.assertEqual((row["handle"], row["remark"], row["name"]), (HANDLE, "私密备注", "阿林"))
        self.assertFalse(row.get("pending"))
        self.assertEqual(row["recent"]["content"], "合成回复")
        self.assertEqual(len(self.post("history", **key)["lines"]), 2)
        archive = Store(self.path).read(slug)
        self.assertNotIn(HANDLE, str(archive))
        self.assertNotIn("不应原样保存的笔记", str(archive))
        self.assertEqual(archive["issues"], [])
        self.assertEqual(archive["meta"]["memory_sources"], ["notes"])
        self.assertNotIn("2000-01-01", archive["meta"]["created_at"])
        self.assertNotEqual(before["revision"], self.post("preview", **key)["revision"])
        with self.assertRaises(ExSkillError):
            self.post("chat", **request)
        with self.assertRaises(ExSkillError):
            self.post("save", **args, **DRAFT, confirmed=True)
        self.mock.assert_not_called()

    @unittest.skipUnless(find_spec("PIL"), "Optional Pillow unavailable")
    def test_photos_survive_initialization(self):
        from PIL import Image

        slug = self.add()
        images = {}
        for field in ("avatar", "background"):
            buf = BytesIO()
            Image.new("RGB", (256, 256), "green").save(buf, format="JPEG")
            uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
            images[field] = self.post(field, slug=slug, confirmed=True, **{field: uri})[field]
        local = self.post("intake", slug=slug, name="小星")
        self.post("save", **local, confirmed=True)
        self.assertEqual(self.profiles()[0]["avatar"], images["avatar"])
        self.assertEqual(self.post("get-background", slug=slug)["background"], images["background"])
        self.mock.assert_not_called()

    def test_separate_test_generate_save_and_chat_consents(self):
        slug = self.add()
        for action in ("test-connection", "save-settings", "forget-settings"):
            for flag in (False, None, 1, "true"):
                with self.assertRaises(ExSkillError):
                    self.post(action, config=CONFIG, confirmed=flag)
        self.mock.assert_not_called()
        self.mock.return_value = "Untrusted result must never be displayed"
        response = self.post("test-connection", config=CONFIG, confirmed=True, message=HANDLE, slug=slug)
        self.assertEqual(response, {"ok": True})
        self.mock.assert_called_once_with([{"role": "user", "content": "Reply with OK."}])
        self.assertIsNone(self.post("settings")["config"])
        self.mock.reset_mock()
        self.post("save-settings", config=CONFIG, confirmed=True)
        settings = self.post("settings")["config"]
        self.assertEqual(settings["provider"], "ollama")
        self.assertNotIn("api_key", settings)
        raw = dict(name="林", slug=slug, background="两年", impression="温柔", material="合成片段")
        preview = self.post("intake", **raw)
        self.mock.assert_not_called()
        self.mock.return_value = json.dumps(DRAFT)
        draft = self.post("generate", name="林", slug=slug, material=preview["material"],
                          config=settings, confirmed=True)
        self.assertEqual(draft, DRAFT)
        self.assertNotIn(HANDLE, str(self.mock.call_args))
        self.assertEqual(json.loads(self.mock.call_args.args[0][1]["content"]),
                         {"name": "林", "material": preview["material"]})
        self.assertFalse((self.path / slug).exists())
        self.post("save", **raw, **draft, confirmed=True)
        self.assertNotIn("合成片段", str(Store(self.path).read(slug)))
        self.post("forget-settings", confirmed=True)
        self.assertIsNone(self.post("settings")["config"])
        self.assertEqual(self.mock.call_count, 1)
