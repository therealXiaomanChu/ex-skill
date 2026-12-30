"""Offline intake, preview and publication checks with synthetic data only."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from ex_skill.core import Creation, Draft
from ex_skill.errors import ExSkillError
from ex_skill.intake import Intake
from ex_skill.storage import Store


class IntakeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "档案"
        self.store = Store(self.root)
        self.draft = Draft("核对过的记忆", "核对过的性格")

    def preview(self, name="小蓝", **data):
        return Intake.from_data(dict(data, name=name)).preview(self.store)

    def test_name_only_manual_creation(self):
        form = self.preview(" 🐱 ")
        self.assertEqual(set(form), {"name", "slug", "material", "memory", "persona"})
        self.assertEqual((form["name"], form["slug"], form["material"]), ("🐱", "contact", ""))
        for field in ("memory", "persona"):
            self.assertIn("[待补充]", form[field])
            self.assertNotIn("分手", form[field])
        self.assertFalse(self.root.exists())
        draft = Draft(form["memory"], form["persona"])
        Intake.from_data(form).save(self.store, draft, confirmed=True)
        archive = self.store.read("contact")
        self.assertEqual(archive["issues"], [])
        self.assertIn("关系概览", archive["skill"])
        self.assertIn("Layer 2", archive["skill"])
        for key, value in (("profile", {}), ("tags", {}), ("impression", ""), ("memory_sources", [])):
            self.assertEqual(archive["meta"][key], value)

    def test_automatic_slug_with_and_without_optional_pinyin(self):
        with patch.dict(sys.modules, {"pypinyin": None}):
            self.assertEqual(self.preview()["slug"], "小蓝")
        with patch.dict(sys.modules, {"pypinyin": Mock(lazy_pinyin=lambda name: ["xiao", "lan"])}):
            self.assertEqual(self.preview()["slug"], "xiaolan")
        self.assertEqual(self.preview("Blue Sky")["slug"], "blue_sky")
        for name in ("../🐱", "ＣＯＮ", "lpt1", "...", "🐱", "张" * 100):
            self.store.check_new(self.preview(name)["slug"])
        self.assertFalse(self.root.exists())

    def test_automatic_collisions_and_explicit_slug(self):
        (self.root / "ＢＬＵＥ").mkdir(parents=True)
        (self.root / "Blue_2").touch()
        self.assertEqual(self.preview("Blue")["slug"], "blue_3")
        self.assertEqual(self.preview(slug="Explicit-1")["slug"], "Explicit-1")
        for slug in ("blue", "BLUE_2", "../x", ".", "NUL", "无" * 86, False):
            with self.subTest(slug=slug), self.assertRaises(ExSkillError):
                self.preview(slug=slug)
        form = self.preview("Blue")
        (self.root / form["slug"]).mkdir()
        with self.assertRaises(ExSkillError):
            Intake.from_data(form).save(self.store, self.draft, confirmed=True)
        self.assertEqual(list((self.root / form["slug"]).iterdir()), [])

    def test_combined_preview_is_exact_user_message_without_hidden_fields(self):
        form = self.preview(background="在书店认识", impression="喜欢短句", material="问候语样本",
                            slug="private_id", sources=["wechat"], target="真实姓名占位")
        self.assertIn("在书店认识", form["memory"])
        self.assertIn("喜欢短句", form["persona"])
        self.assertNotIn("问候语样本", form["memory"] + form["persona"])
        for item in ("在书店认识", "喜欢短句", "问候语样本"):
            self.assertEqual(form["material"].count(item), 1)
        for item in ("private_id", "真实姓名占位", "wechat"):
            self.assertNotIn(item, form["material"])
        provider = Mock()
        provider.complete.return_value = '{"memory":"记忆","persona":"性格"}'
        Creation(form["name"], form["material"]).generate(provider, confirmed=True)
        system, user = provider.complete.call_args.args[0]
        self.assertEqual(json.loads(user["content"]), {"name": "小蓝", "material": form["material"]})
        self.assertIn("关系时间线", system["content"])
        self.assertIn("决策模式", system["content"])
        self.assertNotIn("标签翻译表", system["content"])
        self.assertFalse(self.root.exists())
        self.assertEqual(self.preview(material="  原样\n")["material"], "  原样\n")

    def test_save_only_reviewed_draft_and_approved_metadata(self):
        data = dict(name="小蓝", slug="blue", background="在书店认识", impression="喜欢短句",
                    material="合成原文", sources=["wechat", "notes", "wechat", "paste"],
                    filename="导出名.csv", target="合成目标名", path="/private/path",
                    profile={"secret": "private"}, version="v99", created_at="伪造时间")
        stamp = "2025-01-02T10:00:00.123456+00:00"
        Intake.from_data(data).save(self.store, self.draft, confirmed=True, created_at=stamp)
        archive = self.store.read("blue")
        self.assertEqual(archive["memory"], self.draft.memory)
        self.assertEqual(archive["persona"], self.draft.persona)
        meta = archive["meta"]
        self.assertEqual(meta["profile"], {"background": "在书店认识"})
        self.assertEqual(meta["impression"], "喜欢短句")
        self.assertEqual(meta["memory_sources"], ["wechat", "notes", "paste"])
        self.assertEqual((meta["version"], meta["created_at"]), ("v1", stamp))
        for secret in ("合成原文", "导出名.csv", "合成目标名", "private", "伪造时间"):
            self.assertNotIn(secret, str(archive))

    def test_untrusted_input_and_limits(self):
        for fields in ({"name": ""}, {"name": "一\u2028二"}, {"name": "x" * 101},
                       {"background": 2}, {"impression": None}, {"background": "x" * 2001},
                       {"impression": "\0"}, {"material": []}, {"sources": "qq"},
                       {"sources": ["wechat", "path.csv"]}, {"sources": [{}]},
                       {"background": "合并", "material": "x" * 24000}):
            with self.subTest(fields=fields.keys()), self.assertRaises(ExSkillError):
                self.preview(**fields)
        self.assertEqual(len(self.preview(material="x" * 24000)["material"]), 24000)
        self.assertFalse(self.root.exists())

    def test_save_requires_slug_valid_draft_and_explicit_consent(self):
        intake = Intake.from_data({"name": "小蓝", "slug": "blue"})
        with self.assertRaises(ExSkillError):
            Intake.from_data({"name": "小蓝"}).save(self.store, self.draft, confirmed=True)
        for value in (None, False, 1, "yes"):
            with self.assertRaises(ExSkillError):
                intake.save(self.store, self.draft, confirmed=value)
        for invalid in (None, Draft("", "好"), Draft("记忆", "x" * 12001)):
            with self.assertRaises(ExSkillError):
                intake.save(self.store, invalid, confirmed=True)
        with self.assertRaises(ExSkillError):
            intake.save(self.store, self.draft, confirmed=True, created_at="bad")
        self.assertFalse(self.root.exists())
