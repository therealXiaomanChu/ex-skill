"""Web localization must never translate someone's own words or a saved profile."""

import ast
from pathlib import Path
import re
import tempfile
import unittest

from ex_skill.errors import ExSkillError
from ex_skill.intake import Intake
from ex_skill.provider import _HTTP_ERRORS
from ex_skill.sources import MAX_CHARS
from ex_skill.storage import Store
from ex_skill.web_i18n import _MESSAGES, localize_intake, translate


LANGUAGES = ("zh-TW", "en", "ja")


class WebLanguageTests(unittest.TestCase):
    def test_fixed_diagnostics_and_placeholders_have_translations(self):
        expected = set(_HTTP_ERRORS.values())
        package = Path(__file__).resolve().parents[1] / "ex_skill"
        for path in package.glob("*.py"):
            if path.name in ("cli.py", "__main__.py"):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                        and node.func.id in ("ExSkillError", "_error") and node.args
                        and isinstance(node.args[-1], ast.Constant)):
                    expected.add(node.args[-1].value)
        self.assertFalse(expected.difference(_MESSAGES), expected.difference(_MESSAGES))
        for key, translations in _MESSAGES.items():
            self.assertEqual(len(translations), len(LANGUAGES), key)
            for text in translations:
                self.assertTrue(text.strip(), key)
                self.assertCountEqual(re.findall(r"{\w+}", key), re.findall(r"{\w+}", text), key)

    def test_parameterized_diagnostics_and_private_unknown_error(self):
        for locale in LANGUAGES:
            fallback = translate("unrecognized error with sensitive text", locale)
            self.assertNotIn("sensitive", fallback)
            self.assertEqual(translate("缺少 /private/user.md。", locale), fallback)
            for text, token in [
                ("关系记忆超过 24000 个字符，请先节选。", "24000"),
                ("缺少 memory.md。", "memory.md"),
                ("模型服务请求失败（HTTP 503）。", "503"),
                ("PDF 超过 50 页，请先节选或直接粘贴片段。", "50"),
                ("聊天隐藏状态暂不可用，已使用默认值。", ""),
                ("头像目录不可用，已使用默认值。", ""),
                ("档案缺少人物画像，请选择可用模式或先补全档案。", ""),
            ]:
                translated = translate(text, locale)
                self.assertNotEqual(translated, fallback, text)
                self.assertIn(token, translated)
                self.assertNotIn("{", translated)
                self.assertEqual(translate(text, "zh-CN"), text)

    def test_only_new_template_labels_are_localized(self):
        data = {"name": "昵称", "background": "  基本信息\n## 共同记忆\n[待补充]  ",
                "impression": "性格印象（用户描述）\n{field}", "material": "导入资料\n秘密"}
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            original = Intake.from_data(data).preview(store)
            self.assertEqual(localize_intake(original, "zh-CN", data), original)
            for locale, marker in zip(LANGUAGES, ("待補充", "To be added", "未記入")):
                result = localize_intake(original, locale, data)
                self.assertEqual(result["name"], data["name"])
                self.assertEqual(result["slug"], original["slug"])
                self.assertIn(data["background"], result["memory"])
                self.assertIn(data["impression"], result["persona"])
                for key in ("background", "impression", "material"):
                    self.assertIn(data[key], result["material"])
                for key in ("memory", "persona"):
                    self.assertIn(marker, result[key])
                    self.assertNotIn("秘密", result[key])
            self.assertEqual(original, Intake.from_data(data).preview(store))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_import_only_preserves_every_character_and_translated_length_is_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            data = {"name": "Sam", "material": "  导入资料\n[待补充]\n"}
            original = Intake.from_data(data).preview(store)
            for locale in LANGUAGES:
                self.assertEqual(localize_intake(original, locale, data)["material"], data["material"])
            data.update(background="A", material="x" * (MAX_CHARS - 18))
            original = Intake.from_data(data).preview(store)
            with self.assertRaises(ExSkillError):
                localize_intake(original, "en", data)
