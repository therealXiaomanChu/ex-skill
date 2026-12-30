"""Contact labels are local UI data, separate from legacy archives and prompts."""

from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


HAS_WEB = all(find_spec(name) for name in ("fastapi", "httpx"))
if HAS_WEB:
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from ex_skill.web_api import router_for


@unittest.skipUnless(HAS_WEB, "Optional FastAPI or httpx is unavailable")
class RemarkApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="旧版 备注 ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "exes"
        self.remarks = self.base / ".ex-skill-remarks"
        for slug in ("lake", "bay"):
            folder = self.base / slug
            (folder / "versions" / "v1").mkdir(parents=True)
            meta = {"slug": slug, "name": "同名", "created_at": "2025-01-01",
                    "version": "v2", "extra": "旧版字段"}
            for name, text in (("meta.json", json.dumps(meta)), ("memory.md", "一起骑车"),
                               ("persona.md", "喜欢短句"), ("SKILL.md", "原版技能"),
                               ("versions/v1/persona.md", "旧画像")):
                (folder / name).write_bytes(text.encode("utf-8"))
        model = patch("ex_skill.web_api.Provider.complete", return_value="合成回答")
        self.complete = model.start()
        self.addCleanup(model.stop)
        self.restart()

    def restart(self):
        self.app = FastAPI()
        self.app.include_router(router_for(self.base))

    async def post(self, action, payload, expected=200):
        transport = ASGITransport(app=self.app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.post("/api/" + action, json=payload)
        self.assertEqual(response.status_code, expected, response.text)
        if expected == 400:
            self.assertEqual(set(response.json()), {"error"})
            self.assertNotIn(str(self.base), response.text)
            self.assertNotIn("合成秘密", response.text)
        return response.json()

    async def change(self, value, slug="lake"):
        payload = {"slug": slug, "confirmed": True, "remark": value}
        self.assertEqual(await self.post("remark", payload), {"remark": value.strip()})

    async def profiles(self):
        rows = (await self.post("list", {}))["profiles"]
        self.assertCountEqual([p["slug"] for p in rows], ["lake", "bay"])
        return {p["slug"]: p for p in rows}

    async def test_distinct_labels_for_same_name_persist_across_restarts(self):
        before = await self.profiles()
        self.assertNotIn("remark", before["lake"])
        await self.change("  湖边 🌿　")
        await self.change("海湾", "bay")
        self.restart()
        rows = await self.profiles()
        self.assertEqual(rows["lake"], dict(before["lake"], remark="湖边 🌿"))
        self.assertEqual(rows["bay"], dict(before["bay"], remark="海湾"))
        await self.change("新版 🌷")
        self.assertEqual((await self.profiles())["lake"]["remark"], "新版 🌷")
        await self.change(" 　")
        self.restart()
        self.assertEqual(await self.profiles(), {"lake": before["lake"], "bay": rows["bay"]})
        self.complete.assert_not_called()

    async def test_sidecar_only_preserves_legacy_archive_and_snapshots(self):
        def snapshot():
            return {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob("*")
                    if self.remarks not in p.parents and p.is_file()}

        original = snapshot()
        await self.change("本地备注")
        self.assertTrue(any(p.is_file() for p in self.remarks.rglob("*")))
        self.assertEqual(snapshot(), original)
        await self.change("")
        self.assertNotIn("remark", (await self.profiles())["lake"])
        self.assertFalse(any(p.is_file() for p in self.remarks.rglob("*")))
        self.assertEqual(snapshot(), original)
        self.complete.assert_not_called()

    async def test_only_explicit_boolean_consent_allows_set_or_clear(self):
        await self.change("保留")
        for value in ("合成秘密", ""):
            data = {"slug": "lake", "remark": value}
            await self.post("remark", data, 400)
            for flag in (None, False, 1, "true"):
                await self.post("remark", dict(data, confirmed=flag), 400)
        self.assertEqual((await self.profiles())["lake"]["remark"], "保留")
        self.complete.assert_not_called()

    async def test_forty_codepoints_single_line_and_required_string(self):
        maximum = "花" * 39 + "🌷"
        await self.change(maximum)
        payload = {"slug": "lake", "confirmed": True}
        await self.post("remark", payload, 400)
        for bad in (None, False, 1, {}, [], maximum + "a", "两\n行", "a\rb", "a\tb",
                    "a\u2028b", "合成秘密\x00", "a\x7fb"):
            with self.subTest(bad=bad):
                await self.post("remark", dict(payload, remark=bad), 400)
        for slug in ("missing", "../other", "..\\other"):
            await self.post("remark", dict(payload, slug=slug, remark="合成秘密"), 400)
        self.assertEqual((await self.profiles())["lake"]["remark"], maximum)
        self.complete.assert_not_called()

    async def test_recreated_profile_does_not_inherit_earlier_label(self):
        await self.change("旧角色的备注")
        folder = self.base / "lake"
        folder.rename(self.base / ".old")
        folder.mkdir()
        (folder / "meta.json").write_text(
            json.dumps({"name": "同名", "slug": "lake", "created_at": "2026-01-01"}),
            encoding="utf-8")
        self.restart()
        self.assertNotIn("remark", (await self.profiles())["lake"])
        self.complete.assert_not_called()

    async def test_display_label_never_replaces_name_in_preview_or_model_request(self):
        profile = {"slug": "lake", "mode": "full"}
        before = await self.post("preview", profile)
        await self.change("合成秘密 🌼")
        self.assertEqual(await self.post("preview", profile), before)
        self.assertEqual(json.loads(before["preview"])["name"], "同名")
        self.complete.assert_not_called()
        request = dict(profile, revision=before["revision"], confirmed=True,
                       config={"provider": "ollama"}, message="你好", history=[])
        await self.post("chat", request)
        self.complete.assert_called_once()
        sent = self.complete.call_args.args[0]
        self.assertIn(before["preview"], sent[0]["content"])
        for secret in ("合成秘密", ".ex-skill-remarks", "旧版字段"):
            self.assertNotIn(secret, str(sent))
