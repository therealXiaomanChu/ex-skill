"""Local UI languages, independent of role data, credentials and model language."""
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from ex_skill.storage import Store
from ex_skill.web_settings import UI_LANGUAGES, ui_language
from ex_skill.web_i18n import _MESSAGES

try:
    import httpx
    from ex_skill.web_server import create_server
except ImportError:
    httpx = None


class CatalogTests(unittest.TestCase):
    def test_every_label_and_interpolation_is_covered(self):
        static = Path(__file__).resolve().parents[1] / "ex_skill" / "static"
        source = (static / "i18n.js").read_text(encoding="utf-8")
        catalog, _ = json.JSONDecoder().raw_decode(source.split("const uiMessages = ", 1)[1])
        html = (static / "index.html").read_text(encoding="utf-8")
        script = (static / "app.js").read_text(encoding="utf-8")
        labels = set(re.findall(r'(?<=[>"])([^<>"]*[一-鿿][^<>"]*)(?=[<"])', html))
        for match in re.finditer(r'tr\(("(?:[^"\\]|\\.)*")', script + source):
            labels.add(json.loads(match[1]))
        self.assertEqual(labels - catalog.keys(), set())
        for key, translations in catalog.items():
            self.assertEqual(len(translations), 3, key)
            for value in translations:
                self.assertTrue(value.strip(), key)
                self.assertCountEqual(re.findall(r"{\d+}", key), re.findall(r"{\d+}", value), key)
        for key in ("基本信息", "性格印象（用户描述）", "导入资料"):
            self.assertEqual(catalog[key], _MESSAGES[key])
        self.assertLess(html.index("/i18n.js"), html.index("/app.js"))


@unittest.skipUnless(httpx, "Optional Web dependencies unavailable")
class LanguageApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "exes"
        self.pref = self.path / ".ex-skill-settings" / "language.json"
        self.store = Store(self.path)
        mock = patch("ex_skill.web_api.Provider.complete", return_value="你好，こんにちは")
        self.complete = mock.start()
        self.addCleanup(mock.stop)

    def client(self, port=8765, locale="zh-CN"):
        origin = f"http://127.0.0.1:{port}"
        server = create_server(self.path, "test", port)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url=origin,
                                 headers={"Origin": origin, "X-Ex-Skill": "test", "X-Ex-Language": locale})

    async def test_preference_crosses_ports_but_never_touches_a_profile_or_keyring(self):
        with patch("ex_skill.web_settings._vault") as vault:
            async with self.client() as client:
                self.assertIn('data-language="auto"', (await client.get("/")).text)
                self.assertEqual((await client.get("/i18n.js")).status_code, 200)
                self.assertEqual((await client.get("/web_messages.json")).status_code, 404)
                self.assertFalse(self.path.exists())
                for choice in (*UI_LANGUAGES, "auto"):
                    payload = {"language": choice, "confirmed": True}
                    response = await client.post("/api/language", json=payload)
                    self.assertEqual(response.json(), {"language": choice})
                    async with self.client(port=8362) as fresh:
                        page = await fresh.get("/index.html")
                        self.assertIn(f'data-language="{choice}"', page.text)
                        self.assertEqual(page.headers["cache-control"], "no-store")
                    self.assertEqual(ui_language(self.store), choice)
                self.assertEqual(list(self.pref.parent.iterdir()), [self.pref])
                self.assertEqual(list(self.path.iterdir()), [self.pref.parent])
            vault.assert_not_called()
        self.complete.assert_not_called()

    async def test_preference_rejects_invalid_input_and_unsafe_paths(self):
        async with self.client(locale="en") as client:
            for language in (None, True, 1, [], {}, "../ja", "en-US", 'ja" onload="oops'):
                response = await client.post("/api/language", json={"language": language, "confirmed": True})
                self.assertEqual(response.status_code, 400)
                self.assertNotRegex(response.json()["error"], r"[一-鿿]")
            for flag in ("yes", 1, False, None):
                response = await client.post("/api/language", json={"language": "ja", "confirmed": flag})
                self.assertEqual(response.status_code, 400)
            self.assertFalse(self.path.exists())
            self.pref.parent.mkdir(parents=True, mode=0o700)
            self.pref.write_bytes(b'bad input')
            self.pref.chmod(0o600)
            self.assertEqual(ui_language(self.store), "auto")
            outside = self.path.parent / "outside"
            self.pref.rename(outside)
            try:
                self.pref.symlink_to(outside)
            except OSError:
                self.skipTest("Symlinks unavailable")
            response = await client.post("/api/language", json={"language": "en", "confirmed": True})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(ui_language(self.store), "auto")
            self.assertEqual(outside.read_bytes(), b"bad input")

    async def test_locale_applies_to_errors_and_only_new_templates(self):
        async with self.client(locale="ja") as client:
            slug = (await client.post("/api/add-contact", json={"handle": "secret-id", "confirmed": True})).json()["slug"]
            response = await client.post("/api/preview", json={"slug": slug, "mode": "full"})
            self.assertIn("新しい連絡先", response.json()["preview"])
            self.assertNotIn("secret-id", response.text)
            result = await client.post("/api/intake", json={"slug": slug, "name": "发送", "impression": "设置"})
            self.assertIn("二人の記憶", result.json()["memory"])
            self.assertIn("设置", result.json()["persona"])
            invalid = await client.post("/api/language", json={"language": "xx", "confirmed": True})
            self.assertRegex(invalid.json()["error"], "[ぁ-ん]")
            denied = await client.post("/api/list", json={}, headers={"X-Ex-Skill": "bad"})
            self.assertEqual(denied.status_code, 403)
            self.assertRegex(denied.json()["error"], "[ぁ-ん]")
        self.complete.assert_not_called()

    async def test_same_saved_profile_and_model_input_in_all_languages(self):
        self.store.create("lake", "设置", "简体中文", "保存修改")
        folder = self.path / "lake"
        before = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
        reference = None
        for locale in UI_LANGUAGES:
            async with self.client(locale=locale) as client:
                key = {"slug": "lake", "mode": "full"}
                preview = (await client.post("/api/preview", json=key)).json()
                self.assertEqual(json.loads(preview["preview"]), {"name": "设置", "memory": "简体中文", "persona": "保存修改"})
                data = dict(key, message="你好", config={"provider": "ollama"}, confirmed=True,
                            revision=preview["revision"], history=[])
                reply = await client.post("/api/chat", json=data)
                self.assertEqual(reply.json(), {"reply": "你好，こんにちは"})
                prompt = self.complete.call_args.args[0]
                reference = reference or (preview, prompt)
                self.assertEqual((preview, prompt), reference)
        self.assertEqual(self.complete.call_count, 4)
        self.assertEqual(before, {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()})
